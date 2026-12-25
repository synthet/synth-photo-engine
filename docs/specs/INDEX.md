---
type: Documentation Index
title: Specifications
description: Implemented behavior and proposal navigation.
resource: specs/INDEX.md
tags: [docs, specification]
timestamp: 2026-10-23T00:00:00Z
okf_version: 0.1
---

# Specifications

- [As-built specifications](as-built/INDEX.md) — source-derived behavior, independent of proposed redesigns.
- [One CUDA stack per process](single-cuda-stack/spec.md) — research epic (#904) on the scoring OOMs: memory profile, torch-only engine, subprocess split, ONNX/OpenVINO, and the scoring loop design.
- [One CUDA stack per process: implementation](single-cuda-stack-impl/spec.md) — follow-up epic (af-gtiww) from the #904 decision record: MobileNetV2 torch port, pyiqa MUSIQ, dry-run rating count, TensorFlow removal, re-measure, all-models scoring completeness.
- [Standalone vexlum](vexlum-standalone/spec.md) — the vexlum MCP server and CLI as an installable program: its own read-only database path, packaged catalog, detection of the app and PostgreSQL, and local read-only features.
