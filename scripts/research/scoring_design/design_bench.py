"""Scoring loop orders, model residency between phases and overlapping GPU phases (#904 T-5).

One process per run, in image-scoring-gpu-shell, on an otherwise idle GPU and VM. Every design
drives the same production scorers (MUSIQ SPAQ / AVA through MultiModelMUSIQ, LIQE, TOPIQ,
ARNIQA wrappers from modules.engines) through their own load() / predict(path), on T-2's 512 px
production renditions, so only the loop order differs:

    --design image         for each image: every model, then finalize the image (production order)
    --design micro --k K   for each batch of K images: every model over the batch, then finalize
    --design model         every model resident; for each model: every image; finalize at the end
    --design model-unload  for each model: load, every image, unload; TF models last

Finalize = compute_all() over the five scores, as ResultWorker does, written to a JSONL ledger
(never the database). --kill-after N SIGKILLs the process after N predictions (an OOM stand-in);
--resume reads the ledger, skips finished (image, model) pairs and finalizes what it can.

    --phases [--release]   scoring (image-major), then culling (MobileNetV2 embeddings), then keywords
                           (CLIP keywords and BLIP captions); --release drops each phase's models first
    --overlap              scoring and keywords at the same time in two threads of one process

A watchdog ends the run (exit 3) if the VM's MemAvailable drops below --min-avail-mb.
"""

from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

_SB = Path(__file__).resolve().parents[1] / "tf_subprocess" / "split_bench.py"
_spec = importlib.util.spec_from_file_location("split_bench", _SB)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)  # Recorder, proc_mem, gpu_used_mb, vm_avail_mb

TORCH_MODELS = ("liqe", "topiq", "arniqa")
TF_MODELS = ("spaq", "ava")
ORDER = TORCH_MODELS + TF_MODELS  # model-major runs TF last: in-process TF gives no RAM back (T-1)


# --------------------------------------------------------------------------- models

class Scorers:
    """The five production scorers, built the way the production registry builds them."""

    def __init__(self) -> None:
        from modules.remote_gpu.client import local_inference, mark_serving

        mark_serving()
        self._local = local_inference
        self.backend = None
        self.wrappers: dict = {}

    def load(self, name: str) -> float:
        t = time.perf_counter()
        with self._local():
            if name in TF_MODELS:
                if self.backend is None:
                    from scripts.python.run_all_musiq_models import MultiModelMUSIQ

                    self.backend = MultiModelMUSIQ(musiq_engine="tensorflow")
                from modules.engines.musiq_model import make_musiq_wrappers

                w = make_musiq_wrappers(self.backend, names=[name])[0]
            else:
                from modules.engines.arniqa_model import ArniqaModelWrapper
                from modules.engines.liqe_model import LiqeModelWrapper
                from modules.engines.topiq_model import TopiqModelWrapper

                w = {"liqe": LiqeModelWrapper, "topiq": TopiqModelWrapper, "arniqa": ArniqaModelWrapper}[name]()
            if not w.load():
                raise RuntimeError(f"{name} failed to load")
        if "Remote" in type(w).__name__ or "Remote" in type(getattr(w, "_scorer", None)).__name__:
            raise RuntimeError(f"{name} was built as a remote proxy")
        self.wrappers[name] = w
        return time.perf_counter() - t

    def predict(self, name: str, path: str) -> float | None:
        out = self.wrappers[name].predict(path)
        return out.get("score") if out.get("status") == "success" else None

    def unload(self, name: str) -> float:
        t = time.perf_counter()
        w = self.wrappers.pop(name)
        if name in TF_MODELS:
            self.backend.models.pop(name, None)
        else:
            w._scorer = None
        w._loaded = False
        del w
        release_memory(tf=name in TF_MODELS and not any(n in TF_MODELS for n in self.wrappers))
        return time.perf_counter() - t


def release_memory(tf: bool = False) -> None:
    gc.collect()
    if "torch" in sys.modules:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    if tf and "tensorflow" in sys.modules:
        import tensorflow as tf_mod

        tf_mod.keras.backend.clear_session()
        gc.collect()


def finalize(scores: dict[str, float]) -> dict:
    """compute_all over the wrappers' normalized scores, as the result step does."""
    from modules import score_normalization as snorm
    from modules.engines.musiq_model import _MUSIQ_RANGES

    ranges = {"liqe": (1.0, 5.0), "topiq": (0.0, 1.0), "arniqa": (0.0, 1.0), **_MUSIQ_RANGES}
    norm = {m: max(0.0, min(1.0, (s - ranges[m][0]) / (ranges[m][1] - ranges[m][0]))) for m, s in scores.items()}
    return snorm.compute_all(norm)


# --------------------------------------------------------------------------- ledger

