"""Print the Exp 2b (#570) report tables from exp2b_results.json (standard library only).

Usage: python exp2b_tables.py exp2b_results.json
"""
from __future__ import annotations

import json
import math
import statistics
import sys

MODELS = ["liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava"]
STRATA = [
    ("all", "All (n=61; NEF n=26)"),
    ("landscape", "Landscape (n=27; NEF n=12)"),
    ("portrait", "Portrait (n=29; NEF n=14)"),
    ("square", "Square (n=5; NEF n=0)"),
]
PAIRS = [
    ("inside_jpg_vs_square_jpg", "Inside vs square (JPEG)"),
    ("padding_effect_inside_png_vs_square_png", "Padding only (PNG)"),
    ("jpeg_effect_square_png_vs_jpg", "JPEG q85 only (square)"),
    ("decode_route_rawpy_vs_production_square_jpg", "Decode route (rawpy vs prod, NEF)"),
]
PAIR_KEYS = {
    "inside_jpg_vs_square_jpg": ("inside512_jpg85", "square512_jpg85"),
    "padding_effect_inside_png_vs_square_png": ("inside512_png", "square512_png"),
    "jpeg_effect_square_png_vs_jpg": ("square512_png", "square512_jpg85"),
    "decode_route_rawpy_vs_production_square_jpg": ("square512_jpg85_rawpy", "square512_jpg85"),
}
VARIANTS = ["square512_jpg85", "inside512_jpg85", "square512_png", "inside512_png", "square512_jpg85_rawpy"]


def _ranks(vals: list[float]) -> list[float]:
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    out = [0.0] * len(vals)
    i = 0
    while i < len(vals):
        j = i
        while j + 1 < len(vals) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            out[order[k]] = avg
        i = j + 1
    return out


def _spearman(a: list[float], b: list[float]) -> float:
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = statistics.fmean(ra), statistics.fmean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return num / den if den else 0.0


def _recheck_comparisons(d: dict) -> tuple[int, float]:
    photos = d["photos"]
    groups = {"all": photos, **{s: [p for p in photos if p["stratum"] == s] for s in ("portrait", "square", "landscape", "extreme")}}
    checked, max_err = 0, 0.0
    for m in MODELS:
        for g, gi in groups.items():
            for pname, (va, vb) in PAIR_KEYS.items():
                stored = d["comparisons"][m][g][pname]
                rows = [p["scores"][m] for p in gi if va in p["scores"][m] and vb in p["scores"][m]]
                if len(rows) != stored["n"]:
                    raise AssertionError(f"n mismatch for {m}/{g}/{pname}: {len(rows)} vs {stored['n']}")
                if len(rows) < 3:
                    continue
                a = [r[va] for r in rows]
                b = [r[vb] for r in rows]
                diffs = [x - y for x, y in zip(a, b)]
                ad = sorted(abs(x) for x in diffs)
                recomputed = {
                    "spearman": round(_spearman(a, b), 5),
                    "bias_a_minus_b": round(sum(diffs) / len(diffs), 5),
                    "mae": round(sum(ad) / len(ad), 5),
                    "p95_abs": round(ad[int(0.95 * (len(ad) - 1))], 5),
                    "max_abs": round(ad[-1], 5),
                }
                for k, v in recomputed.items():
                    max_err = max(max_err, abs(v - stored[k]))
                checked += 1
    if max_err > 1e-4:
        raise AssertionError(f"re-derivation mismatch: max_err={max_err}")
    return checked, max_err


def _fmt_signed(val: float, decimals: int) -> str:
    if abs(val) < 10 ** (-decimals) / 2:
        return f"{0.0:.{decimals}f}"
    sign = "+" if val > 0 else "−"
    return f"{sign}{abs(val):.{decimals}f}"


def _fmt_cell(m: str, c: dict) -> str:
    if c["n"] < 3:
        return "—"
    dec = 3 if m in ("topiq_nr", "arniqa") else 2
    sp = f"{c['spearman']:.3f}"
    bias = _fmt_signed(c["bias_a_minus_b"], dec)
    mx = f"{c['max_abs']:.{dec}f}"
    return f"{sp}, {bias}, {mx}"


