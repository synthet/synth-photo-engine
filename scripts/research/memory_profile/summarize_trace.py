"""Summarise a sampler trace per pipeline phase window (af-7qnf6).

Stdlib only, so it runs on the Windows host while scoring is in progress (no gpu-shell).

    python scripts/research/memory_profile/summarize_trace.py samples.tsv \
        --date 2026-11-29 --api http://127.0.0.1:7860 --jobs 7109-7119 --json out.json

Phase windows come from GET /api/runs/{id}/stages (started_at / completed_at, naive UTC,
the same clock as the sampler). A phase still running ends at the last sample. Overlapping
windows are reported as they are: two phases running at once share the same samples.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from memlib import read_samples, restarts, summarize  # noqa: E402


def parse_jobs(spec: str) -> list[int]:
    """'7109-7111,7115' -> [7109, 7110, 7111, 7115]."""
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = (int(x) for x in part.split("-", 1))
            out.extend(range(lo, hi + 1))
        else:
            out.append(int(part))
    return out


def _ts(value) -> dt.datetime | None:
    if not value:
        return None
    parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    # Samples are naive UTC; an offset (Z, +00:00, +02:00) is converted, not dropped.
    return parsed.astimezone(dt.timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


def phase_windows(api: str, jobs: list[int]) -> list[tuple[str, dt.datetime, dt.datetime | None]]:
    windows = []
    for job in jobs:
        try:
            with urllib.request.urlopen(f"{api.rstrip('/')}/api/runs/{job}/stages", timeout=20) as resp:
                stages = json.load(resp)
        except Exception as exc:  # noqa: BLE001 — a missing job is reported, not fatal
            print(f"job {job}: stages unavailable ({exc})", file=sys.stderr)
            continue
        for st in stages or []:
            start = _ts(st.get("started_at"))
            if start is None:
                continue
            windows.append((f"{job} {st.get('phase_code')} ({st.get('state')})", start,
                            _ts(st.get("completed_at"))))
    return sorted(windows, key=lambda w: w[1])


def render(rows: list[tuple[str, dict]]) -> str:
    head = "| Window | Samples | From (UTC) | To (UTC) | Peak RSS MB | Peak anon MB | Peak file MB | Min VM free MB | Peak GPU MB |"
    lines = [head, "|---|---:|---|---|---:|---:|---:|---:|---:|"]
    for label, s in rows:
        if not s["n"]:
            continue
        lines.append(
            f"| {label} | {s['n']} | {s['first'][11:19]} | {s['last'][11:19]} | {s['rss_max_mb']} | "
            f"{s['anon_max_mb']} | {s['file_max_mb']} | {s['vm_avail_min_mb']} | {s['gpu_max_mb']} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Summarise a memory sampler trace per phase window.")
    ap.add_argument("tsv")
    ap.add_argument("--date", help="UTC date for v1 HH:MM:SS traces (YYYY-MM-DD)")
    ap.add_argument("--api", help="WebUI base URL for phase windows, e.g. http://127.0.0.1:7860")
    ap.add_argument("--jobs", default="", help="job ids, e.g. 7109-7119")
    ap.add_argument("--json", help="also write the summary as JSON")
    args = ap.parse_args(argv)

    date = dt.date.fromisoformat(args.date) if args.date else None
    samples = read_samples(args.tsv, date=date)
    rows: list[tuple[str, dict]] = [("whole trace", summarize(samples))]
    if args.api and args.jobs:
        last = samples[-1].ts if samples else None
        for label, start, end in phase_windows(args.api, parse_jobs(args.jobs)):
            rows.append((label, summarize(samples, start, end or last)))
    print(render(rows))
    rs = restarts(samples)
    print(f"\nProcess restarts (pid changes): {len(rs)}")
    for ts, old, new in rs:
        print(f"- {ts}: {old} -> {new}")
    if args.json:
        Path(args.json).write_text(json.dumps({"windows": rows, "restarts": rs}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
