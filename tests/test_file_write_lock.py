"""Writes to one photo run one after another, and a photo that is gone afterwards fails (af-6yjaz)."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from modules import exif_extractor, file_write_lock, metadata_runner, pipeline, tagging, tagging_image_processor, xmp
from modules.file_write_lock import WriteTargetMissingError

ROOT = Path(__file__).resolve().parents[1]

# Stands in for exiftool. "solo" reports a second writer on the same file; "meet" waits for one on another file.
FAKE_EXIFTOOL = """
import os, sys, time
mode, folder, target = sys.argv[1:]
mine = target + ".running"
try:
    os.close(os.open(mine, os.O_CREAT | os.O_EXCL))
except FileExistsError:
    sys.exit("overlap")
deadline = time.monotonic() + (1 if mode == "solo" else 20)
met = mode == "solo"
while time.monotonic() < deadline and not (met and mode == "meet"):
    met = met or sum(name.endswith(".running") for name in os.listdir(folder)) == 2
    time.sleep(0.02)
if mode == "meet":
    time.sleep(0.5)
os.unlink(mine)
sys.exit(0 if met else "alone")
"""

# One app process: says that it is ready, waits for the start signal, then writes.
WRITER = """
import os, sys, time
from pathlib import Path
from modules import exif_extractor, file_write_lock
file_write_lock.LOCK_DIR = Path(sys.argv[1])
folder, target, command = sys.argv[2], sys.argv[3], sys.argv[4:]
open(os.path.join(folder, f"ready-{os.getpid()}"), "w").close()
while not os.path.exists(os.path.join(folder, "go")):
    time.sleep(0.01)
