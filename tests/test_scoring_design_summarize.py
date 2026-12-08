"""Unit tests for scripts/research/scoring_design/summarize.py (#904 T-5)."""

import importlib.util
import json
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "research" / "scoring_design" / "summarize.py"
_spec = importlib.util.spec_from_file_location("scoring_design_summarize", _PATH)
summ = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(summ)


def test_mean_sd():
    assert summ.mean_sd([1.0, 3.0]) == {"n": 2, "mean": 2.0, "sd": 1.414}
    assert summ.mean_sd([None]) == {"n": 0, "mean": None, "sd": None}


def test_ledger_state_counts_duplicates_and_cut_lines(tmp_path):
    p = tmp_path / "x.ledger.jsonl"
    rows = [{"kind": "score", "id": 1, "model": "liqe", "score": 3.0},
            {"kind": "score", "id": 1, "model": "liqe", "score": 3.0},
            {"kind": "final", "id": 1, "general": 0.5, "rating": 3, "label": ""}]
    p.write_text("\n".join(json.dumps(r) for r in rows) + '\n{"kind": "sco', encoding="utf-8")
    s = summ.ledger_state(p)
    assert s["score_rows"] == 1 and s["duplicate_rows"] == 1 and s["finalized"] == 1 and s["ratings"] == {1: 3}


def test_kill_resume_counts_redone_work():
    killed = {"finalized": 100, "score_rows": 500}
    resumed = [{"kind": "step", "step": "start", "resumed_pairs": 499},
               {"kind": "step", "step": "end", "predictions": 502, "wall_seconds": 80, "load_seconds": {"liqe": 2.0}}]
    after = {"finalized": 200, "duplicate_rows": 0, "ratings": {1: 3, 2: 4}}
    k = summ.kill_resume(killed, resumed, after, {"ratings": {1: 3, 2: 5}})
    assert k["predictions_needed"] == 501 and k["redone_predictions"] == 1
    assert k["ratings_differing_from_uninterrupted"] == 1 and k["resume_load_s"] == 2.0


def test_design_run_throughput():
    lines = [{"kind": "step", "step": "baseline", "parent": {"rss_mb": 10}, "gpu_used_mb": 228},
             {"kind": "step", "step": "end", "wall_seconds": 100.0, "inference_seconds": 60.0,
              "load_seconds": {"a": 20.0}, "unload_seconds": {}, "predictions": 1000, "finalized": 200,
              "parent": {"rss_mb": 8000}, "gpu_used_mb": 3000}]
    d = summ.design_run(lines)
    assert d["images_per_s"] == 2.0 and d["images_per_s_excl_load"] == 2.5 and d["load_s"] == 20.0


def test_peaks_flags_busy_gpu():
    base = {"kind": "step", "step": "baseline", "gpu_used_mb": 2519, "vm_avail_mb": 9000, "parent": {"swap_mb": 0}}
    assert not summ.peaks([base], [])["clean"]
    base["gpu_used_mb"] = 228
    assert summ.peaks([base], [{"parent": {"rss_mb": 9000, "swap_mb": 0}, "vm_avail_mb": 2000}])["peak_rss_mb"] == 9000
