# Gallery backup plans before and after a re-score

Tools for [the af-wipho report](../../../docs/reports/backup-plan-rescore-2026-12-16.md). They run the Gallery's own fleet planner on one frozen copy of the library and change only the scores. Nothing is written to the database, the photos or a drive.

| File | Job |
|---|---|
| `plans.ts` | `freeze` reads the library and the drives once; `plan` runs the Gallery planner for each score arm, twice |
| `arms.py` | formula control, formula-only arm, seeded sample of whole stacks |
| `estimate.py` | arms from the re-scored sample, scaled-up totals with intervals, imputed full-library arms |
| `checks.py` | control and context figures: formula control, score drift by version, sidecar ratings |
| `compare.py` | differences between two plans |
| `summarize.py` | everything in one `results.json` |

## Steps

Keep `<frozen>` in a git-ignored folder: `photos.json` and `drives.json` contain file names. Set `PGOPTIONS='-c default_transaction_read_only=on'` for every step that reads the database.

1. Bundle `plans.ts` into a git-ignored folder of the Gallery checkout, because it loads `pg` from there:
   `node_modules/.bin/esbuild <this folder>/plans.ts --bundle --platform=node --format=cjs --alias:gallery=<gallery checkout> --external:electron --outfile=.agent/scratch/af-wipho/plans.cjs`
2. `node plans.cjs freeze <frozen> <drives-spec.json>`. The spec lists `{name, live}` for a connected drive or `{name, dir, manifest}` for a saved scan.
3. Export `db.json` (per photo: `id, v, g, stack, pick, label, rating, s`, where `v` is the model version, `g` the general score and `s` the normalized model scores) and `edits.json` (audit-log rows of `db.update_image_metadata` and `db.update_image_pick_status`), and `xmpdiff.json` (`[id, sidecar rating, stored rating, model version, extracted, modified, path]` where the two ratings differ).
4. `arms.py formula`, then `arms.py sample`.
5. In gpu-shell, with nothing else on the GPU: run the stages of `../torch_engine/parity.py` with `--ids-from <frozen>/cohort.json`. 7,899 photos took about 80 minutes to decode and 60 to score.
6. `estimate.py arms --scores <parity out>`, plan the `sample-*` arms, `estimate.py report`, `checks.py`. Keep the parity output in `<frozen>/scores`.
7. `estimate.py impute`, plan the `imputed-*` and `check-*` arms, `summarize.py`.

Plan arms with `node --max-old-space-size=8000 plans.cjs plan <frozen> <arm.json>...`.