def main() -> None:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    checked, max_err = _recheck_comparisons(d)
    photos = d["photos"]
    s = d["sampling"]
    c = d["counts"]
    print(f"Re-checked {checked} comparison cells against photos[] (max_err={max_err:.1e})")
    print(f"Host: {d['host']} | timestamp: {d['timestamp']} | seed: {d['seed']} | per_cell: {d['per_cell']} | scan: {d['nef_scan_limit']}")
    print(f"Sampling: listed={s['listed']} (NEF={s['listed_nef']}, JPG={s['listed'] - s['listed_nef']}), "
          f"scanned NEF={s['scanned_nef']}, JPG={s['scanned_jpg']}, unreadable={s['unreadable']}, "
          f"between_strata={s['between_strata']}, sampling_s={s['sampling_s']}")
    print(f"Shapes seen in scan: {s['shapes_seen_in_scan']}")
    print(f"Counts: stratum={c['stratum']} source={c['source']} camera={c['camera']} route={c['route']}")
    print(f"Inferences failed: {d['inferences_failed']} | decode failures: {len(d['failures'])}")

    # Cell breakdown (stratum x source)
    cells: dict[str, int] = {}
    for p in photos:
        k = f"{p['stratum']}/{p['source']}"
        cells[k] = cells.get(k, 0) + 1
    print(f"Scored cells: {dict(sorted(cells.items()))}")

    # Decode timing breakdown
    prod_all = [p["decode_ms"] for p in photos]
    prod_jpg = [p["decode_ms"] for p in photos if p["source"] == "jpg"]
    prod_nef = [p["decode_ms"] for p in photos if p["source"] == "nef"]
    rawpy_nef = [p["rawpy_decode_ms"] for p in photos if "rawpy_decode_ms" in p]
    ratios = [p["rawpy_decode_ms"] / p["decode_ms"] for p in photos if "rawpy_decode_ms" in p]
    print("\n### Decode times (ms)")
    print("| Group | n | Median ms | p95 ms | Min–max ms |")
    print("|---|---|---|---|---|")
    for label, vals in [
        ("Production (all scored)", prod_all),
        ("Production JPEG (`direct`)", prod_jpg),
        ("Production NEF (`raw_jpgfromraw`)", prod_nef),
        ("rawpy NEF (`postprocess`)", rawpy_nef),
    ]:
        sv = sorted(vals)
        p95 = sv[int(0.95 * (len(sv) - 1))]
        print(f"| {label} | {len(sv)} | {statistics.median(sv):.1f} | {p95:.1f} | {sv[0]:.1f}–{sv[-1]:.1f} |")
    print(f"Per-NEF rawpy/production ratio: median {statistics.median(ratios):.2f}x (min {min(ratios):.2f}x, max {max(ratios):.2f}x)")

    # Overall and per-stratum score-shift tables
    for g, glabel in STRATA:
        print(f"\n### {glabel} — Spearman, mean shift (a − b), max |shift|")
        print("| Model | Inside vs square (JPEG) | Padding only (PNG) | JPEG q85 only (square) | Decode route (rawpy vs prod, NEF) |")
        print("|---|---|---|---|---|")
        for m in MODELS:
            row = [_fmt_cell(m, d["comparisons"][m][g][pk]) for pk, _ in PAIRS]
            print(f"| {m} | " + " | ".join(row) + " |")

    # Latency and peak VRAM table
    print("\n### GPU inference latency (median / p95 ms) and peak allocated VRAM (MiB)")
    print("| Model | `square512_jpg85` | `inside512_jpg85` | `square512_png` | `inside512_png` | `square512_jpg85_rawpy` (n=26) | Peak VRAM (MiB) |")
    print("|---|---|---|---|---|---|---|")
    for m in MODELS:
        pm = d["perf"][m]
        cells_s = [f"{pm[v]['ms_median']:.2f} / {pm[v]['ms_p95']:.2f}" for v in VARIANTS]
        vram = max(pm[v]["peak_alloc_mb"] for v in VARIANTS)
        vram_min = min(pm[v]["peak_alloc_mb"] for v in VARIANTS)
        vram_str = f"{vram}" if vram == vram_min else f"{vram_min}–{vram}"
        print(f"| {m} | " + " | ".join(cells_s) + f" | {vram_str} |")
    ins_deltas = [d["perf"][m]["square512_jpg85"]["ms_median"] - d["perf"][m]["inside512_jpg85"]["ms_median"] for m in MODELS]
    png_deltas = [d["perf"][m]["square512_png"]["ms_median"] - d["perf"][m]["square512_jpg85"]["ms_median"] for m in MODELS]
    print(f"\nMedian latency delta (square_jpg - inside_jpg): {min(ins_deltas):.2f}–{max(ins_deltas):.2f} ms")
    print(f"Median latency delta (square_png - square_jpg): {min(png_deltas):.2f}–{max(png_deltas):.2f} ms")


if __name__ == "__main__":
    main()