class Ledger:
    """Per (image, model) score rows and per-image final rows; the resume state."""

    def __init__(self, path: Path, resume: bool) -> None:
        self.scores: dict[int, dict[str, float]] = {}
        self.final: set[int] = set()
        if resume and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:  # a line cut by the kill
                    continue
                if r["kind"] == "score":
                    self.scores.setdefault(r["id"], {})[r["model"]] = r["score"]
                elif r["kind"] == "final":
                    self.final.add(r["id"])
        self.fh = open(path, "a" if resume else "w", encoding="utf-8")

    def has(self, image_id: int, model: str) -> bool:
        return model in self.scores.get(image_id, {})

    def score(self, image_id: int, model: str, value) -> None:
        self.scores.setdefault(image_id, {})[model] = value
        self.fh.write(json.dumps({"kind": "score", "id": image_id, "model": model, "score": value}) + "\n")
        self.fh.flush()

    def finalize(self, image_id: int) -> bool:
        s = self.scores.get(image_id, {})
        if image_id in self.final or any(s.get(m) is None for m in ORDER):
            return False
        res = finalize(s)
        self.final.add(image_id)
        self.fh.write(json.dumps({"kind": "final", "id": image_id, "general": res["general"],
                                  "rating": res["rating"], "label": res["label"]}) + "\n")
        self.fh.flush()
        return True


# --------------------------------------------------------------------------- designs

class Counter:
    def __init__(self, kill_after: int | None) -> None:
        self.n = 0
        self.kill_after = kill_after

    def tick(self) -> None:
        self.n += 1
        if self.kill_after and self.n >= self.kill_after:
            os.kill(os.getpid(), signal.SIGKILL)


def run_design(args, rec, ids: list[int]) -> dict:
    sc = Scorers()
    ledger = Ledger(args.out / f"{args.ledger or args.name}.ledger.jsonl", args.resume)
    count = Counter(args.kill_after)
    path = lambda i: str(args.renditions / f"{i}.jpg")  # noqa: E731
    redone_skipped = sum(len(v) for v in ledger.scores.values())
    rec.step("start", resumed_pairs=redone_skipped, resumed_final=len(ledger.final))
    load_s, unload_s, t_infer = {}, {}, 0.0

    def score(i: int, m: str) -> None:
        nonlocal t_infer
        if ledger.has(i, m):
            return
        t = time.perf_counter()
        v = sc.predict(m, path(i))
        t_infer += time.perf_counter() - t
        ledger.score(i, m, v)
        count.tick()

    t0 = time.perf_counter()
    if args.design in ("image", "micro", "model"):
        for m in ORDER:
            load_s[m] = round(sc.load(m), 3)
        rec.step("all_loaded", load_seconds=load_s)
    if args.design == "image":
        for k, i in enumerate(ids):
            for m in ORDER:
                score(i, m)
            ledger.finalize(i)
            if k in (49, len(ids) - 1):
                rec.step(f"images_{k + 1}")
    elif args.design == "micro":
        for b in range(0, len(ids), args.k):
            batch = ids[b:b + args.k]
            for m in ORDER:
                for i in batch:
                    score(i, m)
            for i in batch:
                ledger.finalize(i)
            if b == 0:
                rec.step("first_batch")
    else:
        for m in ORDER:
            if args.design == "model-unload":
                rec.step(f"before_load_{m}")
                load_s[m] = round(sc.load(m), 3)
            for i in ids:
                score(i, m)
            rec.step(f"model_done_{m}")
            if args.design == "model-unload":
                unload_s[m] = round(sc.unload(m), 3)
                rec.step(f"unloaded_{m}", unload_seconds=unload_s[m])
        for i in ids:
            ledger.finalize(i)
    wall = time.perf_counter() - t0
    rec.step("end", wall_seconds=round(wall, 3), inference_seconds=round(t_infer, 3),
             predictions=count.n, finalized=len(ledger.final), load_seconds=load_s, unload_seconds=unload_s)
    return {"wall_seconds": wall, "predictions": count.n, "finalized": len(ledger.final)}


# --------------------------------------------------------------------------- phases and overlap

def _culling_batches(args, ids: list[int], k: int = 32):
    import numpy as np
    from PIL import Image
    from tensorflow.keras.applications.mobilenet_v2 import preprocess_input

    for b in range(0, len(ids), k):
        arr = np.stack([np.asarray(Image.open(args.renditions / f"{i}.jpg").convert("RGB").resize((224, 224)),
                                   dtype=np.float32) for i in ids[b:b + k]])
        yield preprocess_input(arr)


def load_culling():
    from modules.clustering import ClusteringEngine
    from modules.remote_gpu.client import local_inference

    with local_inference():
        engine = ClusteringEngine()
        engine.load_model()
    if "Remote" in type(engine.model).__name__:
        raise RuntimeError("culling model was built as a remote proxy")
    return engine.model


