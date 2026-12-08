"""Summarize the split_bench.py runs into summary.json for the #904 T-3 report.

    python scripts/research/tf_subprocess/summarize.py --runs <runs dir> --log <run.log> --out <summary.json>

Plain Python (no numpy); runs on the Windows host. The summary holds ids and numbers only, no paths.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

MUSIQ = ("spaq", "ava")
TORCH = ("liqe", "topiq", "arniqa")
GPU_IDLE_MAX_MB = 700  # the gate in run_all.sh; an idle 8 GB card reads about 228 MB
WARMUP = 3  # image rows skipped in timing medians


def load_jsonl(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    return [json.loads(re.sub(r"\bNaN\b", "null", line)) for line in text.splitlines() if line.strip()]


def pct(values: list[float], q: float) -> float | None:
    vals = sorted(v for v in values if v is not None and not math.isnan(v))
    if not vals:
        return None
    k = (len(vals) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def steps(lines: list[dict]) -> dict[str, dict]:
    out = {}
    for r in lines:
        if r.get("kind") != "step":
            continue
        p, c = r.get("parent") or {}, r.get("child") or {}
        out[r["step"]] = {
            "parent_rss_mb": p.get("rss_mb"), "parent_pss_mb": p.get("pss_mb"), "parent_swap_mb": p.get("swap_mb"),
            "child_rss_mb": c.get("rss_mb"), "child_pss_mb": c.get("pss_mb"), "child_swap_mb": c.get("swap_mb"),
            "total_pss_mb": r.get("total_pss_mb"), "vm_avail_mb": r.get("vm_avail_mb"),
            "gpu_used_mb": r.get("gpu_used_mb"),
            "parent_libs": p.get("libs"), "child_libs": c.get("libs"),
            **{k: r[k] for k in ("startup_seconds", "first_request_seconds", "child_ready", "load_seconds",
                                 "memory_growth", "torch_imported", "image_index", "error") if k in r},
        }
    return out


def image_rows(lines: list[dict]) -> list[dict]:
    return [r for r in lines if r.get("kind") == "image" and not r.get("kind_detail")]


def timing(lines: list[dict]) -> dict:
    rows = image_rows(lines)[WARMUP:]
    rtt = [r["rtt_seconds"] for r in rows]
    inf = [r["child_inference_seconds"] for r in rows]
    ipc = [r["rtt_seconds"] - r["child_inference_seconds"] for r in rows]
    emb = [r for r in lines if r.get("kind_detail") == "embed"]
    return {
        "n": len(rows),
        "tf_rtt_p50_ms": _ms(pct(rtt, 0.5)), "tf_rtt_p90_ms": _ms(pct(rtt, 0.9)),
        "tf_inference_p50_ms": _ms(pct(inf, 0.5)),
        "ipc_p50_ms": _ms(pct(ipc, 0.5)), "ipc_p90_ms": _ms(pct(ipc, 0.9)),
        "torch_p50_ms": _ms(pct([r["torch_seconds"] for r in rows], 0.5)),
        "embed_first_s": round(emb[0]["rtt_seconds"], 3) if emb else None,
        "embed_warm_p50_ms": _ms(pct([r["rtt_seconds"] for r in emb[1:]], 0.5)),
        "embed_batch_mb": emb[0].get("batch_mb") if emb else None,
    }


def _ms(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds * 1000, 2)


def scores(lines: list[dict]) -> dict[int, dict]:
    return {r["id"]: {**r["tf"], **r["torch"]} for r in image_rows(lines)}


def max_abs_diff(a: dict[int, dict], b: dict[int, dict], models, round_a: int | None = None,
                 rounded=MUSIQ) -> dict:
    """Per model: max and median |a - b| over shared ids. With round_a, a's scores for the models in
    `rounded` are rounded first (the runner returns MUSIQ scores rounded to 2 places)."""
    out = {}
    shared = sorted(set(a) & set(b))
    for m in models:
        r = round_a if m in rounded else None
        d = [abs((round(a[i][m], r) if r is not None else a[i][m]) - b[i][m]) for i in shared]
        out[m] = {"n": len(d), "max": round(max(d), 6) if d else None, "median": round(pct(d, 0.5), 6) if d else None}
    return out


def contention(lines: list[dict], samples: list[dict]) -> dict:
    """Was anything else using the GPU or the VM's memory during the run?"""
    base = next((r for r in lines if r.get("kind") == "step" and r["step"] == "baseline"), {})
    swap = max([(s.get(w) or {}).get("swap_mb") or 0 for s in samples + lines for w in ("parent", "child")] or [0])
    avail = [s["vm_avail_mb"] for s in samples if s.get("vm_avail_mb") is not None]
    out = {"baseline_gpu_mb": base.get("gpu_used_mb"), "baseline_vm_avail_mb": base.get("vm_avail_mb"),
           "min_vm_avail_mb": min(avail) if avail else None, "max_swap_mb": swap}
    out["clean"] = bool(out["baseline_gpu_mb"] is not None and out["baseline_gpu_mb"] < GPU_IDLE_MAX_MB and swap == 0)
    return out


