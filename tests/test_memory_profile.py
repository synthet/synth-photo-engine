"""Unit tests for the memory profile harness helpers (af-7qnf6). Stdlib only, no GPU."""

import datetime as dt
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "scripts" / "research" / "memory_profile"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    return mod


memlib = _load("memlib")


def test_parse_status_reads_the_rss_breakdown():
    text = "Name:\tpython\nVmHWM:\t 9800000 kB\nVmRSS:\t 9548000 kB\nRssAnon:\t 9029000 kB\nRssFile:\t 377000 kB\nRssShmem:\t 12 kB\n"
    assert memlib.parse_status(text) == {
        "VmHWM": 9800000, "VmRSS": 9548000, "RssAnon": 9029000, "RssFile": 377000, "RssShmem": 12,
    }


def test_parse_meminfo_available():
    assert memlib.parse_meminfo_available("MemTotal: 12247228 kB\nMemAvailable: 1733000 kB\n") == 1733000
    assert memlib.parse_meminfo_available("MemTotal: 1 kB\n") is None


def test_count_mapped_libs_counts_distinct_files():
    maps = "\n".join([
        "7f00-7f01 r-xp 0 08:01 1 /usr/lib/libtensorflow_framework.so.2",
        "7f01-7f02 r--p 0 08:01 1 /usr/lib/libtensorflow_framework.so.2",
        "7f02-7f03 r-xp 0 08:01 2 /usr/lib/libtensorflow_cc.so.2",
        "7f03-7f04 r-xp 0 08:01 3 /venv/torch/lib/libtorch_cuda.so",
        "7f04-7f05 rw-p 0 00:00 0 ",
    ])
    counts = memlib.count_mapped_libs(maps)
    assert counts["libtensorflow"] == 2
    assert counts["libtorch_cuda"] == 1
    assert counts["libcudnn"] == 0


def test_parse_smaps_rollup_and_lib_paths():
    rollup = "55d0-7ff [rollup]\nRss: 9548000 kB\nPss: 9400000 kB\nPss_Anon: 9029000 kB\nPss_File: 371000 kB\nPss_Shmem: 0 kB\n"
    assert memlib.parse_smaps_rollup(rollup)["Pss_File"] == 371000
    maps = "\n".join([
        "7f00-7f01 r-xp 0 08:01 1 /venv/nvidia/cudnn/lib/libcudnn.so.9",
        "7f01-7f02 r-xp 0 08:01 2 /venv/tensorflow/libcudnn.so.9",
        "7f02-7f03 r-xp 0 08:01 1 /venv/nvidia/cudnn/lib/libcudnn.so.9",
    ])
    assert memlib.mapped_lib_paths(maps) == {
        "libcudnn": ["/venv/nvidia/cudnn/lib/libcudnn.so.9", "/venv/tensorflow/libcudnn.so.9"],
    }


def test_read_samples_v1_rolls_the_day_and_keeps_the_biggest_process(tmp_path):
    tsv = tmp_path / "v1.tsv"
    tsv.write_text(
        "ts\tpid\trss_kb\tanon_kb\tfile_kb\tvm_avail_kb\ttf_libs\tgpu_mb\n"
        "23:59:59\t1\t4000\t164\t3840\t3000000\t0\t1489\n"
        "23:59:59\t39\t9000000\t8500000\t370000\t3000000\t8\t1489\n"
        "00:00:00\t39\t9100000\t8600000\t370000\t2900000\t8\t1500\n",
        encoding="utf-8")
    samples = memlib.read_samples(str(tsv), date=dt.date(2026, 11, 29))
    assert [s.pid for s in samples] == ["39", "39"]
    assert samples[1].ts == dt.datetime(2026, 11, 30, 0, 0, 0)


def test_read_samples_v2_iso_and_summary_window(tmp_path):
    tsv = tmp_path / "v2.tsv"
    tsv.write_text(
        "ts\tpid\trss_kb\thwm_kb\tanon_kb\tfile_kb\tshmem_kb\tvm_avail_kb\ttf_libs\tgpu_mb\n"
        "2026-11-29T19:00:00\t39\t1048576\t1048576\t524288\t524288\t0\t4194304\t0\t100\n"
        "2026-11-29T19:00:01\t39\t2097152\t2097152\t1572864\t524288\t0\t2097152\t8\t300\n"
        "2026-11-29T19:00:02\t41\t512000\t512000\t256000\t256000\t0\t6000000\t0\t50\n",
        encoding="utf-8")
    samples = memlib.read_samples(str(tsv))
    whole = memlib.summarize(samples)
    assert whole["rss_max_mb"] == 2048 and whole["vm_avail_min_mb"] == 2048 and whole["gpu_max_mb"] == 300
    first_two = memlib.summarize(samples, dt.datetime(2026, 11, 29, 19, 0, 0), dt.datetime(2026, 11, 29, 19, 0, 2))
    assert first_two["n"] == 2
    assert memlib.restarts(samples) == [("2026-11-29T19:00:02", "39", "41")]


def test_restarts_ignores_flapping_between_live_pids(tmp_path):
    tsv = tmp_path / "flap.tsv"
    rows = [("19:00:00", "39"), ("19:00:01", "1"), ("19:00:02", "39"), ("19:00:03", "52"), ("19:00:04", "52")]
    tsv.write_text("ts\tpid\trss_kb\n" + "".join(f"{t}\t{p}\t1000\n" for t, p in rows), encoding="utf-8")
    samples = memlib.read_samples(str(tsv), date=dt.date(2026, 11, 29))
    assert memlib.restarts(samples) == [("2026-11-29T19:00:03", "39", "52")]


def test_parse_jobs_ranges():
    summarize_trace = _load("summarize_trace")
    assert summarize_trace.parse_jobs("7109-7111,7115") == [7109, 7110, 7111, 7115]


def test_ts_converts_offsets_to_naive_utc():
    summarize_trace = _load("summarize_trace")
    expected = dt.datetime(2026, 11, 29, 10, 0, 0)
    assert summarize_trace._ts("2026-11-29T10:00:00") == expected
    assert summarize_trace._ts("2026-11-29T10:00:00Z") == expected
    assert summarize_trace._ts("2026-11-29T10:00:00+00:00") == expected
    assert summarize_trace._ts("2026-11-29T12:00:00+02:00") == expected
    assert summarize_trace._ts(None) is None


def _fake_profile(step_profile, monkeypatch, tmp_path):
    monkeypatch.setitem(step_profile.PROFILES, "fake", [("noop", lambda ctx: "done")])
    monkeypatch.setattr(step_profile, "measure", lambda: {"rss_kb": 1})
    monkeypatch.setattr(step_profile, "_watchdog", lambda *a, **k: None)
    scratch = tmp_path / "memprof_scratch"
    monkeypatch.setattr(step_profile.tempfile, "mkdtemp", lambda prefix="": (scratch.mkdir(), str(scratch))[1])
    return scratch


def test_rerun_replaces_the_profile_and_removes_its_temp_dir(monkeypatch, tmp_path):
    step_profile = _load("step_profile")
    scratch = _fake_profile(step_profile, monkeypatch, tmp_path)
    out = tmp_path / "out"
    assert step_profile.run_profile("fake", out, image=None, abort_free_mb=0) == 0
    assert step_profile.run_profile("fake", out, image=None, abort_free_mb=0) == 0
    lines = (out / "fake.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and '"step": "noop"' in lines[0]
    assert not scratch.exists()
