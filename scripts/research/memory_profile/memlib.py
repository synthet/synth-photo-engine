"""Stdlib-only helpers for the memory profile harness (af-7qnf6).

Parsing and summarising live here so they can be unit-tested without a GPU,
torch or TensorFlow. The GPU-side step profiler and the trace summariser import
from this module.
"""

from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass
from typing import Iterable

#: /proc/<pid>/status keys the harness records, all in kB.
STATUS_KEYS = ("VmRSS", "VmHWM", "RssAnon", "RssFile", "RssShmem")

#: Shared-library name prefixes counted in /proc/<pid>/maps, to show which CUDA stacks are mapped.
LIB_PREFIXES = (
    "libtensorflow",
    "libtorch_cuda",
    "libcudnn",
    "libcublas",
    "libcudart",
    "libnvrtc",
    "libcufft",
)


def parse_status(text: str) -> dict[str, int]:
    """Return the ``STATUS_KEYS`` values (kB) found in a /proc/<pid>/status text."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key in STATUS_KEYS:
            parts = rest.split()
            if parts and parts[0].isdigit():
                out[key] = int(parts[0])
    return out


def parse_meminfo_available(text: str) -> int | None:
    """Return MemAvailable (kB) from a /proc/meminfo text, or None."""
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1])
    return None


#: /proc/<pid>/smaps_rollup keys, in kB. PSS splits shared pages between the processes
#: that map them, so summed PSS is the fair total when comparing multi-process designs.
SMAPS_KEYS = ("Rss", "Pss", "Pss_Anon", "Pss_File", "Pss_Shmem")


def parse_smaps_rollup(text: str) -> dict[str, int]:
    """Return the ``SMAPS_KEYS`` values (kB) found in a /proc/<pid>/smaps_rollup text."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key in SMAPS_KEYS:
            parts = rest.split()
            if parts and parts[0].isdigit():
                out[key] = int(parts[0])
    return out


def mapped_lib_paths(maps_text: str, prefixes: Iterable[str] = LIB_PREFIXES) -> dict[str, list[str]]:
    """Distinct mapped file paths per library prefix, to see whether two stacks load one copy or two."""
    prefixes = tuple(prefixes)
    seen: dict[str, set[str]] = {p: set() for p in prefixes}
    for line in maps_text.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        path = parts[5].strip()
        name = path.rsplit("/", 1)[-1]
        for prefix in prefixes:
            if name.startswith(prefix):
                seen[prefix].add(path)
    return {p: sorted(s) for p, s in seen.items() if s}


def count_mapped_libs(maps_text: str, prefixes: Iterable[str] = LIB_PREFIXES) -> dict[str, int]:
    """Count distinct mapped files per library prefix in a /proc/<pid>/maps text."""
    prefixes = tuple(prefixes)
    seen: dict[str, set[str]] = {p: set() for p in prefixes}
    for line in maps_text.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        path = parts[5].strip()
        name = path.rsplit("/", 1)[-1]
        for prefix in prefixes:
            if name.startswith(prefix):
                seen[prefix].add(path)
    return {p: len(s) for p, s in seen.items()}


@dataclass(frozen=True)
class Sample:
    """One sampler line for one process at one second."""

    ts: dt.datetime
    pid: str
    rss_kb: int | None
    anon_kb: int | None
    file_kb: int | None
    vm_avail_kb: int | None
    gpu_mb: int | None


def _int_or_none(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def read_samples(path: str, *, date: dt.date | None = None) -> list[Sample]:
    """Read a sampler TSV, keeping the process with the largest RSS at each second.

    Two formats are accepted: the v1 scratch sampler (``ts`` = ``HH:MM:SS``, needs
    ``date``; the day advances when the clock goes backwards) and the v2 sampler
    (``ts`` = UTC ISO). Keeping the largest process per second drops rows for
    stray processes and follows the WebUI across restarts.
    """
    best: dict[dt.datetime, Sample] = {}
    day = date
    last_time: dt.time | None = None
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            raw = (row.get("ts") or "").strip()
            if not raw:
                continue
            if "T" in raw:
                ts = dt.datetime.fromisoformat(raw.replace("Z", ""))
            else:
                if day is None:
                    raise ValueError("v1 sampler rows (HH:MM:SS) need date=")
                t = dt.time.fromisoformat(raw)
                if last_time is not None and t < last_time:
                    day = day + dt.timedelta(days=1)
                last_time = t
                ts = dt.datetime.combine(day, t)
            sample = Sample(
                ts=ts,
                pid=(row.get("pid") or "").strip(),
                rss_kb=_int_or_none(row.get("rss_kb")),
                anon_kb=_int_or_none(row.get("anon_kb")),
                file_kb=_int_or_none(row.get("file_kb")),
                vm_avail_kb=_int_or_none(row.get("vm_avail_kb")),
                gpu_mb=_int_or_none(row.get("gpu_mb")),
            )
            prev = best.get(ts)
            if prev is None or (sample.rss_kb or 0) > (prev.rss_kb or 0):
                best[ts] = sample
    return [best[k] for k in sorted(best)]


def _mb(kb: int | None) -> int | None:
    return None if kb is None else round(kb / 1024)


def summarize(samples: list[Sample], start: dt.datetime | None = None,
              end: dt.datetime | None = None) -> dict:
    """Peak RSS/anon/file, minimum VM MemAvailable and peak GPU (MB) in [start, end)."""
    rows = [s for s in samples
            if (start is None or s.ts >= start) and (end is None or s.ts < end)]
    def vals(attr):
        return [getattr(s, attr) for s in rows if getattr(s, attr) is not None]
    rss, anon, fil, avail, gpu = (vals(a) for a in
                                  ("rss_kb", "anon_kb", "file_kb", "vm_avail_kb", "gpu_mb"))
    return {
        "n": len(rows),
        "first": rows[0].ts.isoformat() if rows else None,
        "last": rows[-1].ts.isoformat() if rows else None,
        "rss_max_mb": _mb(max(rss)) if rss else None,
        "anon_max_mb": _mb(max(anon)) if anon else None,
        "file_max_mb": _mb(max(fil)) if fil else None,
        "vm_avail_min_mb": _mb(min(avail)) if avail else None,
        "gpu_max_mb": max(gpu) if gpu else None,
    }


def restarts(samples: list[Sample]) -> list[tuple[str, str, str]]:
    """(timestamp, old pid, new pid) for each real restart of the tracked process.

    A pid change counts only when the old pid never appears again and the new pid has not
    been seen before. Flapping between two live processes (for example a stray row from a
    second sampler) is not a restart.
    """
    first_seen: dict[str, int] = {}
    last_seen: dict[str, int] = {}
    for i, s in enumerate(samples):
        if s.pid:
            first_seen.setdefault(s.pid, i)
            last_seen[s.pid] = i
    out = []
    for i in range(1, len(samples)):
        prev, cur = samples[i - 1], samples[i]
        if (prev.pid and cur.pid and prev.pid != cur.pid
                and last_seen[prev.pid] < i and first_seen[cur.pid] == i):
            out.append((cur.ts.isoformat(), prev.pid, cur.pid))
    return out
