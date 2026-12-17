# Python & Dependency Version Caveats

This project supports multiple runtime targets (Docker/WSL2 GPU, WSL research, and Windows-native CPU workflows).

To avoid stale docs and broken installs, treat requirement files as the canonical source of truth for package versions.

## Canonical requirements files by platform

- **WSL2 / Linux GPU (recommended for WebUI/dev):** `requirements/requirements_wsl_gpu.txt`
- **Windows-native CPU workflow (limited support):** `requirements.txt`
- **Minimal CPU-only experiments:** `requirements/requirements_simple.txt`

## Python compatibility caveat

The Docker image uses Python 3.11. `requirements.txt` no longer installs TensorFlow, whose CPU build ruled out Python 3.12, but it has not been tested on 3.12.

TensorFlow is not part of the app requirements. Research scripts and tests that compare against it use `requirements/requirements_research.txt` or the `requirements/requirements_wsl_gpu_organized.txt` test environment.

## Documentation policy

- Do **not** hardcode package versions in setup docs unless absolutely necessary.
- Prefer referencing the platform's canonical requirements file.
- If a one-off pinned version must be documented, keep it synchronized with the relevant requirements file.
