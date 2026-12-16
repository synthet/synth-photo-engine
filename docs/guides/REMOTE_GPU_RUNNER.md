---
type: Runbook
title: Remote GPU runner
description: Run a phase's model inference in a Docker container on another PC. The host sends the full input, the runner returns the full output, and the host keeps every database and XMP write.
resource: guides/REMOTE_GPU_RUNNER.md
tags: [docs, guides, gpu, remote, docker, runner, okf]
timestamp: 2026-12-16T00:00:00Z
okf_version: 0.3
---

# Remote GPU runner

The GPU runner is a stateless HTTP service (`modules/remote_gpu/server.py`) in a Docker container on a machine with a GPU. A host phase routed to it keeps its normal flow (preprocessing, skip checks, persistence, XMP), and only the model forward pass crosses the network.

If the configured runner becomes unavailable, the host tries a runner on this machine, then (only when `fallback.embedded` is true) embedded inference in the host process. Both HTTP and embedded execution use `modules/remote_gpu/runtime.py`, so they run the same methods and return the same contract. Models for embedded fallback load only when it is first used; embedded inference is serialized across phases.

It is separate from the lease-worker design in [specs/remote-gpu-worker](../specs/remote-gpu-worker/INDEX.md) (#435). That design has the worker pull work and write Postgres itself; the runner opens no database at all.

## How it works

```mermaid
sequenceDiagram
  participant Runner as Host phase runner
  participant Proxy as Remote model proxy
  participant GPU as gpu-runner container
  Runner->>Proxy: same model call as a local run
  Proxy->>GPU: POST /v1/... (bearer token, config fingerprint, input)
  GPU->>GPU: same model class and method, temp file only
  GPU-->>Proxy: JSON result
  Proxy-->>Runner: same return value and side-effect attributes
  Runner->>Runner: existing persist and XMP
```

Each proxy in `modules/remote_gpu/proxies.py` subclasses the local model and overrides only its GPU method:

| Phase | Local class | Remote call | Input sent |
|---|---|---|---|
| `scoring` | `MultiModelHost.run_all_models` | `/v1/scoring/run_all_models` | The prepared file, after host RAW conversion and `scoring.model_preprocessing` |
| `keywords` | `KeywordScorer.predict`, `CaptionGenerator.generate`, accessibility CLIP ranking | `/v1/keywords/predict`, `/v1/keywords/caption`, `/v1/keywords/accessibility` | The file the phase already reads (a thumbnail for RAW); accessibility sends the prompt bank and optionally a stored image embedding |
| `culling` | MobileNetV2 `predict` in `ClusteringEngine` | `/v1/culling/embed` | The preprocessed float32 batch |
| `localization` | `BirdDetector._predict_raw_boxes`; `SceneClassifier` towers when `scene_route.enabled` | `/v1/detector/raw_boxes`, `/v1/localization/scene` | The decoded rendition, as lossless PNG |
| `bird_species` | `BioCLIPClassifier.classify` (and the bird-box rescan detector) | `/v1/bird_species/classify` | The upright decoded image, as lossless PNG |

The construction point is the only branch: `new_keyword_scorer()`, `new_caption_generator()`, `new_bioclip_classifier()`, `ClusteringEngine.load_model()`, `load_detector_context()`, `SceneRouter` and `ScoringRunner._init_shared_scorer()`. Cached models are rebuilt when `gpu_runner` switches a phase between `local` and `remote`, so no restart is needed. Scene scores are computed on the host from the runner's embeddings, after checking that both sides use the same prompt-set version. Box ranking, skip checks (`is_unchanged`), source hashes and `detector_config_hash` are all computed on the host, so a run is interchangeable with a local one. The runner reports its weights digest, which keeps `detector_config_hash` equal when both machines have the same weights.

## Set up the GPU machine

1. Clone this repo on the GPU PC.
2. Copy the host's `config.json` next to `docker-compose.gpu-runner.yml`. The runner rejects requests whose phase config differs from the host's (HTTP 409), and the host refuses to start the phase.
3. Seed `./models` from the host (`models/checkpoints`, `models/tfhub_cache`, detector weights). `.dockerignore` keeps `models/` and `config.json` out of the image, so the compose file bind-mounts both.
4. Start it with a long random token:

   ```powershell
   $env:GPU_RUNNER_TOKEN = "<token>"
   docker compose -f docker-compose.gpu-runner.yml up -d --build
   ```

5. Allow TCP `7870` from the host only (Windows firewall or LAN ACL). The token travels in a header; for TLS set `GPU_RUNNER_SSL_CERTFILE` / `GPU_RUNNER_SSL_KEYFILE` in the container and use `https://` on the host.

Runner environment: `GPU_RUNNER_TOKEN` (required unless bound to loopback), `GPU_RUNNER_HOST`, `GPU_RUNNER_PORT`, `GPU_RUNNER_MAX_BODY_MB` (default 256), `GPU_RUNNER_MAX_CONCURRENCY` (default 4 admitted requests; beyond it the runner answers 503 and the host backs off), `GPU_RUNNER_UPLOAD_TIMEOUT_SECONDS` (default 60 seconds to receive the whole upload), `GPU_RUNNER_IDLE_EXIT_SECONDS` (default 0 = off; see [Idle recycle](#idle-recycle)), and `GPU_RUNNER_TF_DEVICE` (unset = TensorFlow uses the GPU; `cpu` hides the GPU from TensorFlow, see below). Inference itself runs one request at a time. Authentication, declared size, config fingerprint, and admission are checked before parsing an upload; streamed bytes are also capped. `/healthz` remains available without an inference admission slot.

The image uses TensorFlow 2.21, which JIT-compiles its elementwise kernels for an RTX 50-series card (compute capability 12.0) on first use, so TensorFlow models run on that GPU too (#890). The compiled kernels persist in the runner's `nv_cache` volume. An image built with TF 2.20 has no working kernels for that card: MUSIQ `spaq`/`ava` return `failed` and culling returns HTTP 500, while the torch models work (#887). On such a runner, until it is rebuilt, set `GPU_RUNNER_TF_DEVICE=cpu` in its `.env`. MUSIQ (and the culling MobileNetV2, if `processing.mobilenet_engine` is `"tensorflow"`) then runs on CPU (slower) and the torch models keep the GPU. The culling MobileNetV2 runs on torch by default. Other machines are unaffected.

To change these limits in Docker Compose, export the corresponding variable before starting the container. The concurrency limit includes requests waiting for inference and uploads still being received; choose it with the maximum body size and available RAM in mind.

## Update a runner

The host and runner must share `API_VERSION` (`modules/remote_gpu/contract.py`). When it differs, every remote phase fails and fallback does not apply, so update the runner together with the host.

1. Confirm the runner is idle: `docker logs -t image-scoring-gpu-runner` shows no recent `POST /v1/` lines.
2. Run `git pull --ff-only origin master` on the GPU PC. Git refuses to overwrite local edits or untracked files, so stash the edits, move colliding untracked files out of the repo, pull, then restore the stash.
3. Build and recreate only the runner:

   ```powershell
   docker compose -f docker-compose.gpu-runner.yml build gpu-runner
   docker compose -f docker-compose.gpu-runner.yml up -d --no-deps --no-build gpu-runner
   ```

   Every compose command that reads this file needs `GPU_RUNNER_TOKEN`, including `build`. Keep it in the git-ignored `.env` on the GPU PC, or set it in the shell as in setup step 4.
4. From the host, call `GpuRunnerClient.check_phase(phase)` for each remote phase. Use `GpuRunnerClient` directly: `ready_client()` goes through the fallback chain, where the embedded backend passes without contacting the runner.
5. Score one small folder. `check_phase` covers the API version and phase config, not model weights, so a new model file missing from `./models` shows up only here. Check that the host log has no `(fallback)` line for the phase; see [Point the host at a runner](#point-the-host-at-a-runner).

After a restart, the first `/v1/health` call can exceed `timeouts.health_seconds` (30 seconds was not enough in one update), and later calls answer normally. Repeat step 4 before starting a batch, so a cold runner does not send the first images to a fallback backend.

### Building over SSH on Windows

With Docker Desktop and key-based SSH, a build can stop at `error getting credentials ... A specified logon session does not exist`, because that logon cannot reach Windows Credential Manager. Build from an interactive session on the GPU PC when you can.

The base image is public, so an SSH build can pull it anonymously. For that one process:

- Point `DOCKER_CONFIG` at a temporary folder whose `config.json` sets `cliPluginsExtraDirs` to the user's `.docker\cli-plugins` folder. Without it, `docker compose` is not found.
- Remove the folder holding `docker-credential-wincred.exe` from `PATH`, and call `docker.exe` by its full path. An empty config is not enough, because the CLI selects wincred on its own when it finds the helper.

Start long builds as a detached process so they do not depend on the SSH session. If `pip` fails partway through a download with an SSL error, run the build again.

## Configure the host

`secrets.json`:

```json
{ "gpu_runner": { "token": "<same token>" } }
```

`config.json` ([key reference](../technical/CONFIG.md)):

```json
"gpu_runner": {
  "enabled": true,
  "url": "http://gpu-pc:7870",
  "phases": { "scoring": "remote", "keywords": "remote", "culling": "local", "localization": "remote", "bird_species": "remote" },
  "request_timeout_seconds": 600,
  "fallback": {
    "enabled": true,
    "local_url": "http://127.0.0.1:7870",
    "embedded": false,
    "cooldown_seconds": 30,
    "max_cooldown_seconds": 300
  }
}
```

Phases left at `local` keep using this machine's GPU.

### Point the host at a runner

Do this each time you set or change `url` or `fallback.local_url`.

1. **Before you change the URL,** call `/healthz` on the new address from the host. Change the setting only when it returns HTTP 200 with `{"ok":true}`:

   ```powershell
   curl.exe -i http://gpu-pc:7870/healthz
   ```

   `/healthz` needs no token. It shows only that the service answers, not that it can serve a phase.
2. **Then verify each remote phase** with `check_phase`, against that address. It fails on a wrong token, a different API version or a different phase config. List only the phases you route to the runner:

   ```powershell
   docker exec -w /app image-scoring-gpu-shell python -c "from modules.remote_gpu.client import GpuRunnerClient, _token; c = GpuRunnerClient('http://gpu-pc:7870', _token()); [(c.check_phase(p), print(p, 'ok')) for p in ('scoring', 'keywords', 'culling', 'localization', 'bird_species')]"
   ```

   Each phase prints `ok`; the first one that fails raises `RemoteGpuError` with the reason.

   Step 1 runs on Windows and this command runs inside the container, so the address of a runner on this PC differs: use `http://127.0.0.1:7870` in step 1 and `http://host.docker.internal:7870` here. If a runner that has just started times out, run the command again.

**A scoring job that succeeds does not show that the runner works.** With fallback on, the host moves to the next backend when the runner is down: the local runner, or the host process itself when `fallback.embedded` is `true`. In the second case it completes even when every HTTP runner is down. `check_phase` on `GpuRunnerClient` contacts only the address you give it, so it fails when that runner is down.

### Local fallback setup

1. Run the same GPU-runner Compose service on the host machine, with the same phase configuration, weights, and bearer token. `fallback.local_url` identifies this service. When the host application runs inside Docker and the fallback service publishes its port on Windows, use `http://host.docker.internal:7870` instead of the container's loopback address.
2. Optional, off by default: set `fallback.embedded` to `true` to allow embedded inference in the host process after both HTTP runners are unavailable. This loads every model the phase needs into the host (WebUI) process; prefer the local runner container. Install the normal inference dependencies and model weights in the host application's environment for embedded fallback. The existing GPU WebUI/gpu-shell image provides the inference stack. The embedded runner uses the host's normal model device selection; it requires enough RAM/VRAM to load the configured models.
3. Watch host logs for `gpu_runner: phase ... uses ... (fallback)`. An unavailable backend opens its circuit. A completed worker failure (`500` with the worker's error envelope) opens it for that phase only, so a runner that cannot serve one phase (for example culling on a GPU its TensorFlow build does not support) keeps serving the others, and that phase still tries every backend in priority order. Connection failures, busy refusals and ambiguous responses open it for every phase. Repeated failures increase the cooldown exponentially from `cooldown_seconds` to `max_cooldown_seconds`, with jitter between half and all of that interval. Only one caller probes a circuit after its cooldown; other callers keep using fallback. A successful probe restores the preferred backend and resets its failure count. No service is started automatically.

These fallback settings are the defaults even when omitted. Set `local_url` to an empty string to skip the local HTTP runner, `embedded` to `true` to allow loading models in the host, or `enabled` to `false` to restore strict remote-only behavior. The local service and embedded host must use the same detector weights for a localization context to remain valid during failover.

### Decoupled host

To keep all inference out of the WebUI process, run the gpu-runner service next to the WebUI and take the GPU away from the WebUI. `docker-compose.decoupled.yml` does both: it includes `docker-compose.gpu-runner.yml` and resets the WebUI's `gpus`/`deploy` GPU reservation. Enable it per machine in the git-ignored `.env`, together with the runner token (the same value as `gpu_runner.token` in the host secrets file):

```dotenv
COMPOSE_FILE=docker-compose.yml;docker-compose.decoupled.yml
GPU_RUNNER_TOKEN=<runner token>
GPU_RUNNER_IDLE_EXIT_SECONDS=600
```

Use `:` instead of `;` as the separator on Linux/WSL. Then point the fallback at the service on the Compose network and route every phase to the pool:

```json
"gpu_runner": {
  "enabled": true,
  "url": "http://gpu-pc:7870",
  "phases": { "scoring": "remote", "keywords": "remote", "culling": "remote", "localization": "remote", "bird_species": "remote" },
  "fallback": { "enabled": true, "local_url": "http://gpu-runner:7870", "embedded": false }
}
```

Without a second GPU PC, set `url` to `http://gpu-runner:7870` and leave `local_url` empty. Phases left at `local` still run in the WebUI process, now on CPU. With every phase remote the WebUI does not import TensorFlow or PyTorch for inference.

### Idle recycle

A runner keeps every model it has loaded, and TensorFlow and CUDA return memory only when the process exits. With `GPU_RUNNER_IDLE_EXIT_SECONDS` set, the runner exits cleanly once that many seconds pass without inference after it has run a model; `restart: unless-stopped` brings it back empty, and models load again on the next request. Health and other non-inference requests do not count as activity. While it restarts, hosts see the runner as unavailable and use the next backend.

### Retry and timeout policy

Safe retries use exponential delays with full jitter: up to 1, 2, and 4 seconds by default, capped by `retry.max_delay_seconds` (8 seconds). There are at most `retry.max_retries` (3) retries per HTTP operation. A 30-second `retry.budget_seconds` limits scheduling retries; connection/pool waits on retries are clipped to the remaining budget. The budget does not cancel an admitted inference. `429`/`503` admission refusals honor `Retry-After` (seconds or HTTP date). If the requested wait exceeds the remaining budget, the host falls back and does not probe that backend before the server's requested time.

HTTP I/O timeouts are configured under `gpu_runner.timeouts`: `connect_seconds` (5), `health_seconds` (5), `write_seconds` (60), and `pool_seconds` (5). Inference reads use `request_timeout_seconds` (600). `max_connections` (4) bounds each HTTP connection pool. Embedded callers also have a bounded admission wait using `pool_seconds`; once embedded inference starts, it is synchronous and cannot be forcibly interrupted. Use the local HTTP service when process isolation and client timeouts are required.

Model configuration changes after embedded loading require a host restart. Restart the host after changing transport/fallback settings if phase proxies are already cached; newly constructed clients use the updated settings immediately.

## Failure behaviour

- **Runner down at batch start or mid-batch:** connection failures advance through the fallback chain. If every permitted backend is unavailable, the phase fails. Embedded model failures surface with the embedded endpoint and failure detail.
- **Config drift, authentication failure, incompatible API, or invalid output:** the phase fails instead of changing backends. These errors need correction; fallback does not bypass them.
- **Worker model config edited after startup:** health reports the affected phases under `restart_required`; requests for those phases return HTTP 409 until the worker restarts. This prevents cached models from being advertised with newer settings. The host also rejects incompatible API versions before starting a phase.
- **Connect or connection-pool failure:** bounded exponential retries, then fallback, since nothing reached the runner. **Inference read/write timeout or broken connection after submission:** no retry or fallback for that image, because inference may still be running. The backend enters cooldown so subsequent images can use fallback. A failed health probe can fall back before submitting inference.
- **429 rate limit / 503 busy:** bounded exponential retries with jitter and `Retry-After`, then fallback. A completed worker error (`500` with the worker's error envelope) can also fall back; gateway `502`/`504` responses remain ambiguous and fail the submitted image.
- **Invalid upload:** malformed lengths return 400, missing lengths 411, excessive bodies 413, and upload deadlines 408. Malformed metadata returns 422. Invalid, empty, or nonfinite scoring results fail before host persistence.
- **Localization identity:** before a fallback detector runs, its weights digest and version must match the active context. Different weights fail the image rather than persisting boxes under the original detector identity.
- **Embedded config edited after models load:** restart the host to apply it; embedded execution rejects stale model settings as the HTTP worker does.

## Limits

- API-backed registry scoring models (`cursor`, `claude`) would run on the runner, which has no `secrets.json`. Keep them inactive when scoring is remote.
- Large RAW previews travel as PNG (often 10–40 MB per image for localization and bird species). Use a wired LAN.

## Verify

```powershell
docker exec image-scoring-gpu-shell python -m pytest tests/test_remote_gpu_runner.py tests/test_remote_gpu_hardening.py tests/test_remote_gpu_fallback.py tests/test_remote_gpu_resilience.py tests/test_clip_accessibility.py -q
```

Live check: route one folder's `scoring` to the runner and compare `image_model_scores` against a local run of the same images (they should match within float tolerance). Then run localization twice; the second run should report every image unchanged and write no new `is_current` rows.

For failover, stop the remote service and verify that the host logs selection of the local HTTP runner. If `fallback.embedded` is enabled, stop the local runner and verify embedded inference with the same inputs. Restart the remote service, wait for the cooldown, and verify that the next inference returns to it. Compare output and host persistence across all three modes. Use a small folder and identical detector weights for this live check.
