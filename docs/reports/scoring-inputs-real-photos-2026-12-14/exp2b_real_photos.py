"""Exp 2b (#570): scoring-input variants on stratified real library photos, RTX 3070.

Extends Exp 2 (30 landscape renditions) with the strata the 2026-10-06 run lacked:
portrait, square and extreme-aspect sources, JPEG and NEF sources, and an embedded-preview
versus rawpy decode-route comparison on NEFs.

* Sampling: every photo under --photos-root (NEF/JPG) is listed and shuffled with a fixed seed.
  Every JPEG and up to --scan NEFs are measured cheaply (rawpy header for NEF, PIL for JPEG), and
  each (shape, source) cell keeps up to --per-cell photos. Shape = upright width / height. Camera
  originals are 3:2 or 4:3, so square and extreme shapes can come only from edited JPEGs.
* Decode: modules.thumbnails.open_oriented_rendition_for_ml, the production ML route (embedded
  preview first for NEF). For NEFs, also a rawpy postprocess (libraw applies the rotation).
* Variants per photo, as in Exp 2: square512/inside512 x JPEG q85/PNG from the production route,
  plus square512_jpg85 from the rawpy route (NEF only).
* Models: the 5 torch scorers via pyiqa. Read-only on the library; all files go to --work.
* Photo identities are stored as a SHA-1 prefix of the path relative to --photos-root, with the
  top-level camera folder. No file names or paths are written to the result.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import time
from pathlib import Path

from PIL import Image
from scipy.stats import kendalltau, spearmanr

SHAPES = {
    "portrait": lambda r: r <= 0.85,
    "square": lambda r: 0.9 <= r <= 1.11,
    "landscape": lambda r: 1.2 <= r < 1.9,
    "extreme": lambda r: r >= 1.9 or r <= 0.53,
}
MODELS = ["liqe", "topiq_nr", "arniqa", "musiq-spaq", "musiq-ava"]
VARIANTS = ["square512_jpg85", "inside512_jpg85", "square512_png", "inside512_png"]


def shape_of(r: float) -> str | None:
    if r <= 0.53 or r >= 1.9:
        return "extreme"
    for name in ("portrait", "square", "landscape"):
        if SHAPES[name](r):
            return name
    return None


def cheap_dims(path: Path) -> tuple[int, int]:
    if path.suffix.lower() == ".nef":
        import rawpy

        with rawpy.imread(str(path)) as raw:
            s = raw.sizes
            w, h = s.width, s.height
            if s.flip in (5, 6):
                w, h = h, w
            return w, h
    from modules.scoring_inputs import upright_dimensions

    return upright_dimensions(str(path))


def sample(root: Path, per: int, scan: int, seed: int) -> tuple[list[dict], dict]:
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".nef", ".jpg", ".jpeg"))
    rng = random.Random(seed)
    rng.shuffle(files)
    picked: dict[tuple[str, str], list[dict]] = {}
    shapes_seen: dict[str, int] = {}
    stats = {"listed": len(files), "listed_nef": sum(p.suffix.lower() == ".nef" for p in files),
             "scanned_nef": 0, "scanned_jpg": 0, "unreadable": 0, "between_strata": 0}
    for p in files:
        source = "nef" if p.suffix.lower() == ".nef" else "jpg"
        if source == "nef":
            if stats["scanned_nef"] >= scan:
                continue
            stats["scanned_nef"] += 1
        else:
            stats["scanned_jpg"] += 1
        try:
            w, h = cheap_dims(p)
        except Exception:
            stats["unreadable"] += 1
            continue
        st = shape_of(w / h)
        if st is None:
            stats["between_strata"] += 1
            continue
        shapes_seen[f"{st}/{source}"] = shapes_seen.get(f"{st}/{source}", 0) + 1
        cell = picked.setdefault((st, source), [])
        if len(cell) < per:
            rel = p.relative_to(root).as_posix()
            cell.append({"path": str(p), "id": hashlib.sha1(rel.encode()).hexdigest()[:12],
                         "camera": rel.split("/")[0], "source": source, "stratum": st, "w": w, "h": h})
    stats["shapes_seen_in_scan"] = dict(sorted(shapes_seen.items()))
    return [x for v in picked.values() for x in v], stats


def save_variants(img: Image.Image, stem: str, out: Path, names: list[str]) -> dict:
    inside = img.copy()
    inside.thumbnail((512, 512), Image.Resampling.BICUBIC)
    sq = Image.new("RGB", (512, 512), (0, 0, 0))
    sq.paste(inside, ((512 - inside.width) // 2, (512 - inside.height) // 2))
    paths = {}
    for v in names:
        (out / v).mkdir(parents=True, exist_ok=True)
        src = sq if v.startswith("square") else inside
        if v.endswith("png"):
            paths[v] = str(out / v / f"{stem}.png")
            src.save(paths[v], format="PNG")
        else:
            paths[v] = str(out / v / f"{stem}.jpg")
            src.save(paths[v], format="JPEG", quality=85)
    return paths


def compare(a: list[float], b: list[float]) -> dict:
    if len(a) < 3:
        return {"n": len(a)}
    d = [x - y for x, y in zip(a, b)]
    ad = sorted(abs(x) for x in d)
    return {"n": len(a), "spearman": round(float(spearmanr(a, b).statistic), 5),
            "kendall": round(float(kendalltau(a, b).statistic), 5),
            "bias_a_minus_b": round(sum(d) / len(d), 5), "mae": round(sum(ad) / len(ad), 5),
            "p95_abs": round(ad[int(0.95 * (len(ad) - 1))], 5), "max_abs": round(ad[-1], 5)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--photos-root", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-cell", type=int, default=15)
    ap.add_argument("--scan", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=570)
    args = ap.parse_args()

    import pyiqa
    import rawpy
    import torch

    from modules.rendition import DecodeRoute
    from modules.thumbnails import open_oriented_rendition_for_ml

    root, work = Path(args.photos_root), Path(args.work)
    t0 = time.perf_counter()
    items, sstats = sample(root, args.per_cell, args.scan, args.seed)
    sstats["sampling_s"] = round(time.perf_counter() - t0, 1)

    failures = []
    for it in items:
        try:
            t = time.perf_counter()
            img, route = open_oriented_rendition_for_ml(it["path"])
            it["decode_ms"] = round((time.perf_counter() - t) * 1000, 1)
            it["route"] = route.value if hasattr(route, "value") else str(route)
            it["decoded_w"], it["decoded_h"] = img.size
            it["paths"] = save_variants(img.convert("RGB"), it["id"], work, VARIANTS)
            if it["source"] == "nef" and route is not DecodeRoute.RAW_RAWPY:
                t = time.perf_counter()
                with rawpy.imread(it["path"]) as raw:
                    rgb = Image.fromarray(raw.postprocess(use_camera_wb=True, bright=1.0, user_sat=None))
                it["rawpy_decode_ms"] = round((time.perf_counter() - t) * 1000, 1)
                it["paths"].update(save_variants(rgb, it["id"], work, ["square512_jpg85_rawpy"]))
        except Exception as e:  # recorded, never silent
            failures.append({"id": it["id"], "stage": "decode", "error": type(e).__name__})
            it["paths"] = None
    items = [it for it in items if it.get("paths")]

    dev = torch.device("cuda")
    perf, failed_inf = {}, 0
    for mname in MODELS:
        torch.cuda.empty_cache()
        m = pyiqa.create_metric(mname, device=dev)
        perf[mname] = {}
        all_v = VARIANTS + ["square512_jpg85_rawpy"]
        with torch.no_grad():
            for it in items[:2]:
                m(it["paths"]["square512_jpg85"])
            for v in all_v:
                torch.cuda.synchronize()
                torch.cuda.reset_peak_memory_stats()
                ms = []
                for it in items:
                    p = it["paths"].get(v)
                    if p is None:
                        continue
                    t = time.perf_counter()
                    try:
                        val = float(m(p).item())
                    except Exception as e:
                        failed_inf += 1
                        failures.append({"id": it["id"], "stage": f"{mname}/{v}", "error": type(e).__name__})
                        continue
                    torch.cuda.synchronize()
                    ms.append((time.perf_counter() - t) * 1000)
                    it.setdefault("scores", {}).setdefault(mname, {})[v] = round(val, 6)
                if ms:
                    perf[mname][v] = {"n": len(ms), "ms_median": round(statistics.median(ms), 2),
                                      "ms_p95": round(sorted(ms)[int(0.95 * (len(ms) - 1))], 2),
                                      "peak_alloc_mb": round(torch.cuda.max_memory_allocated() / 2**20)}
        del m

    pairs = {
        "inside_jpg_vs_square_jpg": ("inside512_jpg85", "square512_jpg85"),
        "padding_effect_inside_png_vs_square_png": ("inside512_png", "square512_png"),
        "jpeg_effect_square_png_vs_jpg": ("square512_png", "square512_jpg85"),
        "decode_route_rawpy_vs_production_square_jpg": ("square512_jpg85_rawpy", "square512_jpg85"),
    }
    groups = {"all": items, **{s: [i for i in items if i["stratum"] == s] for s in SHAPES}}
    comparisons = {}
    for mname in MODELS:
        comparisons[mname] = {}
        for g, gi in groups.items():
            comparisons[mname][g] = {}
            for name, (a, b) in pairs.items():
                rows = [i["scores"][mname] for i in gi if a in i.get("scores", {}).get(mname, {}) and b in i["scores"][mname]]
                comparisons[mname][g][name] = compare([r[a] for r in rows], [r[b] for r in rows])

    def count(key):
        out = {}
        for i in items:
            out[i[key]] = out.get(i[key], 0) + 1
        return out

    nef = [i for i in items if "rawpy_decode_ms" in i]
    out = {
        "host": "RTX 3070 8 GB, image-scoring-gpu-shell",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seed": args.seed, "per_cell": args.per_cell, "nef_scan_limit": args.scan,
        "sampling": sstats,
        "counts": {"stratum": count("stratum"), "source": count("source"), "camera": count("camera"),
                   "route": count("route")},
        "decode_ms_median": {"production": round(statistics.median(i["decode_ms"] for i in items), 1),
                             "rawpy_nef": round(statistics.median(i["rawpy_decode_ms"] for i in nef), 1) if nef else None},
        "inferences_failed": failed_inf,
        "failures": failures,
        "perf": perf,
        "comparisons": comparisons,
        "photos": [{k: i[k] for k in ("id", "camera", "source", "stratum", "w", "h", "route", "decoded_w",
                                      "decoded_h", "decode_ms") if k in i}
                   | ({"rawpy_decode_ms": i["rawpy_decode_ms"]} if "rawpy_decode_ms" in i else {})
                   | {"scores": i.get("scores", {})} for i in items],
    }
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("sampling", "counts", "decode_ms_median", "inferences_failed")}, indent=2))


if __name__ == "__main__":
    main()