def load_keywords():
    from modules.tagging import CaptionGenerator, KeywordScorer

    kw, cap = KeywordScorer(device="cuda"), CaptionGenerator(device="cuda")
    kw.load_model()
    cap.load_model()
    return kw, cap


def keywords_pass(kw, cap, args, ids: list[int]) -> None:
    for i in ids:
        p = str(args.renditions / f"{i}.jpg")
        kw.predict(p)
        cap.generate(p)


def run_phases(args, rec, ids: list[int]) -> dict:
    times = {}
    sc = Scorers()
    t = time.perf_counter()
    for m in ORDER:
        sc.load(m)
    for i in ids:
        for m in ORDER:
            sc.predict(m, str(args.renditions / f"{i}.jpg"))
    times["scoring"] = time.perf_counter() - t
    rec.step("scoring_done")
    if args.release:
        for m in list(TORCH_MODELS) + list(TF_MODELS):
            sc.unload(m)
        rec.step("scoring_released")
    t = time.perf_counter()
    model = load_culling()
    for batch in _culling_batches(args, ids):
        model.predict(batch, verbose=0)
    times["culling"] = time.perf_counter() - t
    rec.step("culling_done")
    if args.release:
        del model
        release_memory(tf=True)
        rec.step("culling_released")
    t = time.perf_counter()
    kw, cap = load_keywords()
    keywords_pass(kw, cap, args, ids)
    times["keywords"] = time.perf_counter() - t
    rec.step("keywords_done", phase_seconds={k: round(v, 2) for k, v in times.items()})
    return times


def run_overlap(args, rec, ids: list[int]) -> dict:
    """Scoring and keywords at once, models loaded first; then each alone, for the comparison."""
    sc = Scorers()
    for m in ORDER:
        sc.load(m)
    kw, cap = load_keywords()
    first = str(args.renditions / f"{ids[0]}.jpg")
    for m in ORDER:
        sc.predict(m, first)
    keywords_pass(kw, cap, args, ids[:1])
    rec.step("both_loaded")

    def scoring() -> None:
        for i in ids:
            for m in ORDER:
                sc.predict(m, str(args.renditions / f"{i}.jpg"))

    t = time.perf_counter()
    scoring()
    alone_scoring = time.perf_counter() - t
    t = time.perf_counter()
    keywords_pass(kw, cap, args, ids)
    alone_keywords = time.perf_counter() - t
    rec.step("sequential_done", scoring_seconds=round(alone_scoring, 2), keywords_seconds=round(alone_keywords, 2))
    th = [threading.Thread(target=scoring), threading.Thread(target=keywords_pass, args=(kw, cap, args, ids))]
    t = time.perf_counter()
    for x in th:
        x.start()
    for x in th:
        x.join()
    both = time.perf_counter() - t
    rec.step("overlap_done", overlap_seconds=round(both, 2),
             sequential_seconds=round(alone_scoring + alone_keywords, 2))
    return {"overlap": both, "sequential": alone_scoring + alone_keywords}


# --------------------------------------------------------------------------- main

def watchdog(rec, min_avail_mb: int) -> None:
    while True:
        avail = sb.vm_avail_mb()
        if avail is not None and avail < min_avail_mb:
            rec.step("watchdog_abort", vm_avail_mb=avail)
            os._exit(3)
        time.sleep(0.5)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--design", choices=("image", "micro", "model", "model-unload"))
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--phases", action="store_true")
    ap.add_argument("--release", action="store_true")
    ap.add_argument("--overlap", action="store_true")
    ap.add_argument("--kill-after", type=int, default=None, help="SIGKILL after this many predictions")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--ledger", help="ledger name to write or resume (default: --name)")
    ap.add_argument("--name", required=True, help="output name, e.g. image-r1")
    ap.add_argument("--out", type=Path, default=Path(".agent/scratch/scoring_design/runs"))
    ap.add_argument("--renditions", type=Path, default=Path(".agent/scratch/torch_engine/cohort/renditions"))
    ap.add_argument("--ids", type=Path, default=Path("docs/reports/tf-subprocess-split-2026-12-07/ids.json"))
    ap.add_argument("--min-avail-mb", type=int, default=1500)
    args = ap.parse_args(argv)
    ids = json.loads(args.ids.read_text())["ids"]
    rec = sb.Recorder(args.out, args.name)
    threading.Thread(target=watchdog, args=(rec, args.min_avail_mb), daemon=True).start()
    rec.step("baseline", config={k: str(v) for k, v in vars(args).items() if k not in ("out", "renditions", "ids")})
    try:
        if args.overlap:
            run_overlap(args, rec, ids)
        elif args.phases:
            run_phases(args, rec, ids)
        else:
            run_design(args, rec, ids)
    finally:
        rec.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
