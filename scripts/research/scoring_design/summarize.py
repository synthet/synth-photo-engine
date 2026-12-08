"""Summarize design_bench.py runs into summary.json for the #904 T-5 report.

    python scripts/research/scoring_design/summarize.py --runs <runs dir> --log <run_log> --out <summary.json>

Plain Python; runs on the Windows host. Ids and numbers only, no paths.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

N_IMAGES = 200
N_MODELS = 5


def load_jsonl(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(re.sub(r"\bNaN\b", "null", line)))
            except json.JSONDecodeError:  # a line cut by a kill
                pass
    return out


def mean_sd(values: list[float]) -> dict:
    vals = [v for v in values if v is not None]
    if not vals:
        return {"n": 0, "mean": None, "sd": None}
    m = sum(vals) / len(vals)
    sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (len(vals) - 1)) if len(vals) > 1 else 0.0
    return {"n": len(vals), "mean": round(m, 3), "sd": round(sd, 3)}


def step_map(lines: list[dict]) -> dict[str, dict]:
    return {r["step"]: r for r in lines if r.get("kind") == "step"}


def peaks(lines: list[dict], samples: list[dict]) -> dict:
    rows = samples + [r for r in lines if r.get("kind") == "step"]
    base = step_map(lines).get("baseline", {})
    rss = [(r.get("parent") or {}).get("rss_mb") for r in rows]
    pss = [(r.get("parent") or {}).get("pss_mb") for r in rows]
    gpu = [r.get("gpu_used_mb") for r in rows]
    avail = [r.get("vm_avail_mb") for r in rows]
    swap = [(r.get("parent") or {}).get("swap_mb") for r in rows]
    mx = lambda xs: max([x for x in xs if x is not None] or [0])  # noqa: E731
    return {"peak_rss_mb": mx(rss), "peak_pss_mb": mx(pss), "peak_gpu_mb": mx(gpu),
            "baseline_gpu_mb": base.get("gpu_used_mb"), "baseline_vm_avail_mb": base.get("vm_avail_mb"),
            "min_vm_avail_mb": min([x for x in avail if x is not None] or [0]), "max_swap_mb": mx(swap),
            "clean": bool(base.get("gpu_used_mb") is not None and base["gpu_used_mb"] < 700 and mx(swap) == 0)}


def design_run(lines: list[dict]) -> dict:
    st = step_map(lines)
    end = st.get("end", {})
    wall, infer = end.get("wall_seconds"), end.get("inference_seconds")
    loads = sum((end.get("load_seconds") or {}).values())
    unloads = sum((end.get("unload_seconds") or {}).values())
    out = {"wall_s": wall, "inference_s": infer, "load_s": round(loads, 3), "unload_s": round(unloads, 3),
           "predictions": end.get("predictions"), "finalized": end.get("finalized")}
    if wall:
        out["images_per_s"] = round(N_IMAGES / wall, 3)
        out["images_per_s_excl_load"] = round(N_IMAGES / (wall - loads - unloads), 3)
    if "watchdog_abort" in st:
        out["watchdog_abort_mb"] = st["watchdog_abort"].get("vm_avail_mb")
    # memory per model step for model-unload (RSS before each load and after each unload)
    out["rss_by_step"] = {k: (v.get("parent") or {}).get("rss_mb") for k, v in st.items()}
    out["gpu_by_step"] = {k: v.get("gpu_used_mb") for k, v in st.items()}
    return out


def ledger_state(path: Path) -> dict:
    """Finalized images, score rows and duplicate (image, model) rows in a ledger."""
    scores, final, dup = {}, {}, 0
    for r in load_jsonl(path):
        if r["kind"] == "score":
            key = (r["id"], r["model"])
            dup += key in scores
            scores[key] = r["score"]
        elif r["kind"] == "final":
            final[r["id"]] = r["rating"]
    return {"score_rows": len(scores), "duplicate_rows": dup, "finalized": len(final), "ratings": final}


def kill_resume(killed: dict, resumed_lines: list[dict], ledger_after: dict, reference: dict) -> dict:
    """killed: ledger_state right after the kill (from the killed run's own rows)."""
    end = step_map(resumed_lines).get("end", {})
    start = step_map(resumed_lines).get("start", {})
    expected = N_IMAGES * N_MODELS - start.get("resumed_pairs", 0)
    ref_r = reference.get("ratings", {})
    diff = [i for i, r in ledger_after["ratings"].items() if i in ref_r and ref_r[i] != r]
    return {"finalized_at_kill": killed["finalized"], "pairs_at_kill": killed["score_rows"],
            "predictions_after_resume": end.get("predictions"), "predictions_needed": expected,
            "redone_predictions": (end.get("predictions") or 0) - expected,
            "finalized_after_resume": ledger_after["finalized"], "duplicate_rows": ledger_after["duplicate_rows"],
            "resume_load_s": round(sum((end.get("load_seconds") or {}).values()), 2),
            "resume_wall_s": end.get("wall_seconds"),
            "ratings_differing_from_uninterrupted": len(diff)}


def summarize(runs: Path, log_text: str) -> dict:
    names = sorted(p.stem for p in runs.glob("*.jsonl") if not p.stem.endswith((".samples", ".ledger")))
    out: dict = {"runs": {}, "designs": {}, "kill": {}}
    lines = {n: load_jsonl(runs / f"{n}.jsonl") for n in names}
    for n in names:
        sp = runs / f"{n}.samples.jsonl"
        samples = load_jsonl(sp) if sp.exists() else []
        row = {"memory": peaks(lines[n], samples)}
        if n.startswith(("image", "micro", "model")) and "-kill" not in n and "-resume" not in n:
            row.update(design_run(lines[n]))
        else:
            row["steps"] = {k: {"rss_mb": (v.get("parent") or {}).get("rss_mb"), "gpu_mb": v.get("gpu_used_mb"),
                                "vm_avail_mb": v.get("vm_avail_mb"),
                                **{x: v[x] for x in ("phase_seconds", "overlap_seconds", "sequential_seconds",
                                                     "scoring_seconds", "keywords_seconds", "wall_seconds",
                                                     "predictions", "finalized") if x in v}}
                            for k, v in step_map(lines[n]).items()}
        out["runs"][n] = row
    designs = sorted({re.sub(r"-r\d+$", "", n) for n in out["runs"] if re.search(r"-r\d+$", n)})
    for d in designs:
        reps = [out["runs"][n] for n in out["runs"] if re.fullmatch(re.escape(d) + r"-r\d+", n)]
        out["designs"][d] = {k: mean_sd([r.get(k) for r in reps]) for k in
                             ("wall_s", "images_per_s", "images_per_s_excl_load", "load_s")}
        for k in ("peak_rss_mb", "peak_pss_mb", "peak_gpu_mb", "min_vm_avail_mb"):
            out["designs"][d][k] = mean_sd([r["memory"][k] for r in reps])
        out["designs"][d]["all_clean"] = all(r["memory"]["clean"] for r in reps)
    ref_path = runs / "image-r1.ledger.jsonl"
    reference = ledger_state(ref_path) if ref_path.exists() else {}
    for n in names:
        if n.endswith("-kill"):
            base = n[:-5]
            killed = ledger_state(runs / f"{base}-kill.ledger.jsonl.atkill") if (
                runs / f"{base}-kill.ledger.jsonl.atkill").exists() else {}
            if f"{base}-resume" in lines and killed:
                after = ledger_state(runs / f"{base}-kill.ledger.jsonl")
                out["kill"][base] = kill_resume(killed, lines[f"{base}-resume"], after, reference)
    out["exit_codes"] = {m.group(1).strip(): int(m.group(2)) for m in re.finditer(r" end (.+?) rc=(\d+)", log_text)}
    for r in out["runs"].values():  # rating map is bulky; keep counts only
        r.pop("ratings", None)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--log", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    s = summarize(args.runs, args.log.read_text(encoding="utf-8"))
    args.out.write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(s["designs"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