def exit_codes(log_text: str) -> dict[str, int]:
    """'end --arm spawn --kill rc=0' lines from run.log, keyed by the argument string."""
    out = {}
    for m in re.finditer(r" end (.+?) rc=(\d+)", log_text):
        out[m.group(1).strip()] = int(m.group(2))
    return out


def kill_check(lines: list[dict], ids: list[int], rc: int | None, kill_at=(20, 40),
               score_diff: dict | None = None, spread: dict | None = None) -> dict:
    rows = image_rows(lines)
    seen = [r["id"] for r in rows]
    failures = [r for r in lines if r.get("kind") == "step" and r["step"] == "child_failure"]
    readies = [r for r in lines if r.get("kind") == "step" and r["step"] == "child_ready"]
    out = {
        "parent_exit_code": rc,
        "image_rows": len(rows),
        "each_id_once": sorted(seen) == sorted(ids) and len(seen) == len(set(seen)),
        "failures_at": [r.get("image_index") for r in failures],
        "failure_errors": [str(r.get("error", ""))[:80] for r in failures],
        "children_started": len(readies),
        "respawn_seconds": [round((r.get("startup_seconds") or 0) + (r.get("first_request_seconds") or 0), 1)
                            for r in readies[1:]],
    }
    out["pass"] = bool(rc == 0 and out["each_id_once"] and out["failures_at"] == list(kill_at)
                       and out["children_started"] == len(kill_at) + 1)
    if score_diff is not None and spread is not None:
        # Not part of "pass": TF Hub scores move between processes, so this is reported, not gated.
        out["score_max_vs_inproc"] = {m: score_diff[m]["max"] for m in MUSIQ}
        out["inproc_spread_max"] = {m: spread[m]["max"] for m in MUSIQ}
    return out


def amortized(startup_s: float, per_image_extra_s: float, sizes=(1, 10, 50, 200, 1000)) -> dict:
    """Seconds added per image when a fresh child is started for each batch of n images."""
    return {str(n): round(startup_s / n + per_image_extra_s, 3) for n in sizes}


def summarize(runs: Path, log_text: str, ids: list[int]) -> dict:
    rc = exit_codes(log_text)
    found = {p.stem: p for p in runs.glob("*.jsonl") if not p.stem.endswith(".samples")}
    out: dict = {"runs": {}}
    data = {}
    for name, path in sorted(found.items()):
        lines = load_jsonl(path)
        sp = runs / f"{name}.samples.jsonl"
        samples = load_jsonl(sp) if sp.exists() else []
        data[name] = lines
        out["runs"][name] = {"steps": steps(lines), "timing": timing(lines), "contention": contention(lines, samples),
                             "peak_total_pss_mb": max([s.get("total_pss_mb") or 0 for s in samples] or [0])}
    sc = {n: scores(v) for n, v in data.items()}
    cmp = {}
    if "inproc-r1" in sc and "inproc-r2" in sc:
        cmp["inproc_r1_vs_r2"] = max_abs_diff(sc["inproc-r1"], sc["inproc-r2"], MUSIQ + TORCH)
    for n in sc:
        if n.startswith("inproc"):
            continue
        cmp[f"{n}_vs_inproc_r1"] = max_abs_diff(sc["inproc-r1"], sc[n], MUSIQ + TORCH,
                                                 round_a=2 if n.startswith("http") else None)
    out["score_comparisons"] = cmp
    out["kill"] = {}
    for n in ("spawn-kill", "http-kill"):
        if n in data:
            out["kill"][n] = kill_check(data[n], ids, rc.get(f"--arm {n.split('-')[0]} --kill"),
                                        score_diff=cmp.get(f"{n}_vs_inproc_r1"), spread=cmp.get("inproc_r1_vs_r2"))
    for n in ("spawn", "http"):
        if n in data and "inproc-r1" in out["runs"]:
            st = out["runs"][n]["steps"]
            ready = st.get("child_ready", {})
            start = (ready.get("startup_seconds") or 0) + (ready.get("first_request_seconds") or 0)
            extra = ((out["runs"][n]["timing"]["tf_rtt_p50_ms"] or 0)
                     - (out["runs"]["inproc-r1"]["timing"]["tf_rtt_p50_ms"] or 0)) / 1000
            out["runs"][n]["startup_total_s"] = round(start, 2)
            out["runs"][n]["rtt_minus_inproc_ms"] = round(extra * 1000, 2)
            out["runs"][n]["amortized_s_per_image"] = amortized(start, extra)
            out["runs"][n]["startup_s_per_image"] = amortized(start, 0.0)
    out["exit_codes"] = rc
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--log", type=Path, required=True)
    ap.add_argument("--ids", type=Path, default=Path("docs/reports/tf-subprocess-split-2026-12-07/ids.json"))
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    ids = json.loads(args.ids.read_text())["ids"]
    summary = summarize(args.runs, args.log.read_text(encoding="utf-8"), ids)
    args.out.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({n: {"clean": r["contention"]["clean"], **r["timing"]} for n, r in summary["runs"].items()},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
