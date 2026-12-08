"""Unit tests for scripts/research/tf_subprocess/summarize.py (#904 T-3)."""

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "research" / "tf_subprocess" / "summarize.py"
_spec = importlib.util.spec_from_file_location("tf_subprocess_summarize", _PATH)
summ = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(summ)


def _row(i, idx, rtt=0.2, inf=0.15):
    return {"kind": "image", "id": i, "image_index": idx, "rtt_seconds": rtt, "child_inference_seconds": inf,
            "torch_seconds": 0.05, "tf": {"spaq": 50.0 + i, "ava": 5.0}, "torch": {"liqe": 3.0, "topiq": 0.5,
                                                                                   "arniqa": 0.6}}


def test_pct_interpolates_and_skips_none():
    assert summ.pct([1, None, 3], 0.5) == 2
    assert summ.pct([], 0.5) is None


def test_exit_codes_reads_run_log():
    log = "t start --arm spawn --kill\nt end --arm spawn --kill rc=0\nt end --arm http rc=137\n"
    assert summ.exit_codes(log) == {"--arm spawn --kill": 0, "--arm http": 137}


def test_kill_check_pass_and_fail():
    ids = list(range(50))
    lines = [{"kind": "step", "step": "child_ready", "startup_seconds": 1, "first_request_seconds": 2}]
    for k, i in enumerate(ids):
        if k in (20, 40):
            lines.append({"kind": "step", "step": "child_failure", "image_index": k, "error": "EOFError"})
            lines.append({"kind": "step", "step": "child_ready", "startup_seconds": 3, "first_request_seconds": 4})
        lines.append(_row(i, k))
    ok = summ.kill_check(lines, ids, 0)
    assert ok["pass"] and ok["respawn_seconds"] == [7, 7]
    assert not summ.kill_check(lines, ids, 1)["pass"]  # parent died
    assert not summ.kill_check(lines + [_row(3, 50)], ids, 0)["pass"]  # an image scored twice


def test_max_abs_diff_rounds_first_arm():
    a = {1: {"spaq": 50.004}}
    b = {1: {"spaq": 50.0}}
    assert summ.max_abs_diff(a, b, ["spaq"], round_a=2)["spaq"]["max"] == 0
    assert summ.max_abs_diff(a, b, ["spaq"])["spaq"]["max"] == pytest.approx(0.004)
    # torch scores come back unrounded in every arm, so they are never rounded
    t = summ.max_abs_diff({1: {"liqe": 3.004}}, {1: {"liqe": 3.004}}, ["liqe"], round_a=2)
    assert t["liqe"]["max"] == 0


def test_contention_flags_busy_gpu_and_swap():
    base = [{"kind": "step", "step": "baseline", "gpu_used_mb": 228, "vm_avail_mb": 11000, "parent": {}}]
    assert summ.contention(base, [{"vm_avail_mb": 9000, "parent": {"swap_mb": 0}}])["clean"]
    busy = [{**base[0], "gpu_used_mb": 2519}]
    assert not summ.contention(busy, [])["clean"]
    assert not summ.contention(base, [{"vm_avail_mb": 300, "parent": {"swap_mb": 12}}])["clean"]


def test_timing_skips_warmup_and_splits_ipc():
    lines = [_row(i, i, rtt=5 if i < 3 else 0.2) for i in range(10)]
    t = summ.timing(lines)
    assert t["n"] == 7 and t["tf_rtt_p50_ms"] == 200.0 and t["ipc_p50_ms"] == 50.0


def test_amortized():
    assert summ.amortized(40.0, 0.01, sizes=(1, 200)) == {"1": 40.01, "200": 0.21}
