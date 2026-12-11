"""MobileNetV2: production Keras vs the torch port on real photos (af-gtiww T-1, af-vbhl9).

Stages, each in its own process so the torch stage can prove it never imports TensorFlow:

    # list images: a seeded sample of a folder tree, or T-4's cohort (read-only SQL)
    python scripts/research/torch_engine/mnv2_production_parity.py list --folder /mnt/d/Photos --n 200 --seed 904 --out OUT/paths.txt
    python scripts/research/torch_engine/mnv2_production_parity.py list --cohort docs/reports/onnx-engines-2026-12-06/cohort.json --out OUT/paths.txt
    python scripts/research/torch_engine/mnv2_production_parity.py embed --engine tf --paths OUT/paths.txt --out OUT/tf.npy
    python scripts/research/torch_engine/mnv2_production_parity.py embed --engine torch --paths OUT/paths.txt --out OUT/torch.npy
    python scripts/research/torch_engine/mnv2_production_parity.py compare --tf OUT/tf.npy --torch OUT/torch.npy --paths OUT/paths.txt

``embed`` loads each image exactly as ``ClusteringEngine.extract_features`` does
(``open_image_for_ml``, RGB, 224x224 LANCZOS, ``preprocess_input``). ``compare`` reports
cosine per image, and whether culling (AgglomerativeClustering, cosine, average linkage, at
``clustering.default_threshold`` and ``culling.default_threshold``) and similar search (top-10
cosine neighbours, as pgvector ``<=>`` ranks them) give the same result on both vector sets.
Prints JSON with no file paths.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

import numpy as np

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".nef", ".nrw", ".cr2", ".cr3", ".arw", ".dng", ".tif", ".tiff"}


def _list(args) -> int:
    if args.cohort:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "onnx_engines"))
        from prepare_cohort import _draw  # read-only SQL, same images and order as T-4

        cohort = json.loads(Path(args.cohort).read_text(encoding="utf-8"))
        ids = [row["id"] for row in cohort["images"]]
        rows = _draw(len(ids), int(cohort["seed"]), ids)
        paths = [str(r["mnv2_path"]) for r in rows]  # thumbnail when present, as T-4 embedded
    else:
        files = sorted(str(p) for p in Path(args.folder).rglob("*") if p.suffix.lower() in IMAGE_EXT)
        random.Random(args.seed).shuffle(files)
        paths = sorted(files[: args.n])
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(paths) + "\n", encoding="utf-8")
    print(json.dumps({"listed": len(paths)}))
    return 0


def _embed(args) -> int:
    from PIL import Image

    from modules.engines.mobilenet_v2_torch import TorchMobileNetV2Embedder, preprocess_input
    from modules.thumbnails import open_image_for_ml

    paths = Path(args.paths).read_text(encoding="utf-8").split()
    if args.engine == "tf":
        from tensorflow.keras.applications import MobileNetV2

        model = MobileNetV2(weights="imagenet", include_top=False, pooling="avg", input_shape=(224, 224, 3))
    else:
        model = TorchMobileNetV2Embedder()
    out = []
    for start in range(0, len(paths), args.batch):
        batch = []
        for path in paths[start : start + args.batch]:
            img = open_image_for_ml(path).convert("RGB").resize((224, 224), Image.LANCZOS)
            batch.append(preprocess_input(np.array(img, dtype=np.float32)))
        out.append(model.predict(np.array(batch), verbose=0))
    np.save(args.out, np.concatenate(out).astype(np.float32))
    report = {"engine": args.engine, "n": len(paths)}
    if args.engine == "torch":
        report["tensorflow_imported"] = "tensorflow" in sys.modules
    print(json.dumps(report))
    return 1 if report.get("tensorflow_imported") else 0


def _neighbours(emb: np.ndarray, k: int) -> np.ndarray:
    unit = emb / np.linalg.norm(emb, axis=1, keepdims=True)
    sim = unit @ unit.T
    np.fill_diagonal(sim, -np.inf)
    return np.argsort(-sim, axis=1, kind="stable")[:, :k]


def _compare(args) -> int:
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.metrics import adjusted_rand_score

    from modules import config

    tf_emb, torch_emb = np.load(args.tf), np.load(args.torch)
    cos = (tf_emb * torch_emb).sum(1) / np.linalg.norm(tf_emb, axis=1) / np.linalg.norm(torch_emb, axis=1)
    report = {
        "n": int(len(cos)),
        "cosine": {"min": float(cos.min()), "median": float(np.median(cos)), "below_0.9999": int((cos < 0.9999).sum())},
        "culling": {},
    }
    thresholds = {
        "clustering.default_threshold": config.get_config_section("clustering").get("default_threshold", 0.15),
        "culling.default_threshold": config.get_config_section("culling").get("default_threshold", 0.24),
    }
    for name, threshold in thresholds.items():
        labels = [
            AgglomerativeClustering(n_clusters=None, distance_threshold=threshold, metric="cosine", linkage="average").fit_predict(e)
            for e in (tf_emb, torch_emb)
        ]
        report["culling"][name] = {
            "threshold": threshold,
            "clusters_tf": int(len(set(labels[0]))),
            "clusters_torch": int(len(set(labels[1]))),
            "adjusted_rand": float(adjusted_rand_score(*labels)),
            "identical": bool(adjusted_rand_score(*labels) == 1.0),
        }
    k = min(10, len(cos) - 1)
    a, b = _neighbours(tf_emb, k), _neighbours(torch_emb, k)
    report["similar_top10"] = {
        "k": k,
        "same_list_and_order": int(sum((x == y).all() for x, y in zip(a, b))),
        "same_set": int(sum(set(x) == set(y) for x, y in zip(a, b))),
        "mean_overlap": float(np.mean([len(set(x) & set(y)) / k for x, y in zip(a, b)])),
    }
    print(json.dumps(report, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="stage", required=True)
    p = sub.add_parser("list")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--folder")
    src.add_argument("--cohort")
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--seed", type=int, default=904)
    p.add_argument("--out", required=True)
    p = sub.add_parser("embed")
    p.add_argument("--engine", choices=("tf", "torch"), required=True)
    p.add_argument("--paths", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--batch", type=int, default=32)
    p = sub.add_parser("compare")
    p.add_argument("--tf", required=True)
    p.add_argument("--torch", required=True)
    p.add_argument("--paths", required=True)
    args = parser.parse_args(argv)
    return {"list": _list, "embed": _embed, "compare": _compare}[args.stage](args)


if __name__ == "__main__":
    sys.exit(main())
