"""The ``local`` actions: read-only, only in allowed folders, secrets masked, no app and no database.

They run on files made here, never on real photos.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from modules.redact_sensitive import redact_text
from modules.vexlum import service
from modules.vexlum.executors import local

XMP = """<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
 <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"
   xmlns:own="http://example.test/own/" xmp:Rating="4" own:apiToken="t0ken-value">
  <dc:subject><rdf:Bag><rdf:li>bird</rdf:li><rdf:li>caf\u00e9</rdf:li></rdf:Bag></dc:subject>
  <dc:title><rdf:Alt><rdf:li xml:lang="x-default">Heron</rdf:li></rdf:Alt></dc:title>
  <own:place rdf:parseType="Resource"><own:name>pond</own:name></own:place>
 </rdf:Description></rdf:RDF></x:xmpmeta>
"""
FAKE_EXIFTOOL = """
import json, os, sys, time
sent = sys.stdin.buffer.read().decode("utf-8")
with open(os.environ["FAKE_RECORD"], "w", encoding="utf-8") as f:
    json.dump([sys.argv[1:], sent], f)
answer = json.loads(os.environ["FAKE_ANSWER"])
if answer == "hang":
    time.sleep(20)
sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode("utf-8"))
"""


@pytest.fixture(autouse=True)
def _nothing_reachable(monkeypatch):
    monkeypatch.setenv("VEXLUM_STANDALONE", "1")
    monkeypatch.setenv("VEXLUM_API_URL", "not an address")
    for name in ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def folder(tmp_path, monkeypatch) -> Path:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setenv(local.SETTING, str(allowed))
    return allowed


@pytest.fixture
def exiftool(tmp_path, monkeypatch):
    """A program that answers like exiftool. ``exiftool()`` gives the arguments and the input it got."""
    script, record = tmp_path / "fake.py", tmp_path / "record.json"
    script.write_text(FAKE_EXIFTOOL, encoding="utf-8")
    if os.name == "nt":
        program = tmp_path / "exiftool.bat"
        program.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="mbcs")
    else:
        program = tmp_path / "exiftool"
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        program.chmod(0o755)
    monkeypatch.setattr(local.shutil, "which", lambda _name: str(program))
    monkeypatch.setenv("FAKE_RECORD", str(record))
    answer = {
        "SourceFile": "x",
        "EXIF:Model": "Z8",
        "EXIF:ISO": 400,
        "XMP:ApiToken": "t0ken-value",
        "EXIF:UserComment": "see http://me:s3cret@host/x",
    }
    monkeypatch.setenv("FAKE_ANSWER", json.dumps([answer]))
    return lambda: json.loads(record.read_text(encoding="utf-8"))


def _run(op: str, **arguments):
    return service.execute(f"local.{op}", arguments)


def _data(op: str, **arguments):
    out = _run(op, **arguments)
    assert out["status"] == "success", out
    assert (out["source"], out["tier"]) == ("local", "read")
    return out["data"]


def _error(op: str, **arguments) -> tuple[str, str]:
    out = _run(op, **arguments)
    assert out["status"] == "error", out
    return out["code"], out["message"]


def _write(path: Path, content: str | bytes = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        if os.name != "nt":  # elsewhere everybody may make links
            raise
        if not target.is_dir():
            pytest.skip("this Windows account may not make links to files")
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def _state(folder: Path) -> dict[str, tuple[int, str]]:
    return {
        str(p.relative_to(folder)): (
            p.stat().st_mtime_ns,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "",
        )
        for p in sorted(folder.rglob("*"))
    }


# --------------------------------------------------------------------------- what the actions read


def test_photo_metadata(folder, exiftool):
    photo = _write(folder / "fjord \u0444\u043e\u0442\u043e.NEF")
    out = _data("photo_metadata", path=str(photo))
    assert Path(out["path"]) == photo.resolve()
    assert out["metadata"] == {
        "EXIF:Model": "Z8",
        "EXIF:ISO": 400,
        "XMP:ApiToken": "<redacted>",
        "EXIF:UserComment": "see http://<redacted>@host/x",
    }
    arguments, sent = exiftool()
    assert arguments == ["-config", "", "-json", "-G", "-charset", "filename=utf8", "-@", "-"]  # none of them writes
    assert sent.splitlines() == [str(photo.resolve())]
    some = _data("photo_metadata", path=str(photo), tags=["model", "EXIF:ISO"])["metadata"]
    assert some == {"EXIF:Model": "Z8", "EXIF:ISO": 400}


def test_photo_metadata_without_exiftool(folder, monkeypatch):
    photo = _write(folder / "a.jpg")
    for found in (None, os.path.join(".", "exiftool.EXE")):  # Windows also finds a program in the current folder
        monkeypatch.setattr(local.shutil, "which", lambda _name, found=found: found)
        code, message = _error("photo_metadata", path=str(photo))
        assert code == "local_file_error"
        assert "exiftool is not installed" in message


def test_photo_metadata_failures(folder, exiftool, monkeypatch):
    photo = _write(folder / "a.jpg")
    monkeypatch.setenv("FAKE_ANSWER", json.dumps([{"ExifTool:Error": "File format error"}]))
    assert "can't read a.jpg: File format error" in _error("photo_metadata", path=str(photo))[1]
    monkeypatch.setenv("FAKE_ANSWER", "[]")
    assert "found no metadata" in _error("photo_metadata", path=str(photo))[1]
    monkeypatch.setattr(local, "EXIFTOOL_TIMEOUT_SECONDS", 1)
    monkeypatch.setenv("FAKE_ANSWER", '"hang"')
    assert "took longer than 1 seconds" in _error("photo_metadata", path=str(photo))[1]


@pytest.mark.skipif(not shutil.which("exiftool"), reason="exiftool is not installed")
def test_photo_metadata_with_the_real_exiftool(folder):
    from PIL import Image

    photo = folder / "\u0444\u043e\u0442\u043e \u00e9.jpg"
    exif = Image.Exif()
    exif[0x0110] = "Z8"
    Image.new("RGB", (4, 3)).save(photo, exif=exif)
    before = _state(folder)
    out = _data("photo_metadata", path=str(photo), tags=["Model", "ImageWidth"])["metadata"]
    assert out == {"EXIF:Model": "Z8", "File:ImageWidth": 4}
    assert _state(folder) == before


@pytest.mark.parametrize("sidecar", ["a.xmp", "a.NEF.xmp"])
def test_photo_sidecar(folder, sidecar):
    photo = _write(folder / "a.NEF")
    path = _write(folder / sidecar, XMP)
    out = _data("photo_sidecar", path=str(photo))
    assert Path(out["path"]) == path.resolve()
    assert out["properties"] == {
        "xmp:Rating": "4",
        "own:apiToken": "<redacted>",
        "dc:subject": ["bird", "caf\u00e9"],
        "dc:title": "Heron",
        "own:place": {"own:name": "pond"},
    }
    assert _data("photo_sidecar", path=str(path)) == out


@pytest.mark.parametrize(
    "name", ["passphrase", "pwd", "passwd", "credential", "api-key", "private-key", "ApiKey", "apiToken", "password"]
)
def test_names_of_secrets(folder, exiftool, monkeypatch, name):
    """The same names count in a sidecar, in metadata and in a configuration."""
    sidecar = _write(folder / "a.xmp", XMP.replace("own:apiToken", f"own:{name}"))
    assert _data("photo_sidecar", path=str(sidecar))["properties"][f"own:{name}"] == "<redacted>"
    monkeypatch.setenv("FAKE_ANSWER", json.dumps([{f"PNG:{name}": "s3cret"}]))
    assert _data("photo_metadata", path=str(_write(folder / "a.png")))["metadata"] == {f"PNG:{name}": "<redacted>"}
    config = _write(folder / "a.json", json.dumps({"x": {name: "s3cret"}}))
    assert _data("check_config_file", path=str(config))["settings_with_a_secret"] == [f"x.{name}"]


def test_names_that_hold_a_secret_themselves(folder):
    content = XMP.replace("<own:name>", '<name xmlns="http://u:s3cret@h/">').replace("</own:name>", "</name>")
    assert "s3cret" not in json.dumps(_data("photo_sidecar", path=str(_write(folder / "a.xmp", content))))
    config = _write(folder / "a.json", '{"password=s3cret": 1, "password=s3cret": 2, "x://u:s3cret@h": {"token": "a"}}')
    assert "s3cret" not in json.dumps(_data("check_config_file", path=str(config)))


def test_long_and_secret_sidecar_values(folder):
    key = "-----BEGIN PRIVATE KEY-----&#10;MIIs3cret&#10;-----END PRIVATE KEY-----"
    for value, shown in ((key, "-----BEGIN PRIVATE KEY<redacted>"), ("z" * 2_000_000, "z" * local.MAX_TEXT + "...")):
        path = _write(folder / "a.xmp", XMP.replace("pond", value))
        assert _data("photo_sidecar", path=str(path))["properties"]["own:place"] == {"own:name": shown}


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, "a.NEF has no sidecar (a.xmp or a.NEF.xmp)"),
        ("<x:xmpmeta", "a.xmp is not valid XML (line 1)"),
        ("<a/>", "a.xmp holds no XMP properties"),
        ('<!DOCTYPE a [<!ENTITY b "bbbb">]><a>&b;</a>', "has a DOCTYPE"),
        (XMP.replace("pond", "<own:a>" * 5000 + "</own:a>" * 5000), "a.xmp is nested too deeply"),
        (" " * (5 * 1024 * 1024 + 1), "a.xmp is larger than 5 MB"),
        ('<?xml version="1.0" encoding="foo"?><a/>', "names a text encoding that can't be read"),
    ],
    ids=["missing", "broken", "not xmp", "doctype", "deep", "large", "encoding"],
)
def test_sidecar_that_can_not_be_read(folder, content, expected):
    photo = _write(folder / "a.NEF")
    if content is not None:
        _write(folder / "a.xmp", content)
    code, message = _error("photo_sidecar", path=str(photo))
    assert code == "local_file_error"
    assert expected in message


def test_check_config_file(folder):
    config = {
        "processing": {"prep_queue_size": 0, "mobilenet_engine": "password=s3cret"},
        "database": {"engine": "postgres", "postgres": {"host": "h", "port": 1, "dbname": "d", "password": "s3cret"}},
        "services": [{"api_key": "s3cret"}],
    }
    out = _run("check_config_file", path=str(_write(folder / "config.json", json.dumps(config))))
    assert "s3cret" not in json.dumps(out)
    assert out["data"]["ok"] is False
    assert out["data"]["issues"] == [
        "processing.prep_queue_size must be a positive integer (got 0)",
        "processing.mobilenet_engine must be 'tensorflow' or 'torch' (got 'password=<redacted>",
        "database.postgres.user is required when engine is postgres",
    ]
    assert out["data"]["settings_with_a_secret"] == ["database.postgres.password", "services[0].api_key"]


@pytest.mark.parametrize(
    ("content", "issue"),
    [
        ('{"debug": true}', None),
        ('{"debug": true', "The file is not valid JSON"),
        ('{"a": {"b": 1, "b": 2}}', "The key 'b' is there more than once"),
        ("[]", "The file must hold a JSON object"),
        ('{"database": [1], "processing": "x"}', "processing must be an object"),
        (b"\xff\xfe{", "The file is not UTF-8 text"),
        ("[" * 200_000, "The file is nested too deeply"),
        ('{"a": ' + "9" * 5000 + "}", "The file holds a number that is too long"),
    ],
    ids=["fine", "broken", "repeated", "list", "sections", "encoding", "deep", "number"],
)
def test_config_file_problems(folder, content, issue):
    out = _data("check_config_file", path=str(_write(folder / "environment.json", content)))
    assert out["ok"] is (issue is None)
    assert issue is None or issue in out["issues"][0]


@pytest.mark.parametrize(
    ("config", "count"),
    [
        ({"api": {"key": "s3cret"}, "cache": {"key": "a"}}, 1),
        ({"api": [{"prod": {"url": "u", "key": "s3cret"}}, {"keywords": ["a"]}]}, 1),
        ({"tokens": ["s3cret"], "token": {"v": "s3cret"}}, 2),
        ({"token": 123456, "max_new_tokens": 512, "password": "", "cache_key": "a"}, 1),
    ],
)
def test_settings_with_a_secret(folder, config, count):
    out = _data("check_config_file", path=str(_write(folder / "a.json", json.dumps(config))))
    assert len(out["settings_with_a_secret"]) == count


@pytest.mark.parametrize("item", ['"%d":1', '"n%d":{"apixx":{"kez":1}}', '"x://u:p%d@h":1', '"l%d":[1,[2],{"a":3}]'])
def test_large_configuration_is_checked_in_time(folder, item):
    config = _write(folder / "a.json", "{" + ",".join(item % i for i in range(5_000_000 // (len(item) + 5))) + "}")
    started = time.perf_counter()
    assert _data("check_config_file", path=str(config))["ok"]
    assert time.perf_counter() - started < 12  # about 3 on a desktop


def test_large_configuration_gives_a_small_answer(folder):
    children = ",".join(f'"token{i}": "x"' for i in range(3000))
    for content in ('{"' + "k" * 1_000_000 + '": {' + children + "}}", "{" + ",".join(['"a":1,"b":2'] * 200_000) + "}"):
        started = time.perf_counter()
        out = _data("check_config_file", path=str(_write(folder / "a.json", content)))
        assert len(json.dumps(out)) < 50_000
        assert time.perf_counter() - started < 5


def test_example_configuration_is_fine(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv(local.SETTING, str(root))
    for name in ("config.example.json", "environment.example.json"):
        out = _data("check_config_file", path=str(root / name))
        assert (out["ok"], out["issues"]) == (True, [])


def test_search_log_file(folder):
    log = _write(folder / "webui.log", "start\nError one\nfine\n\x1b[31mERROR\x1b[0m two\nerror three")
    out = _data("search_log_file", path=str(log), text="error", limit=2)
    assert out["matches"] == [{"line": 4, "text": "ERROR two"}, {"line": 5, "text": "error three"}]
    assert out["earlier_lines_not_searched"] is True
    out = _data("search_log_file", path=str(log), text="ERROR")
    assert [m["line"] for m in out["matches"]] == [2, 4, 5]
    assert out["earlier_lines_not_searched"] is False
    assert _data("search_log_file", path=str(log), text="nothing")["matches"] == []
    assert _error("search_log_file", path=str(log), text="one\nfine")[0] == "validation_error"


def test_search_of_a_large_log_reads_the_end(folder, monkeypatch):
    monkeypatch.setattr(local, "MAX_LOG_BYTES", 40)
    log = _write(folder / "webui.log.1", "error early\n" + "x" * 50 + "\nerror late\n")
    out = _data("search_log_file", path=str(log), text="error")
    assert out == {"path": out["path"], "matches": [{"text": "error late"}], "earlier_lines_not_searched": True}


def test_search_finds_lines_with_letters_that_change_their_length(folder):
    log = _write(folder / "a.log", "\u0130\u0130\u0130 first\nsecond \u00c9t\u00e9\n")
    found = _data("search_log_file", path=str(log), text="\u00e9T\u00c9")["matches"]
    assert found == [{"line": 2, "text": "second \u00c9t\u00e9"}]
    assert _data("search_log_file", path=str(log), text="first")["matches"][0]["line"] == 1


def test_search_stops_in_time(folder, monkeypatch):
    monkeypatch.setattr(local, "MAX_SEARCH_SECONDS", -1)
    out = _data("search_log_file", path=str(_write(folder / "a.log", "x\nx\n")), text="x")
    assert (out["matches"], out["earlier_lines_not_searched"]) == ([], True)


def test_search_in_a_very_long_line(folder):
    log = _write(folder / "a.log", "y" * 5000 + " needle " + "y" * 100_000 + " far away\nneedle 2\n")
    first, second = _data("search_log_file", path=str(log), text="needle")["matches"]
    assert "needle" in first["text"]
    assert len(first["text"]) <= local.MAX_TEXT
    assert second == {"line": 2, "text": "needle 2"}
    assert _data("search_log_file", path=str(log), text="far away")["matches"] == []


def test_search_refuses_a_log_that_is_not_utf8(folder):
    log = _write(folder / "a.log", "password=s3cret\n".encode("utf-16"))
    assert "is not a UTF-8 text file" in _error("search_log_file", path=str(log), text="s")[1]


# --------------------------------------------------------------------------- secrets

SECRET_LINES = [
    "login password=s3cret ok",
    "PGPASSWORD: s3cret",
    '{"password": "s3cret with \\" quote s3cret", "a": 1}',
    r'body="{\"client_secret\": \"s3cret and more s3cret\"}"',
    "{'api_key': 's3cret s3cret'}",
    "Authorization: Bearer s3cret-s3cret",
    "header (b'authorization', b'Basic czNjcmV0s3cret')",
    "GET /x?access_token=s3cret&a=1",
    "postgresql://user:s3cret@host/db",
    "http://user:p@s3cret@host/db",
    "run --db-password s3cret --verbose",
    "Cookie: a=1; session=s3cret",
    "pass\x1b[0mword=s3cret",
    "key sk-s3cret0123456789abcdef used",
    "key glpat-s3cretabcdefghijklmn used",
    "Authorization: ApiKey s3cret",
    "Authorization: Negotiate s3cret",
    "Authorization: AWS4-HMAC-SHA256 Credential=AKIA/x, Signature=s3cret",
    'run --password "two s3cret"',
    "run --password 'two s3cret' --more",
    '{"api_keys": ["a", "s3cret"]}',
    '{"token": {"value": "s3cret"}}',
    '{"tokens": ["s3cret"]}',
    '{"api": {"key": "s3cret"}}',
    "API key: s3cret",
    "password:" + " " * 30 + "s3cret",
    "password" + " " * 60 + "= s3cret",
    "password = 'a' 's3cret'",
    "DB_PASS=s3cret",
    "password => s3cret",
    "password -> s3cret",
    "<password>s3cret</password>",
    "('password', 's3cret')",
    "postgresql://user:s3/cret@s3cret@host/db",
    "pass\u200bword=s3cret",
    "postgres://u:s3cret-pass=s3cret@h/db",
    "postgres://u:a@s3cret-token=b@s3cret@h/db",
    "run --db postgres://u:s3cret--password=s3cret@h/db",
    "dbPass=s3cret",
    "access_key=s3cret",
    "AccessKey: s3cret",
    "auth: s3cret",
    "x-auth=s3cret",
    "basicAuth = s3cret",
    "GET /x?token%3Ds3cret",
    "GET /x?next=%2Fy%3Fpassword%253ds3cret",
    '{"api": {"url": "http://h", "key": "s3cret"}}',
    "{'api': {'n': {'a': 1}, 'key': 's3cret'}}",
    "<api><url>x</url><key>s3cret</key></api>",
    '<api v="1"><key>s3cret</key></api>',
    '{"api": [{"url": "u", "key": "s3cret"}]}',
    '{"api": {"keywords": ["a"], "key": "s3cret"}}',
    '{"api": {"prod": {"key": "s3cret"}}}',
    r'{\"api\": {\"url\": \"u\", \"key\": \"s3cret\"}}',
    "GET /cb%3Ftoken%3Ds3cret HTTP/1.1 status: 200",
    "access_key%3Ds3cret&x=1",
    "('password', 's3cret') x=1",
    "DBPass=s3cret",
    "SMTPPass: s3cret",
    "APIAuth=s3cret",
    "dbPASS=s3cret",
    "authKey=s3cret",
    "oauth: s3cret",
]


@pytest.mark.parametrize("line", SECRET_LINES)
def test_log_search_masks_secrets_and_does_not_confirm_them(folder, line):
    log = _write(folder / "a.log", f"marker {line}\n")
    out = _data("search_log_file", path=str(log), text="marker")
    assert len(out["matches"]) == 1
    assert "s3cret" not in json.dumps(out)
    for guess in ("s3cret", "s3c"):
        assert _data("search_log_file", path=str(log), text=guess)["matches"] == []


@pytest.mark.parametrize("kind", ["RSA PRIVATE KEY", "PRIVATE KEY", "PGP PRIVATE KEY BLOCK"])
@pytest.mark.parametrize("before", ["", "z" * 17_000, "z" * 16_380], ids=["alone", "far in a long line", "at the cut"])
def test_log_search_masks_private_keys(folder, monkeypatch, kind, before):
    lines = "MIIabc\n" * 30
    key = f"{before}-----BEGIN {kind}-----\n{lines}abc=\n-----END {kind}-----"
    log = _write(folder / "a.log", f"abc before\n{key}\nabc after\n")
    for size in (local.MAX_LOG_BYTES, 120):  # with the second one, the key begins before the part that is searched
        monkeypatch.setattr(local, "MAX_LOG_BYTES", size)
        found = [m["text"] for m in _data("search_log_file", path=str(log), text="abc")["matches"]]
        assert found == (["abc before", "abc after"] if size > 120 else ["abc after"])


def test_masking_keeps_words_that_only_look_like_a_secret():
    for line in ("author: Ann", "compass=north", "api keywords: bird, tree", "author_id=1", "Passed: 3", "monkey: 1", "key: 1", "x http://h/p?a=1"):
        assert redact_text(line) == line


def test_long_line_is_not_cut_inside_an_address(folder):
    line = "needle:" + "y" * (local.MAX_LINE - 30) + "x://user:" + "s3cret" * 9 + "@host"
    out = _data("search_log_file", path=str(_write(folder / "a.log", line)), text="needle")
    assert len(out["matches"]) == 1
    assert _data("search_log_file", path=str(folder / "a.log"), text="s3c")["matches"] == []
    content = XMP.replace("t0ken-value", "x://user:" + "s3cret" * 4000 + "@host").replace("own:apiToken", "own:link")
    assert _data("photo_sidecar", path=str(_write(folder / "a.xmp", content)))["properties"]["own:link"] == "x://"
    config = _write(folder / "a.json", json.dumps({"x://user:" + "s3cret" * 40 + "@host": {"token": "a"}}))
    assert "s3c" not in json.dumps(_data("check_config_file", path=str(config)))


def test_key_under_api_in_a_sidecar(folder):
    content = XMP.replace("<own:name>", "<own:api><own:url>u</own:url><own:key>s3cret</own:key></own:api><own:name>")
    api = _data("photo_sidecar", path=str(_write(folder / "a.xmp", content)))["properties"]["own:place"]["own:api"]
    assert api == {"own:url": "u", "own:key": "<redacted>"}


def test_log_after_a_key_without_an_end_is_searched(folder):
    log = _write(folder / "a.log", "-----BEGIN PRIVATE KEY-----\n" + "z\n" * local.MAX_KEY + "abc after\n")
    assert len(_data("search_log_file", path=str(log), text="abc")["matches"]) == 1


def test_ordinary_text_is_not_masked(folder):
    line = "tokens: 512, scored 3 photos in 2.5 s at http://127.0.0.1:7860/ui for user@example.test"
    log = _write(folder / "a.log", line)
    assert _data("search_log_file", path=str(log), text="scored")["matches"][0]["text"] == line


@pytest.mark.parametrize(
    "part",
    [
        "password", '\\"', "eyJabcdefghijk.", "eyJ-", "://", "://a@", "cookie", "--token-", "--", "a", "token \\'", "sk-",
        "api ", "bearer ", "password     ", "tokens: 5 ", "-----BEGIN ", "api: {", "api key", "key: ", "oauth ", "DBPass", "x://a:pass=", "auth", "Pass", "token%25",
    ],
)
def test_masking_is_fast_for_any_text(part):
    line = (part * local.MAX_LINE)[: local.MAX_LINE]
    started = time.perf_counter()
    for _ in range(64):  # 1 MB
        redact_text(line)
    assert time.perf_counter() - started < 5


# --------------------------------------------------------------------------- where the actions may read

ACTIONS = {
    "photo_metadata": ("a.jpg", {}),
    "photo_sidecar": ("a.xmp", {}),
    "check_config_file": ("a.json", {}),
    "search_log_file": ("a.log", {"text": "x"}),
}


@pytest.mark.parametrize("op", ACTIONS)
def test_outside_paths_are_refused(folder, op, monkeypatch):
    name, more = ACTIONS[op]
    outside = _write(folder.parent / "outside" / name, XMP)
    _write(folder.parent / "allowed-not" / name)
    _link(folder / "linked", outside.parent)
    monkeypatch.setattr(local, "_start_folder", lambda: str(folder))
    paths = [
        str(outside),
        str(folder / ".." / "outside" / name),
        str(folder / "linked" / name),
        str(folder.parent / "allowed-not" / name),  # only starts like the allowed folder
        str(folder.parent / "outside" / f"missing-{name}"),  # the same answer as for a file that exists
        os.path.join("..", "outside", name),
    ]
    answers = set()
    for path in paths:
        out = _run(op, path=path, **more)
        assert out["code"] == "policy_rejected", path
        answers.add(out["message"])
    assert len(answers) == 1


@pytest.mark.parametrize("op", ACTIONS)
def test_link_to_a_file_outside_is_refused(folder, op):
    name, more = ACTIONS[op]
    _link(folder / name, _write(folder.parent / "outside" / name, XMP))
    assert _error(op, path=str(folder / name), **more)[0] == "policy_rejected"


def test_sidecar_that_links_outside_is_refused(folder):
    photo = _write(folder / "a.jpg")
    _link(folder / "a.xmp", _write(folder.parent / "outside.xmp", XMP))
    assert _error("photo_sidecar", path=str(photo))[0] == "policy_rejected"


@pytest.mark.skipif(os.name != "nt", reason="network paths and data streams of Windows")
def test_windows_paths(folder, monkeypatch):
    _write(folder / "a.log")
    looked_at = []
    real = os.path.realpath
    monkeypatch.setattr(local.os.path, "realpath", lambda p, **k: looked_at.append(str(p)) or real(p, **k))
    for path in (r"\\server\share\a.log", "//server/share/a.log", r"\\?\UNC\server\share\a.log", r"\\.\C:\a.log"):
        assert _error("search_log_file", path=path, text="x")[0] == "policy_rejected"
    assert not [p for p in looked_at if "server" in p]
    assert _error("search_log_file", path=f"{folder / 'a.log'}:other.log", text="x")[0] == "validation_error"


@pytest.mark.parametrize("op", ACTIONS)
def test_other_files_are_refused(folder, op):
    hidden = f".hidden{Path(ACTIONS[op][0]).suffix}"
    for name in ("a\nb.log", "a\ud800.log"):
        assert _error(op, path=str(folder / name), **ACTIONS[op][1])[0] == "validation_error"
    for name in ("secrets.json", "SECRETS.JSON", hidden, "notes.txt", "no_extension"):
        path = _write(folder / name, '{"password": "s3cret"}')
        out = _run(op, path=str(path), **ACTIONS[op][1])
        assert (out["status"], out["code"]) == ("error", "policy_rejected"), name
        assert "s3cret" not in json.dumps(out)


@pytest.mark.parametrize("op", ACTIONS)
def test_missing_file_is_named(folder, op):
    name, more = ACTIONS[op]
    code, message = _error(op, path=str(folder / name), **more)
    assert code == "local_file_error"
    assert name in message


def test_start_folder_is_allowed_without_the_setting(folder, monkeypatch):
    monkeypatch.setenv(local.SETTING, " ")
    monkeypatch.setattr(local, "_start_folder", lambda: str(folder))
    _write(folder / "sub" / "a.log", "found it")
    outside = _write(folder.parent / "b.log")
    assert _data("search_log_file", path="sub/a.log", text="found")["matches"] == [{"line": 1, "text": "found it"}]
    assert _error("search_log_file", path=str(outside), text="x")[0] == "policy_rejected"
    monkeypatch.setattr(local, "_start_folder", lambda: folder.anchor)
    code, message = _error("search_log_file", path=str(folder / "sub" / "a.log"), text="x")
    assert (code, local.SETTING in message) == ("local_setting_error", True)


def test_setting_with_several_folders(folder, tmp_path, monkeypatch):
    log = _write(tmp_path / "second" / "a.log", "found it")
    monkeypatch.setenv(local.SETTING, os.pathsep.join([str(folder), str(tmp_path / "gone"), str(log.parent)]))
    assert _data("search_log_file", path=str(log), text="found")["matches"] == [{"line": 1, "text": "found it"}]
    monkeypatch.setenv(local.SETTING, os.pathsep.join([str(folder), "photos"]))
    code, message = _error("search_log_file", path=str(log), text="x")  # never falls back to the start folder
    assert code == "local_setting_error"
    assert "Folder 2 in VEXLUM_LOCAL_ROOTS is not a full path" in message


# --------------------------------------------------------------------------- nothing is written or loaded


def test_no_action_writes(folder, exiftool):
    for name, content in {"a.jpg": "x", "a.xmp": XMP, "a.json": "{}", "a.log": "x"}.items():
        _write(folder / name, content)
    before = _state(folder)
    for op, (name, more) in ACTIONS.items():
        arguments = {"path": str(folder / name), **more}
        _data(op, **arguments)
        assert service.execute(f"local.{op}", arguments, dry_run=True)["status"] == "success"
    assert _state(folder) == before


def test_actions_do_not_import_the_backend(folder):
    log = str(_write(folder / "a.log", "found it"))
    code = f"""
import json, sys
from modules.vexlum import service
out = service.execute("local.search_log_file", {{"path": {log!r}, "text": "found"}})
backend = ("modules.config", "modules.db_postgres", "modules.mcp_server", "modules.xmp")
print(json.dumps([out["status"], [m for m in backend if m in sys.modules]]))
"""
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert json.loads(run.stdout) == ["success", []]
