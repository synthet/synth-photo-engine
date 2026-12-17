"""TensorFlow models in a separate process: measurements for #904 T-3 (af-oytce).

The parent holds the torch scorers (LIQE, TOPIQ, ARNIQA) on CUDA, as a WebUI would; the
TensorFlow models (MUSIQ SPAQ / AVA and the culling MobileNetV2) run in a child process:

    http     arm A: the real GPU-runner app (modules.remote_gpu.server.create_app) on loopback,
             with a provider that loads only the TensorFlow models; the parent calls it with
             GpuRunnerClient pointed at loopback (no fallback chain, no retries).
    spawn    arm B: a multiprocessing "spawn" worker per batch, fed image paths over a Pipe.
    inproc   control: every model in one process, as production scoring does today.

Run each arm as its own process in image-scoring-gpu-shell while nothing else uses the GPU:

    python scripts/research/tf_subprocess/split_bench.py --arm http  --out <dir>
    python scripts/research/tf_subprocess/split_bench.py --arm spawn --out <dir>
    python scripts/research/tf_subprocess/split_bench.py --arm inproc --out <dir>
    python scripts/research/tf_subprocess/split_bench.py --arm spawn --kill --out <dir>

Inputs are T-2's production 512 px renditions (--renditions) and T-2's TF Hub scores as the
reference (--ref); each image row records its absolute difference from the reference (TF Hub
MUSIQ is not bit-stable across processes, so summarize.py compares arms with that spread). The kill test SIGKILLs
the child itself (between two images and in the middle of a request) as a stand-in for the
kernel OOM killer, which sends the same signal; no real out-of-memory condition is provoked.

Writes <out>/<arm>[-kill].jsonl (steps and per-image rows), <arm>[-kill].samples.jsonl
(per-second memory of parent and child) and, for --kill, <arm>-kill.result.json.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "memory_profile"))
from memlib import count_mapped_libs, parse_meminfo_available, parse_smaps_rollup, parse_status  # noqa: E402

PORT = 7891
MUSIQ = ("spaq", "ava")


# --------------------------------------------------------------------------- measurement

def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def kb_field(text: str, key: str) -> int | None:
    """One "Key:   123 kB" value from a /proc text, or None."""
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name == key:
            parts = rest.split()
            if parts and parts[0].isdigit():
                return int(parts[0])
    return None


def proc_mem(pid: int | None, libs: bool = False) -> dict:
    """RSS / PSS / swap of one process, in MB; with libs, the mapped TF / torch / CUDA libraries."""
    if not pid:
        return {}
    smaps_text = _read(f"/proc/{pid}/smaps_rollup")
    status_text = _read(f"/proc/{pid}/status")
    smaps, status = parse_smaps_rollup(smaps_text), parse_status(status_text)
    mb = lambda kb: None if kb is None else round(kb / 1024)  # noqa: E731
    out = {"rss_mb": mb(status.get("VmRSS")), "hwm_mb": mb(status.get("VmHWM")),
           "anon_mb": mb(status.get("RssAnon")), "file_mb": mb(status.get("RssFile")),
           "pss_mb": mb(smaps.get("Pss")), "pss_anon_mb": mb(smaps.get("Pss_Anon")),
           "pss_file_mb": mb(smaps.get("Pss_File")),
           "swap_mb": mb(kb_field(status_text, "VmSwap")), "swap_pss_mb": mb(kb_field(smaps_text, "SwapPss"))}
    if libs:
        out["libs"] = {k: v for k, v in count_mapped_libs(_read(f"/proc/{pid}/maps")).items() if v}
    return out


def gpu_used_mb() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
        return int(out[0]) if out else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def vm_avail_mb() -> int | None:
    kb = parse_meminfo_available(_read("/proc/meminfo"))
    return None if kb is None else round(kb / 1024)


class Recorder:
    """Step lines and per-image rows to <name>.jsonl; a 1 s sampler to <name>.samples.jsonl."""

    def __init__(self, out: Path, name: str) -> None:
        out.mkdir(parents=True, exist_ok=True)
        self.fh = open(out / f"{name}.jsonl", "w", encoding="utf-8")
        self.samples = open(out / f"{name}.samples.jsonl", "w", encoding="utf-8")
        self.child_pid: int | None = None
        self.t0 = time.time()
        self._stop = threading.Event()
        threading.Thread(target=self._sample_loop, daemon=True).start()

    def snapshot(self, libs: bool = False) -> dict:
        parent, child = proc_mem(os.getpid(), libs), proc_mem(self.child_pid, libs)
        total_pss = (parent.get("pss_mb") or 0) + (child.get("pss_mb") or 0)
        return {"t": round(time.time() - self.t0, 3), "parent": parent, "child": child,
                "child_pid": self.child_pid, "total_pss_mb": total_pss,
                "vm_avail_mb": vm_avail_mb(), "gpu_used_mb": gpu_used_mb()}

    def _sample_loop(self) -> None:
        while not self._stop.wait(1.0):
            self.samples.write(json.dumps(self.snapshot()) + "\n")
            self.samples.flush()

    def step(self, name: str, **extra) -> dict:
        line = {"kind": "step", "step": name, **self.snapshot(libs=True), **extra,
                "tf_loaded": "tensorflow" in sys.modules, "torch_loaded": "torch" in sys.modules}
        self.fh.write(json.dumps(line) + "\n")
        self.fh.flush()
        return line

    def row(self, **row) -> None:
        self.fh.write(json.dumps({"kind": "image", **row}) + "\n")
        self.fh.flush()

    def close(self) -> None:
        self._stop.set()
        self.fh.close()
        self.samples.close()


# --------------------------------------------------------------------------- TF side (child)

def _tf_flags() -> dict:
    import tensorflow as tf

    gpus = tf.config.list_physical_devices("GPU")
    return {"tf_gpus": len(gpus),
            "memory_growth": [tf.config.experimental.get_memory_growth(g) for g in gpus],
            "torch_imported": "torch" in sys.modules}


def _load_tf_models():
    """MUSIQ SPAQ / AVA through the production backend, MobileNetV2 through ClusteringEngine."""
    from modules.clustering import ClusteringEngine
    from modules.remote_gpu.client import local_inference, mark_serving
    from scripts.python.run_all_musiq_models import MultiModelMUSIQ

    mark_serving()
    backend = MultiModelMUSIQ(musiq_engine="tensorflow")
    for m in MUSIQ:
        if not backend.load_model(m):
            raise RuntimeError(f"TF Hub {m} failed to load")
    with local_inference():
        engine = ClusteringEngine()
        engine.load_model()
    return backend, engine.model


def spawn_worker(conn) -> None:
    """Arm B child: load, report ready, then answer requests until None."""
    t0 = time.perf_counter()
    backend, embed = _load_tf_models()
    conn.send({"ready": True, "load_seconds": round(time.perf_counter() - t0, 3), **_tf_flags()})
    while True:
        msg = conn.recv()
        if msg is None:
            break
        t = time.perf_counter()
        if msg["op"] == "score":
            out = {m: backend.predict_quality(msg["path"], m) for m in MUSIQ}
        else:
            import numpy as np

            batch = np.frombuffer(msg["data"], dtype=np.float32).reshape(msg["shape"])
            out = {"vectors_shape": list(embed.predict(batch, verbose=0).shape)}
        conn.send({"result": out, "inference_seconds": time.perf_counter() - t})


def serve(port: int) -> None:
    """Arm A child: the GPU-runner app on loopback with a TensorFlow-only scoring host."""
    import uvicorn

    from modules.engines.host import MultiModelHost
    from modules.engines.musiq_model import make_musiq_wrappers
    from modules.engines.registry import ModelRegistry
    from modules.remote_gpu.client import mark_serving
    from modules.remote_gpu.server import ModelProvider, configure_tensorflow_devices, create_app

    class TfOnlyProvider(ModelProvider):
        def scoring_host(self):
            def build():
                from scripts.python.run_all_musiq_models import MultiModelMUSIQ

                backend = MultiModelMUSIQ(musiq_engine="tensorflow")
                registry = ModelRegistry()
                for wrapper in make_musiq_wrappers(backend, names=list(MUSIQ)):
                    registry.register(wrapper)
                host = MultiModelHost(backend=backend, registry=registry,
                                      version=getattr(backend, "VERSION", None))
                failed = [n for n, ok in host.load_enabled_and_shadow().items() if not ok]
                if failed:
                    raise RuntimeError(f"failed to load {failed}")
                return host
            return self._get("scoring", build)

    configure_tensorflow_devices()
    mark_serving()
    uvicorn.run(create_app(token="", provider=TfOnlyProvider()), host="127.0.0.1", port=port,
                log_level="warning")


# --------------------------------------------------------------------------- child handles (parent)

class SpawnChild:
    def __init__(self) -> None:
        ctx = mp.get_context("spawn")
        self.conn, child_conn = ctx.Pipe()
        self.proc = ctx.Process(target=spawn_worker, args=(child_conn,), daemon=True)
        self.proc.start()
        self.pid = self.proc.pid
        self.ready = self.conn.recv()

    def score(self, path: str) -> tuple[dict, float]:
        self.conn.send({"op": "score", "path": path})
        msg = self.conn.recv()
        return msg["result"], msg["inference_seconds"]

    def embed(self, batch) -> tuple[dict, float]:
        self.conn.send({"op": "embed", "data": batch.tobytes(), "shape": list(batch.shape)})
        msg = self.conn.recv()
        return msg["result"], msg["inference_seconds"]

    def stop(self) -> None:
        try:
            self.conn.send(None)
        except OSError:
            pass
        self.proc.join(30)

    def kill(self) -> None:
        os.kill(self.pid, signal.SIGKILL)
        self.proc.join(30)


class HttpChild:
    def __init__(self, port: int = PORT) -> None:
        from modules.remote_gpu.client import GpuRunnerClient
        from modules.remote_gpu.resilience import RetryPolicy

        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve", str(port)],
                                     env={**os.environ, "PYTHONPATH": os.environ.get("PYTHONPATH", "/app")})
        self.pid = self.proc.pid
        self.client = GpuRunnerClient(f"http://127.0.0.1:{port}", "", timeout=600,
                                      retry=RetryPolicy(max_retries=0))
        t0 = time.perf_counter()
        import httpx

        while True:
            if self.proc.poll() is not None:
                raise RuntimeError("runner exited during start-up")
            try:
                if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        self.ready = {"healthz_seconds": round(time.perf_counter() - t0, 3)}

    def score(self, path: str) -> tuple[dict, float]:
        from modules.remote_gpu.contract import SCORING

        with open(path, "rb") as fh:
            data = fh.read()
        res = self.client.call(SCORING, {"external_scores": {}}, data, filename=os.path.basename(path))
        scores = {m: (res["models"].get(m) or {}).get("score") for m in MUSIQ}
        return scores, float(sum((res["models"].get(m) or {}).get("inference_time_seconds") or 0 for m in MUSIQ))

    def embed(self, batch) -> tuple[dict, float | None]:
        from modules.remote_gpu.contract import EMBEDDING, encode_array

        res = self.client.call(EMBEDDING, {}, encode_array(batch))
        return {"vectors_shape": list(getattr(res["vectors"], "shape", None) or [len(res["vectors"])])}, None

    def stop(self) -> None:
        self.proc.terminate()
        self.proc.wait(30)

    def kill(self) -> None:
        os.kill(self.pid, signal.SIGKILL)
        self.proc.wait(30)


# --------------------------------------------------------------------------- parent

def load_torch_scorers() -> dict:
    from modules.arniqa import ArniqaScorer
    from modules.liqe import LiqeScorer
    from modules.topiq import TopiqScorer

    return {"liqe": LiqeScorer(device="cuda"), "topiq": TopiqScorer(device="cuda"),
            "arniqa": ArniqaScorer(device="cuda")}


def load_ref(path: Path, ids: list[int]) -> dict:
    ref = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("pass", "main") == "main" and r["id"] in ids:
            ref[r["id"]] = {m: r[m] for m in MUSIQ}
    return ref


def embed_batch(n: int = 32):
    import numpy as np

    rng = np.random.default_rng(904)
    return rng.uniform(-1, 1, size=(n, 224, 224, 3)).astype(np.float32)  # 19.3 MB for n=32


def run_split(args, rec: Recorder, ids: list[int], ref: dict, name: str) -> int:
    import torch

    rec.step("python_start")
    scorers = load_torch_scorers()
    first = str(args.renditions / f"{ids[0]}.jpg")
    for s in scorers.values():
        s.predict(first)
    torch.cuda.synchronize()
    rec.step("parent_torch_loaded")

    def start():
        t0 = time.perf_counter()
        child = SpawnChild() if args.arm == "spawn" else HttpChild()
        rec.child_pid = child.pid
        ready_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        child.score(first)  # first request: model load (http) or warm-up (spawn)
        first_s = time.perf_counter() - t1
        rec.step("child_ready", startup_seconds=round(ready_s, 3), first_request_seconds=round(first_s, 3),
                 child_ready=child.ready)
        return child

    child = start()
    # The runner reports each score rounded to 2 places (MultiModelHost._run_one); the spawn
    # worker returns the raw float. Each is compared exactly with the reference at its precision.
    as_ref = (lambda v: round(v, 2)) if args.arm == "http" else (lambda v: v)  # noqa: E731
    # TF Hub MUSIQ is not bit-stable across processes, so rows carry the absolute difference
    # from the reference; summarize.py compares it with the spread between two in-process runs.
    kills = {20: "between", 40: "mid_request"} if args.kill else {}
    mid_request = []
    scored: dict[int, dict] = {}
    attempts: dict[int, int] = {}
    respawns = []
    for k, image_id in enumerate(ids):
        path = str(args.renditions / f"{image_id}.jpg")
        if kills.get(k) == "between":
            child.kill()
            rec.step("killed_between", image_index=k)
        while True:
            attempts[image_id] = attempts.get(image_id, 0) + 1
            try:
                if kills.get(k) == "mid_request" and attempts[image_id] == 1:
                    # Send the request on a thread, SIGKILL the child while it is in flight.
                    box: dict = {}

                    def inflight(c=child, p=path, b=box):
                        try:
                            b["result"] = c.score(p)
                        except Exception as exc:  # noqa: BLE001
                            b["error"] = f"{type(exc).__name__}: {exc}"[:300]

                    th = threading.Thread(target=inflight)
                    th.start()
                    time.sleep(0.01)
                    child.kill()
                    th.join(60)
                    mid_request.append({"image_index": k, "request_failed": "error" in box,
                                        "error": box.get("error")})
                    raise RuntimeError("child killed mid-request")
                t = time.perf_counter()
                tf_scores, inference_s = child.score(path)
                rtt = time.perf_counter() - t
                break
            except Exception as exc:  # noqa: BLE001 - the child died; respawn and retry this image
                t_detect = time.perf_counter()
                rec.step("child_failure", image_index=k, error=f"{type(exc).__name__}: {exc}"[:300])
                child = start()
                respawns.append({"image_index": k, "error": type(exc).__name__,
                                 "respawn_seconds": round(time.perf_counter() - t_detect, 3)})
        t = time.perf_counter()
        torch_scores = {m: s.predict(path).get("score") for m, s in scorers.items()}
        torch_s = time.perf_counter() - t
        scored[image_id] = tf_scores
        rec.row(image_index=k, id=image_id, tf=tf_scores, torch=torch_scores, rtt_seconds=rtt,
                child_inference_seconds=inference_s, torch_seconds=torch_s,
                ref_absdiff={m: abs(tf_scores[m] - as_ref(ref[image_id][m])) for m in MUSIQ})
        if k in (49, len(ids) - 1):
            rec.step(f"steady_{k + 1}")

    batch = embed_batch()
    for rep in range(6):
        t = time.perf_counter()
        out, inference_s = child.embed(batch)
        rec.row(kind_detail="embed", rep=rep, rtt_seconds=time.perf_counter() - t,
                child_inference_seconds=inference_s, batch_mb=round(batch.nbytes / 2**20, 1), out=out)
    rec.step("both_alive_end")

    child.stop()
    rec.child_pid = None
    time.sleep(5)
    rec.step("child_exited")

    from scripts.python.run_all_musiq_models import MultiModelMUSIQ

    MultiModelMUSIQ(skip_gpu=True)
    rec.step("parent_cpu_backend", note="MultiModelMUSIQ(skip_gpu=True), as RemoteScoringHost builds it")

    if args.kill:
        # Survival (the parent writes its last step) and "every image once" are checked by
        # summarize.py from the run rows; this file records what the parent saw.
        result = {"respawns": respawns,
                  "retried_images": {str(i): n for i, n in attempts.items() if n > 1},
                  "mid_request": mid_request}
        (args.out / f"{name}.result.json").write_text(json.dumps(result, indent=1))
    return 0


def run_inproc(args, rec: Recorder, ids: list[int], ref: dict, name: str) -> int:
    """Control: TF first (as MultiModelMUSIQ sets up the GPU in production), then torch, one process."""
    rec.step("python_start")
    t0 = time.perf_counter()
    backend, embed = _load_tf_models()
    rec.step("tf_loaded", load_seconds=round(time.perf_counter() - t0, 3), **_tf_flags())
    scorers = load_torch_scorers()
    first = str(args.renditions / f"{ids[0]}.jpg")
    for s in scorers.values():
        s.predict(first)
    for m in MUSIQ:
        backend.predict_quality(first, m)
    rec.step("all_loaded")
    for k, image_id in enumerate(ids):
        path = str(args.renditions / f"{image_id}.jpg")
        t = time.perf_counter()
        tf_scores = {m: backend.predict_quality(path, m) for m in MUSIQ}
        tf_s = time.perf_counter() - t
        t = time.perf_counter()
        torch_scores = {m: s.predict(path).get("score") for m, s in scorers.items()}
        rec.row(image_index=k, id=image_id, tf=tf_scores, torch=torch_scores, rtt_seconds=tf_s,
                child_inference_seconds=tf_s, torch_seconds=time.perf_counter() - t,
                ref_absdiff={m: abs(tf_scores[m] - ref[image_id][m]) for m in MUSIQ})
        if k in (49, len(ids) - 1):
            rec.step(f"steady_{k + 1}")
    batch = embed_batch()
    for rep in range(6):
        t = time.perf_counter()
        embed.predict(batch, verbose=0)
        dt = time.perf_counter() - t
        rec.row(kind_detail="embed", rep=rep, rtt_seconds=dt, child_inference_seconds=dt,
                batch_mb=round(batch.nbytes / 2**20, 1))
    rec.step("end")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=("http", "spawn", "inproc"))
    ap.add_argument("--kill", action="store_true")
    ap.add_argument("--out", type=Path, default=Path(".agent/scratch/tf_subprocess/runs"))
    ap.add_argument("--renditions", type=Path, default=Path(".agent/scratch/torch_engine/cohort/renditions"))
    ap.add_argument("--ref", type=Path, default=Path(".agent/scratch/torch_engine/cohort/tf_scores.jsonl"))
    ap.add_argument("--ids", type=Path, default=Path("docs/reports/tf-subprocess-split-2026-12-07/ids.json"))
    ap.add_argument("--tag", default="", help="suffix for the output names, e.g. a repeat number")
    ap.add_argument("--serve", type=int, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.serve:
        serve(args.serve)
        return 0
    if not args.arm:
        ap.error("--arm is required")
    ids = json.loads(args.ids.read_text())["ids"]
    ref = load_ref(args.ref, ids)
    name = args.arm + ("-kill" if args.kill else "") + (f"-{args.tag}" if args.tag else "")
    rec = Recorder(args.out, name)
    rec.step("baseline", gpu_idle_note="expect about 228 MB with nothing else on the GPU")
    try:
        return (run_inproc if args.arm == "inproc" else run_split)(args, rec, ids, ref, name)
    finally:
        rec.close()


if __name__ == "__main__":
    sys.exit(main())