result = exif_extractor.run_exiftool_write([sys.executable, *command, folder, target], target)
sys.exit(result.stderr if result.returncode else 0)
"""


@pytest.fixture(autouse=True)
def lock_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(file_write_lock, "LOCK_DIR", tmp_path / "locks")
    return tmp_path / "locks"


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "photo.nef"
    path.write_bytes(b"original bytes")
    return path


@pytest.fixture
def two_writers(tmp_path, lock_dir):
    """Returns a function that writes to two files from two processes at once and returns how each one ended."""
    folder = tmp_path / "run"
    folder.mkdir()
    script = folder / "fake.py"
    script.write_text(FAKE_EXIFTOOL)
    writers = []

    def run(mode, *names):
        for name in names:
            (folder / name).touch()
            writers.append(subprocess.Popen(
                [sys.executable, "-c", WRITER, str(lock_dir), str(folder), str(folder / name), str(script), mode],
                cwd=ROOT, stderr=subprocess.PIPE, text=True,
            ))
        deadline = time.monotonic() + 60
        while len(list(folder.glob("ready-*"))) < 2:
            assert time.monotonic() < deadline, "a writer did not start"
            time.sleep(0.02)
        (folder / "go").touch()
        return [(w.communicate(timeout=60)[1].strip(), w.returncode) for w in writers]

    yield run
    for writer in writers:
        writer.kill()


def test_two_processes_write_to_one_file_in_turn(two_writers):
    assert two_writers("solo", "photo.nef", "photo.nef") == [("", 0), ("", 0)]


def test_two_processes_can_write_to_different_files_at_once(tmp_path, two_writers):
    def lock_of(name):
        return file_write_lock._lock_path(str(tmp_path / "run" / name))

    other = next(name for name in map("other{}.nef".format, range(9)) if lock_of(name) != lock_of("photo.nef"))
    assert two_writers("meet", "photo.nef", other) == [("", 0), ("", 0)]


def test_spellings_of_one_path_share_a_lock(tmp_path):
    (tmp_path / "sub").mkdir()
    plain = file_write_lock._lock_path(str(tmp_path / "photo.nef"))
    assert file_write_lock._lock_path(str(tmp_path / "sub" / ".." / "photo.nef")) == plain
    assert file_write_lock._lock_path(str(tmp_path / "PHOTO.NEF")) == plain


def test_a_busy_file_is_not_written(photo, monkeypatch):
    monkeypatch.setattr(exif_extractor, "_run_exiftool", lambda *a: pytest.fail("wrote without the lock"))
    monkeypatch.setattr(exif_extractor, "get_exiftool_timeout_seconds", lambda **kw: 0)
    monkeypatch.setattr(exif_extractor, "EXIFTOOL_INTERRUPT_GRACE_SECONDS", 0.1)
    monkeypatch.setattr(exif_extractor, "EXIFTOOL_KILL_WAIT_SECONDS", 0.1)
    entered, leave = threading.Event(), threading.Event()

    def hold():
        with file_write_lock.file_write_lock(str(photo), 1):
            entered.set()
            leave.wait(30)

    other = threading.Thread(target=hold)
    other.start()
    try:
        assert entered.wait(10)
        with pytest.raises(TimeoutError):
            exif_extractor.run_exiftool_write(["exiftool", str(photo)], str(photo))
        assert xmp._write_metadata_embedded(str(photo), rating=4) is False
    finally:
        leave.set()
        other.join()
    with file_write_lock.file_write_lock(str(photo), 0):
        pass  # free again


@pytest.mark.skipif(os.name == "nt", reason="only POSIX passes the lock on")
def test_exiftool_keeps_the_lock_when_the_app_dies(photo, lock_dir, tmp_path):
    started = tmp_path / "started"
    fake = f"import time; open({str(started)!r}, 'w').close(); time.sleep(3)"
    app = subprocess.Popen(
        [sys.executable, "-c", "import sys; from pathlib import Path; from modules import exif_extractor, file_write_lock;"
         "file_write_lock.LOCK_DIR = Path(sys.argv[1]);"
         "exif_extractor.run_exiftool_write([sys.executable, '-c', sys.argv[3]], sys.argv[2])",
         str(lock_dir), str(photo), fake], cwd=ROOT,
    )
    deadline = time.monotonic() + 60
    while not started.exists():
        assert time.monotonic() < deadline and app.poll() is None
        time.sleep(0.02)
    app.kill()
    app.wait()
    with pytest.raises(TimeoutError), file_write_lock.file_write_lock(str(photo), 0.2):
        pass
    with file_write_lock.file_write_lock(str(photo), 20):
        pass


def test_waiting_for_a_killed_exiftool_has_a_limit(photo, monkeypatch):
    waits = []

    class Stuck:
        returncode = None

        def __init__(self, *args, **kwargs):
            pass

        def communicate(self, timeout=None):
            waits.append(timeout)
            raise subprocess.TimeoutExpired("exiftool", timeout)

        def send_signal(self, number):
            pass

        def kill(self):
            pass

        def wait(self, timeout=None):
            pytest.fail("waited outside communicate")

    monkeypatch.setattr(exif_extractor.subprocess, "Popen", Stuck)
    with pytest.raises(subprocess.TimeoutExpired):
        exif_extractor.run_exiftool_write(["exiftool", str(photo)], str(photo))
    assert waits[-1] == exif_extractor.EXIFTOOL_KILL_WAIT_SECONDS
    assert None not in waits


@pytest.fixture
def losing_exiftool(monkeypatch):
    """exiftool that loses the photo and still reports success."""
    def lose(cmd, target, timeout, lock_fd):
        os.unlink(target)
        return subprocess.CompletedProcess(cmd, 0, "1 image files updated", "")

    monkeypatch.setattr(exif_extractor, "_run_exiftool", lose)
    monkeypatch.setattr(exif_extractor, "_get_exiftool_path", lambda: "exiftool")


@pytest.mark.parametrize("write", [
    lambda path: exif_extractor.write_image_unique_id(path, "abc"),
    lambda path: xmp.write_metadata_unified(path, rating=4, use_embedded=True),
    lambda path: xmp.write_gps_and_location_to_files(path, 1.0, 2.0),
    lambda path: tagging.TaggingRunner().write_metadata(path, [], title="A title"),
])
def test_a_missing_photo_is_an_error_for_every_writer(photo, losing_exiftool, monkeypatch, write):
    monkeypatch.setattr(xmp, "_read_in_file_keywords", lambda path: xmp._InFile([], []))
    with pytest.raises(WriteTargetMissingError, match="photo.nef is missing"):
        write(str(photo))


class Report:
    def __init__(self):
        self.failures, self.other = [], []

    def record_failure(self, image_id, error, **kwargs):
        self.failures.append((image_id, error))

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.other.append(name)


@pytest.fixture
def statuses(monkeypatch):
    """The phase status of every image, as the runners write it."""
    seen = []

    class Db:
        def set_image_phase_status(self, image_id, phase, status, **kwargs):
            seen.append((status.value, kwargs.get("error")))

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    for module in (metadata_runner, pipeline, tagging_image_processor):
        monkeypatch.setattr(module, "db", Db())
    return seen


def _assert_failed(statuses, report):
    status, error = statuses[-1]
    assert status == "failed" and "photo.nef is missing" in error
    assert [image_id for image_id, _ in report.failures] == [1]
    assert not report.other


def test_metadata_run_fails_a_missing_photo(photo, losing_exiftool, statuses, monkeypatch):
    monkeypatch.setattr(exif_extractor, "extract_exif", lambda path: {})
    report = Report()
    result = metadata_runner.MetadataRunner()._process_metadata_image_row(
        {"id": 1, "file_path": str(photo), "uuid": "abc"},
        skip_existing=False, job_id=7, report_collector=report, log=lambda *a, **kw: None,
        processed_count=0, skipped_count=0,
    )
    assert result == (0, 1)
    _assert_failed(statuses, report)


def test_scoring_run_fails_a_missing_photo(photo, losing_exiftool, statuses, monkeypatch):
    monkeypatch.setattr(pipeline.snorm, "compute_all", lambda scores: {
        "rating": 4, "label": "Blue", "technical": 0.8, "aesthetic": 0.8, "general": 0.8,
    })
    monkeypatch.setattr(pipeline.snorm, "get_required_scoring_models", lambda: [])
    worker = pipeline.ResultWorker(None, None, threading.Event(), scorer_instance=object())
    worker.report_collector = report = Report()
    worker.process(pipeline.ImageJob(
        str(photo), job_id=7, status="success", is_raw=True, image_id=1,
        result={"models": {}, "summary": {"weighted_scores": {}}},
    ))
    _assert_failed(statuses, report)


def test_keyword_run_fails_a_missing_photo(photo, losing_exiftool, statuses, monkeypatch):
    monkeypatch.setattr(xmp, "_read_in_file_keywords", lambda path: xmp._InFile([], []))
    monkeypatch.setattr(tagging_image_processor, "_run_inference", lambda *a, **kw:
                        tagging_image_processor._InferenceResult(["birds"], "", "", {}, {}))
    monkeypatch.setattr(tagging_image_processor, "_inference_path", lambda row, path: path)
    report = Report()
    result = tagging_image_processor.process_tagging_image_row(
        tagging.TaggingRunner(), {"id": 1, "file_path": str(photo)},
        app_version="1", tagger_version="1", custom_keywords=None, overwrite=True, generate_captions=False,
        generate_accessibility=False, job_id=7, report_collector=report, write_keyword_relevance=False,
        log=lambda *a, **kw: None, processed_count=0, skipped_count=0, processed_folders=set(),
    )
    assert result == (0, 1)
    _assert_failed(statuses, report)
