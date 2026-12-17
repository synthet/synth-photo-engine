---
type: Guide
title: Python & Dependency Version Caveats
description: Canonical requirements files by platform and the Python versions they support.
resource: guides/setup/PYTHON_VERSION_CAVEATS.md
tags: [setup, python, dependencies]
timestamp: 2026-12-17T00:00:00Z
okf_version: 0.2
---

# Python & Dependency Version Caveats

This project supports multiple runtime targets (Docker/WSL2 GPU, WSL research, and Windows-native CPU workflows).

To avoid stale docs and broken installs, treat requirement files as the canonical source of truth for package versions.

## Canonical requirements files by platform

- **WSL2 / Linux GPU (recommended for WebUI/dev):** `requirements/requirements_wsl_gpu.txt`
- **Windows-native CPU workflow (limited support):** `requirements.txt`
- **Minimal CPU-only experiments:** `requirements/requirements_simple.txt`

## Python compatibility caveat

The Docker image uses Python 3.11. `requirements.txt` no longer installs TensorFlow, whose CPU build ruled out Python 3.12, but it has not been tested on 3.12.

TensorFlow is not part of the app requirements. Research scripts that compare against it use `requirements/requirements_research.txt`. The WSL test environment (`scripts/wsl/setup_wsl_test_env.sh`) installs `requirements/requirements_wsl_gpu_organized.txt` and adds TensorFlow Hub and Kaggle Hub, which MUSIQ also needs.

## Documentation policy

- Do **not** hardcode package versions in setup docs unless absolutely necessary.
- Prefer referencing the platform's canonical requirements file.
- If a one-off pinned version must be documented, keep it synchronized with the relevant requirements file.
