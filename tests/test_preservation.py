import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from modules import xmp


def _keywords(path):
    desc = xmp._get_description(xmp._get_or_create_xmp(path)[0])
    return [e.text for e in desc.findall("dc:subject/rdf:Bag/rdf:li", xmp.NAMESPACES)]


def test_generated_keywords_keep_keywords_written_by_others(tmp_path):
    path = str(tmp_path / "bird.nef")
    write = xmp.write_metadata_unified
    assert write(path, keywords=["Field, note", "Heron"], rating=5)
    assert write(path, keywords=["Heron", "water"], rating=2, automatic=True)
    assert write(path, keywords=["sky"], automatic=True)
    # "water" was generated and is replaced; the earlier keywords were not.
    assert _keywords(path) == ["Field, note", "Heron", "sky"]
    # Review fields are written as before: automatic mode only merges keywords.
    desc = xmp._get_description(xmp._get_or_create_xmp(path)[0])
    assert desc.get("{{{}}}Rating".format(xmp.NAMESPACES["xmp"])) == "2"


def test_external_keyword_removal_survives_rescan(tmp_path):
    path = str(tmp_path / "bird.jpg")
    assert xmp.write_metadata_unified(path, keywords=["flying"], automatic=True)
    assert xmp.write_metadata_unified(path, keywords=["private"])
    assert xmp.write_metadata_unified(path, keywords=["flying", "new"], automatic=True)
    assert _keywords(path) == ["private", "new"]


NESTED = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF
 xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/">
 <rdf:Description rdf:about=""><crs:Look><rdf:Description crs:Name="Adobe Color"/></crs:Look></rdf:Description>
 {extra}</rdf:RDF></x:xmpmeta>"""
SUBJECT = """<rdf:Description rdf:about=""><dc:subject><rdf:Bag><rdf:li>mine</rdf:li></rdf:Bag></dc:subject>
 </rdf:Description>"""


@pytest.mark.parametrize("extra, kept", [("", []), (SUBJECT, ["mine"])])
def test_sidecar_with_several_descriptions_gets_keywords(tmp_path, extra, kept):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    side.write_text(NESTED.format(extra=extra))
    for generated in (["heron"], ["sky"]):
        assert xmp.write_metadata_unified(path, keywords=generated, automatic=True)
        root = xmp.ET.parse(side).getroot()
        bags = root.findall(".//dc:subject", xmp.NAMESPACES)
        assert len(bags) == 1
        assert [e.text for e in bags[0].findall(".//rdf:li", xmp.NAMESPACES)] == kept + generated
    assert b"Adobe Color" in side.read_bytes()


def test_generated_accessibility_text_is_refreshed(tmp_path):
    path = str(tmp_path / "bird.nef")
    for text in ("old", "new"):
        assert xmp.write_metadata_unified(
            path, alt_text=text + " alt", extended_description=text + " long", automatic=True
        )
    written = Path(xmp.get_xmp_path(path)).read_text(encoding="utf-8")
    assert "new alt" in written and "new long" in written and "old" not in written


def test_read_only_sidecar_is_left_alone(tmp_path):
    path = str(tmp_path / "bird.nef")
    assert xmp.write_metadata_unified(path, rating=1)
    side = Path(xmp.get_xmp_path(path))
    before = side.read_bytes()
    side.chmod(0o444)
    try:
        if os.access(side, os.W_OK):
            pytest.skip("running as a user that ignores file modes")
        assert not xmp.write_metadata_unified(path, rating=2)
        assert side.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == [side.name]
    finally:
        side.chmod(0o644)


def _rewrite_like_exiftool(side):
    """exiftool writes one description per namespace and turns every attribute into an element."""
    rdf = f"{{{xmp.NAMESPACES['rdf']}}}"
    root = xmp.ET.parse(side).getroot()
    parent = xmp._get_rdf(root)
    groups = {}
    for desc in parent.findall("rdf:Description", xmp.NAMESPACES):
        for name, value in desc.attrib.items():
            if not name.startswith(rdf):
                prop = xmp.ET.Element(name)
                prop.text = value
                groups.setdefault(name.split("}")[0], []).append(prop)
        for prop in desc:
            groups.setdefault(prop.tag.split("}")[0], []).append(prop)
        parent.remove(desc)
    for _, props in sorted(groups.items()):  # dc:subject is not in the first description
        desc = xmp.ET.SubElement(parent, rdf + "Description", {rdf + "about": ""})
        desc.extend(props)
    xmp.ET.ElementTree(root).write(side, encoding="utf-8", xml_declaration=True)


def _subjects_and_markers(side):
    top = xmp._get_rdf(xmp.ET.parse(side).getroot()).findall("rdf:Description", xmp.NAMESPACES)
    subjects = [s for d in top for s in d.findall("dc:subject", xmp.NAMESPACES)]
    markers = [d.get(xmp._OWNER) for d in top if xmp._OWNER in d.attrib]
    markers += [m.text for d in top for m in d.findall(xmp._OWNER)]
    return [[e.text for e in s.findall(".//rdf:li", xmp.NAMESPACES)] for s in subjects], markers


def test_retagging_after_exiftool_replaces_only_generated_keywords(tmp_path, monkeypatch):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    embedded = []
    monkeypatch.setattr(
        xmp, "_write_metadata_embedded", lambda *a, **kw: embedded.append(a[3]) or True
    )
    monkeypatch.setattr(xmp, "_read_in_file_keywords", lambda path: xmp._InFile(*(embedded[-1:] or [[]]) * 2))
    assert xmp.write_metadata_unified(path, keywords=["mine"], rating=3)
    for word in ("heron", "river", "lake"):
        assert xmp.write_metadata_unified(path, keywords=[word], use_embedded=True, automatic=True)
        subjects, markers = _subjects_and_markers(side)
        assert subjects == [["mine", word]]
        assert [json.loads(m)["keywords"] for m in markers] == [[word]]
        assert embedded[-1] == ["mine", word]
        _rewrite_like_exiftool(side)
        assert _subjects_and_markers(side) == (subjects, markers)
        assert xmp.read_xmp_full(path)["keywords"] == ["mine", word]


@pytest.mark.parametrize("left", [["mine"], []])
def test_removed_keyword_stays_removed_after_exiftool(tmp_path, left):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    assert xmp.write_metadata_unified(path, keywords=["mine"], rating=3)
    assert xmp.write_metadata_unified(path, keywords=["heron"], automatic=True)
    _rewrite_like_exiftool(side)
    tree = xmp.ET.parse(side)
    for desc in xmp._get_rdf(tree.getroot()):
        for subject in desc.findall("dc:subject", xmp.NAMESPACES):
            if not left:
                desc.remove(subject)
            for bag in subject:
                for item in bag.findall("rdf:li", xmp.NAMESPACES):
                    if item.text not in left:
                        bag.remove(item)
    tree.write(side, encoding="utf-8", xml_declaration=True)
    for _ in range(2):
        assert xmp.write_metadata_unified(path, keywords=["heron", "river"], automatic=True)
        subjects, markers = _subjects_and_markers(side)
        assert subjects == [left + ["river"]]
        assert len(markers) == 1
        _rewrite_like_exiftool(side)


def test_copies_of_the_generated_marker_are_joined(tmp_path):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    assert xmp.write_metadata_unified(path, keywords=["heron", "river"], automatic=True)
    tree = xmp.ET.parse(side)
    rdf = xmp._get_rdf(tree.getroot())
    rdf[0].set(xmp._OWNER, '{"version":1,"keywords":["river"],"suppressed":["fog"]}')
    other = xmp.ET.SubElement(rdf, rdf[0].tag)
    xmp.ET.SubElement(other, xmp._OWNER).text = '{"version":1,"keywords":["heron"],"suppressed":["mud"]}'
    tree.write(side, encoding="utf-8", xml_declaration=True)
    assert xmp.write_metadata_unified(path, keywords=["lake", "fog", "mud"], automatic=True)
    subjects, markers = _subjects_and_markers(side)
    assert subjects == [["lake"]]
    assert [json.loads(m) for m in markers] == [
        {"version": 1, "suppressed": ["fog", "mud"], "keywords": ["lake"]}
    ]


def test_unknown_marker_version_in_an_element_is_refused(tmp_path):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    assert xmp.write_metadata_unified(path, keywords=["heron"], automatic=True)
    _rewrite_like_exiftool(side)
    side.write_text(side.read_text(encoding="utf-8").replace('"version":1', '"version":2'), encoding="utf-8")
    before = side.read_bytes()
    assert '"version":2' in before.decode()
    assert not xmp.write_metadata_unified(path, keywords=["lake"], automatic=True)
    assert side.read_bytes() == before


@pytest.mark.parametrize("fields, argument", [
    ({"alt_text": "a heron"}, "-XMP-iptcCore:AltTextAccessibility=a heron"),
    ({"extended_description": "a heron at dusk"}, "-XMP-iptcCore:ExtDescrAccessibility=a heron at dusk"),
    ({}, None),
])
def test_embedded_write_of_a_single_field(tmp_path, monkeypatch, fields, argument):
    image = tmp_path / "bird.jpg"
    image.touch()
    calls = []
    monkeypatch.setattr(
        "modules.exif_extractor.run_exiftool_write",
        lambda cmd, target: calls.append(cmd) or SimpleNamespace(returncode=0, stderr=""),
    )
    assert xmp._write_metadata_embedded(str(image), **fields)
    assert [cmd[2:-1] for cmd in calls] == ([[argument]] if argument else [])


def _in_use():
    return PermissionError(13, "in use")


def test_sidecar_write_waits_for_another_reader(tmp_path, monkeypatch):
    path = str(tmp_path / "bird.nef")
    assert xmp.write_metadata_unified(path, rating=1)
    replace, failures = os.replace, [_in_use(), _in_use()]

    def busy_twice(*args):
        if failures:
            raise failures.pop()
        replace(*args)

    monkeypatch.setattr(xmp.os, "replace", busy_twice)
    assert xmp.write_metadata_unified(path, rating=2)
    assert not failures
    assert xmp.read_xmp(path)["rating"] == 2


@pytest.mark.skipif(os.name != "nt", reason="only Windows locks open files")
def test_sidecar_open_in_another_reader_is_written_on_windows(tmp_path):
    path = str(tmp_path / "bird.nef")
    assert xmp.write_metadata_unified(path, rating=1)
    with open(xmp.get_xmp_path(path), "rb") as reader:
        timer = threading.Timer(0.3, reader.close)
        timer.start()
        assert xmp.write_metadata_unified(path, rating=2)
        timer.join()
    assert xmp.read_xmp(path)["rating"] == 2


@pytest.mark.parametrize("changed", [False, True])
def test_sidecar_that_stays_in_use_or_changes_is_left_alone(tmp_path, monkeypatch, changed):
    path = str(tmp_path / "bird.nef")
    assert xmp.write_metadata_unified(path, rating=1)
    side = Path(xmp.get_xmp_path(path))
    before = side.read_bytes()
    replace, attempts = os.replace, []

    def busy(*args):
        attempts.append(args)
        if changed and len(attempts) > 1:
            return replace(*args)
        raise _in_use()

    def wait(seconds):
        if changed:  # another program saves the sidecar in the meantime
            side.write_bytes(before + b"\n")

    monkeypatch.setattr(xmp.os, "replace", busy)
    monkeypatch.setattr("time.sleep", wait)
    assert not xmp.write_metadata_unified(path, rating=2)
    assert side.read_bytes() == before + (b"\n" if changed else b"")
    assert len(attempts) == 1 if changed else len(attempts) > 2
    assert [p.name for p in tmp_path.iterdir()] == [side.name]


@pytest.mark.parametrize("subject, kept", [
    ("<dc:subject/>", []),
    ("<dc:subject><rdf:Seq><rdf:li>mine</rdf:li></rdf:Seq></dc:subject>", ["mine"]),
])
def test_unusual_keyword_collections_are_merged(tmp_path, subject, kept):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    side.write_text(NESTED.format(extra=f'<rdf:Description rdf:about="">{subject}</rdf:Description>'))
    assert xmp.write_metadata_unified(path, keywords=["heron"], alt_text="a heron", automatic=True)
    root = xmp.ET.parse(side).getroot()
    assert [e.text for e in root.findall(".//dc:subject/rdf:Bag/rdf:li", xmp.NAMESPACES)] == kept + ["heron"]
    assert "a heron" in side.read_text(encoding="utf-8")


def test_keywords_never_go_inside_a_nested_description(tmp_path):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    nested = NESTED.format(extra="").replace(
        '<rdf:Description crs:Name="Adobe Color"/>',
        '<rdf:Description crs:Name="Adobe Color"><dc:subject><rdf:Bag/></dc:subject></rdf:Description>')
    side.write_text(nested)
    assert xmp.write_metadata_unified(path, keywords=["heron"], automatic=True)
    root = xmp.ET.parse(side).getroot()
    top = root.findall("rdf:RDF/rdf:Description/dc:subject/rdf:Bag/rdf:li", xmp.NAMESPACES)
    assert [e.text for e in top] == ["heron"]


@pytest.mark.parametrize("content", [
    "",
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/>',
])
def test_empty_sidecar_can_be_written(tmp_path, content):
    path = str(tmp_path / "bird.nef")
    Path(xmp.get_xmp_path(path)).write_text(content)
    assert xmp.write_metadata_unified(path, rating=3, keywords=["heron"], automatic=True)
    assert _keywords(path) == ["heron"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_sidecar_keeps_its_permissions(tmp_path):
    path = str(tmp_path / "bird.nef")
    assert xmp.write_metadata_unified(path, rating=1)
    side = Path(xmp.get_xmp_path(path))
    side.chmod(0o664)
    assert xmp.write_metadata_unified(path, rating=2)
    assert side.stat().st_mode & 0o777 == 0o664


def test_corrupt_sidecar_is_not_recreated(tmp_path, monkeypatch):
    path = str(tmp_path / "bird.nef")
    side = Path(xmp.get_xmp_path(path))
    side.write_bytes(b"<corrupt")
    calls = []
    monkeypatch.setattr(
        xmp, "_write_metadata_embedded", lambda *a, **kw: calls.append(a) or True
    )
    result = xmp.write_metadata_result(path, rating=2, use_embedded=True)
    assert result.sidecar is False and result.embedded is True
    assert side.read_bytes() == b"<corrupt"
    # The boolean wrapper keeps its meaning: at least one requested write succeeded.
    assert xmp.write_metadata_unified(path, rating=2, use_embedded=True)
    assert not xmp.write_metadata_unified(path, rating=2)


def test_paired_files_still_get_sidecar_writes(tmp_path):
    for ext in ("nef", "JPG"):
        (tmp_path / ("bird." + ext)).touch()
    assert xmp.write_metadata_unified(str(tmp_path / "bird.nef"), rating=4)
    assert xmp.write_pick_reject_flag(str(tmp_path / "bird.nef"), 1)


@pytest.mark.parametrize("floor, stamped", [(0.25, True), (0, True), (None, False), ("0.2", False), (True, False)])
def test_version_stamp_only_for_numeric_floors(floor, stamped):
    from modules.tagging import TAGGER_VERSION, tagger_version_for

    assert (tagger_version_for(floor) != TAGGER_VERSION) is stamped


def _floor_scorer(monkeypatch):
    from modules.tagging import KeywordScorer

    scorer = KeywordScorer.__new__(KeywordScorer)
    scorer.load_model = lambda: None
    # "water" loses the softmax to "bird" although its own similarity is high.
    monkeypatch.setattr(
        scorer, "_score_prompts_from_embedding", lambda emb, prompts: ([0.9, 0.08, 0.02], [0.35, 0.3, 0.1], emb)
    )
    return scorer


WORDS = ["bird", "water", "city"]


@pytest.mark.parametrize("options, expected", [
    ({}, ["bird"]),
    ({"cosine_floor": 0.25}, ["bird", "water"]),
    ({"cosine_floor": 0}, ["bird", "water", "city"]),
    ({"cosine_floor": 0.25, "top_k": 1}, ["bird"]),
    ({"cosine_floor": 0.25, "keyword_floors": {"bird": 0.5, "city": 0.05}}, ["water", "city"]),
])
def test_keywords_are_accepted_on_their_own_score(monkeypatch, options, expected):
    scorer = _floor_scorer(monkeypatch)
    words, confidence, relevance = scorer.predict(
        "/fake.jpg", keywords=WORDS, image_embedding=[1.0], return_scores=True, **options
    )
    assert words == expected
    assert scorer.predict("/fake.jpg", keywords=WORDS, image_embedding=[1.0], **options) == expected
    # Confidence stays the softmax value, whichever way a keyword was accepted.
    assert confidence == {w: dict(zip(WORDS, [0.9, 0.08, 0.02]))[w] for w in expected}
    assert set(relevance) == set(expected)


@pytest.mark.parametrize("with_scores", [True, False])
@pytest.mark.parametrize("floor, expected", [(0.25, ["bird", "water"]), (None, ["bird"]), ("0.25", ["bird"])])
def test_a_run_passes_its_keyword_floor_to_the_scorer(monkeypatch, floor, expected, with_scores):
    from modules import tagging_image_processor

    monkeypatch.setattr(tagging_image_processor, "_embedding_persistence_flags", lambda: (True, False))
    runner = SimpleNamespace(
        tagging_engine=None, scorer=_floor_scorer(monkeypatch), keyword_cosine_floor=floor,
        _reuse_clip_embedding=lambda image_id: [1.0], _persist_tagging_embeddings=lambda *a: None,
    )
    result = tagging_image_processor._run_inference(
        runner, {"id": 1}, inference_path="/fake.jpg", custom_keywords=WORDS,
        generate_captions=False, write_keyword_relevance=with_scores,
    )
    assert result.tags == expected


@pytest.mark.parametrize("configured, model, version", [
    ("pinned", "clip-model", "pinned"),
    (None, "clip-model", "clip-model"),
    (None, None, None),
])
def test_only_embeddings_of_the_current_model_are_reused(monkeypatch, configured, model, version):
    from modules import config, tagging
    from modules.embedding_spaces import CLIP_IMAGE_DIM, CLIP_IMAGE_SPACE_CODE

    section = {"model_versions": {CLIP_IMAGE_SPACE_CODE: configured}}
    monkeypatch.setattr(config, "get_config_section", lambda name: section)
    stored = {}
    asked = []

    def lookup(space, ids, *, model_version=None):
        asked.append((space, ids, model_version))
        return stored

    monkeypatch.setattr(tagging.db, "get_image_embeddings_batch_for_space", lookup)
    runner = tagging.TaggingRunner()
    runner.scorer = SimpleNamespace(model_name=model)
    assert runner._reuse_clip_embedding(7) is None
    assert asked == ([(CLIP_IMAGE_SPACE_CODE, [7], version)] if version else [])
    for value, usable in ((1.0, True), (0.0, False), (float("nan"), False)):
        stored[7] = np.full(CLIP_IMAGE_DIM, value, dtype=np.float32).tobytes()
        assert (runner._reuse_clip_embedding(7) is not None) is bool(usable and version)


@pytest.mark.parametrize("version", [None, "clip-model"])
def test_embedding_lookup_filters_by_model_version(monkeypatch, version):
    from modules import db_legacy, embedding_spaces

    queries = []
    monkeypatch.setattr(db_legacy, "_get_db_engine", lambda: "postgres")
    monkeypatch.setattr(embedding_spaces, "get_embedding_space_id", lambda code: 3)
    monkeypatch.setattr(
        db_legacy, "db_postgres",
        SimpleNamespace(execute_select=lambda sql, params: queries.append((sql, params)) or []),
    )
    space = embedding_spaces.CLIP_IMAGE_SPACE_CODE
    assert db_legacy.get_image_embeddings_batch_for_space(space, [7, 8], model_version=version) == {}
    [(sql, params)] = queries
    assert ("e.model_version = %s" in sql) is bool(version)
    assert params == ((3, 7, 8, version) if version else (3, 7, 8))
    assert sql.count("%s") == len(params)


# --- Keywords inside the photo file (af-8w9ib) -------------------------------------------------

needs_exiftool = pytest.mark.skipif(not shutil.which("exiftool"), reason="needs the exiftool program")


def _photo(tmp_path, *words, name="bird.jpg"):
    from PIL import Image

    path = tmp_path / name
    Image.new("RGB", (16, 16)).save(path)
    if words:
        _exiftool(path, *[f"-{tag}+={w}" for w in words for tag in ("XMP-dc:Subject", "IPTC:Keywords")])
    return str(path)


def _exiftool(path, *args):
    subprocess.run(["exiftool", "-q", "-overwrite_original", *args, str(path)], check=True)


def _in_file(path):
    cmd = ["exiftool", "-j", "-XMP-dc:Subject", "-IPTC:Keywords", path]
    found = json.loads(subprocess.run(cmd, capture_output=True, encoding="utf-8", check=True).stdout, parse_int=str,
                       parse_float=str)[0]
    lists = [found.get(tag, []) for tag in ("Subject", "Keywords")]
    return tuple(words if isinstance(words, list) else [words] for words in lists)


def _tag(path, *words, **fields):
    return xmp.write_metadata_result(path, keywords=list(words), use_embedded=True, automatic=True, **fields)


def _edit_sidecar(path, remove):
    side = xmp.get_xmp_path(path)
    _exiftool(side, f"-XMP-dc:Subject-={remove}")
    assert remove not in _all_keywords(path)


def _all_keywords(path):
    return [w for words in _subjects_and_markers(Path(xmp.get_xmp_path(path)))[0] for w in words]


@needs_exiftool
@pytest.mark.parametrize("sidecar", [None, [], ["from sidecar"]])
def test_keyword_inside_the_file_survives_retagging(tmp_path, sidecar):
    path = _photo(tmp_path, "my word")
    mine = ["my word"]
    if sidecar is not None:
        assert xmp.write_metadata_unified(path, rating=3, keywords=sidecar)
        mine = sidecar + mine
    for generated in ("heron", "river"):
        result = _tag(path, generated)
        assert result.sidecar and result.embedded
        assert _all_keywords(path) == mine + [generated]
        for words in _in_file(path):
            assert sorted(words) == sorted(mine + [generated])


@needs_exiftool
def test_run_without_keywords_clears_only_generated_ones(tmp_path):
    path = _photo(tmp_path, "my word")
    _tag(path, "heron", "river")
    assert _tag(path, title="A bird").embedded
    assert _all_keywords(path) == ["my word"]
    assert _in_file(path) == (["my word"], ["my word"])
    other = _photo(tmp_path, name="other.jpg")
    _tag(other, "heron")
    assert _tag(other).embedded
    assert _all_keywords(other) == [] and _in_file(other) == ([], [])


@needs_exiftool
@pytest.mark.parametrize("word", ["my word", "heron"])
def test_keyword_removed_from_the_sidecar_does_not_come_back_from_the_file(tmp_path, word):
    path = _photo(tmp_path, "my word")
    _tag(path, "heron")
    _edit_sidecar(path, word)
    left = [w for w in ("my word",) if w != word]
    for _ in range(2):
        _tag(path, "heron", "river")
        expected = sorted(left + (["heron"] if word != "heron" else []) + ["river"])
        assert sorted(_all_keywords(path)) == expected
        assert [sorted(words) for words in _in_file(path)] == [expected, expected]


@needs_exiftool
def test_unusual_keywords_inside_the_file_are_not_damaged(tmp_path):
    long = "a very long keyword " * 5 + "end"
    words = ["цапля", long, "café", "2023", "1e5", "Field, note"]
    path = _photo(tmp_path, *words)
    before = _in_file(path)
    assert "?????" in before[1] and long[:64] in before[1]  # what IPTC keeps of them
    for generated in ("heron", "river"):
        _tag(path, generated)
        assert _all_keywords(path) == words + [generated]
        subjects, iptc = _in_file(path)
        assert subjects == before[0] + [generated] and iptc == before[1] + [generated]


CUT = "第12回釧路湿原国立公園の丹頂鶴撮影会の写真集です"  # 64 bytes end inside a character


def _declare_utf8(path):
    _exiftool(path, "-IPTC:CodedCharacterSet=UTF8", "-IPTC:Keywords=x")
    _exiftool(path, "-IPTC:Keywords-=x")


@needs_exiftool
@pytest.mark.parametrize("word", ["цапля", "鷺", "цапля bird", "cafe\u0301", "ча\u0438\u0306ка", "x" * 65, CUT])
@pytest.mark.parametrize("next_words", [["heron"], []])
@pytest.mark.parametrize("full_write", [False, True])
def test_keyword_that_iptc_would_change_goes_only_to_xmp(tmp_path, word, next_words, full_write):
    path = _photo(tmp_path, "my word")
    if full_write:
        _fix_image_metadata(path, "my word", word)
        assert _in_file(path) == (["my word", word], ["my word"])
        _edit_sidecar(path, word)
    else:
        for _ in range(2):
            _tag(path, word)
            assert _all_keywords(path) == ["my word", word]
            assert _in_file(path) == (["my word", word], ["my word"])
    for _ in range(2):
        _tag(path, *next_words, title="A bird")
        assert _all_keywords(path) == ["my word"] + next_words
        assert _in_file(path) == (["my word"] + next_words,) * 2


@needs_exiftool
def test_full_write_without_any_word_for_iptc_clears_the_old_ones(tmp_path):
    path = _photo(tmp_path, "my word")
    _fix_image_metadata(path, "цапля")
    assert _in_file(path) == (["цапля"], [])


@needs_exiftool
@pytest.mark.parametrize("word", ["цапля", "鷺", "cafe\u0301"])
def test_utf8_iptc_gets_and_loses_non_latin_keywords(tmp_path, word):
    path = _photo(tmp_path)
    _declare_utf8(path)
    for words in ([word], ["совка", CUT], [word], ["heron"]):
        _tag(path, *words)
        assert _in_file(path) == (words, [w for w in words if w != CUT])


@needs_exiftool
@pytest.mark.parametrize("utf8", [False, True])
@pytest.mark.parametrize("word", ["цапля bird", "cafe\u0301", "x" * 70, CUT, CUT[:-3], CUT[1:]])
def test_altered_iptc_copy_never_becomes_a_keyword(tmp_path, word, utf8):
    path = _photo(tmp_path)
    if utf8:
        _declare_utf8(path)
    _exiftool(path, f"-XMP-dc:Subject={word}", f"-IPTC:Keywords={word}")
    before = _in_file(path)[1]
    for _ in range(3):
        _tag(path, "heron")
        assert _all_keywords(path) == [word, "heron"]
        assert _in_file(path) == ([word, "heron"], before + ["heron"])
    # The copy isn't the app's, so it stays, but it doesn't come back as a keyword.
    _edit_sidecar(path, word)
    for generated in ("river", "lake"):
        _tag(path, generated)
        assert _all_keywords(path) == [generated] and _in_file(path)[0] == [generated]
        assert [w for w in before if w != word] == [w for w in _in_file(path)[1] if w != generated]


@needs_exiftool
@pytest.mark.parametrize("charset, word, copy", [
    ("cp1251", "цапля", "öàïëÿ"),
    ("cp1251", "большая серая цапля " * 4 + "весной", None),  # also cut
    ("cp1250", "čáp", "èáp"),
    ("MacRoman", "café", "cafŽ"),
    ("MacRoman", "forêt", "for\x90t"),
])
def test_iptc_copy_in_an_undeclared_character_set_never_becomes_a_keyword(tmp_path, charset, word, copy):
    path = _photo(tmp_path)
    _exiftool(path, "-charset", f"iptc={charset}", f"-XMP-dc:Subject={word}", f"-IPTC:Keywords={word}")
    before = _in_file(path)[1]
    assert before == [copy] if copy else before != [word]
    for generated in ("heron", "river"):
        _tag(path, generated)
        assert _all_keywords(path) == [word, generated]
        assert _in_file(path) == ([word, generated], [*before, generated])
    _edit_sidecar(path, word)
    _tag(path, "lake")
    assert _all_keywords(path) == ["lake"] and _in_file(path) == (["lake"], [*before, "lake"])


@needs_exiftool
@pytest.mark.parametrize("start", ["", "a "])
def test_cut_copy_of_question_marks_does_not_hide_other_keywords(tmp_path, start):
    word = start + "большая серая цапля " * 4 + "весной"
    path = _photo(tmp_path, word)
    copy = _in_file(path)[1]
    assert copy[0].startswith(start + "???????")
    for generated in ("heron", "albatross"):
        _tag(path, generated)
        assert _all_keywords(path) == [word, generated]
        assert _in_file(path) == ([word, generated], [*copy, generated])


@needs_exiftool
def test_full_write_in_another_unicode_spelling(tmp_path):
    path = _photo(tmp_path)
    _declare_utf8(path)
    _tag(path, "café")
    _fix_image_metadata(path, "cafe\u0301", "чайка", "ча\u0438\u0306ка")
    _tag(path, "lake")
    assert _all_keywords(path) == ["чайка", "ча\u0438\u0306ка", "lake"]  # "café" was generated
    assert len(_in_file(path)[1]) == 2


@needs_exiftool
@pytest.mark.parametrize("own", ["цапля", "совка"])
@pytest.mark.parametrize("file_write_fails", [False, True])
def test_non_latin_word_added_later_by_the_user_stays(tmp_path, monkeypatch, own, file_write_fails):
    path = _photo(tmp_path)
    with monkeypatch.context() as broken:
        if file_write_fails:
            broken.setattr(xmp, "_write_metadata_embedded", lambda *a, **kw: False)
        _tag(path, "цапля")
    _tag(path, "совка" if own == "цапля" else "heron")
    _exiftool(path, f"-XMP-dc:Subject+={own}", f"-IPTC:Keywords+={own}")
    for generated in ("lake", "sky"):
        _tag(path, generated)
        assert _all_keywords(path) == [own, generated]
        assert sorted(_in_file(path)[0]) == sorted([own, generated])


@needs_exiftool
def test_long_keyword_in_utf8_iptc_is_not_added_twice(tmp_path):
    word = "очень длинное ключевое слово о большой серой цапле"
    path = _photo(tmp_path)
    _exiftool(path, "-IPTC:CodedCharacterSet=UTF8", f"-IPTC:Keywords={word}", f"-XMP-dc:Subject={word}")
    before = _in_file(path)
    _tag(path, "heron")
    assert _all_keywords(path) == [word, "heron"]
    assert _in_file(path) == (before[0] + ["heron"], before[1] + ["heron"])


@needs_exiftool
def test_keyword_only_in_iptc_reaches_the_sidecar(tmp_path):
    path = _photo(tmp_path)
    _exiftool(path, "-IPTC:Keywords=my word")
    _tag(path, "heron")
    assert _all_keywords(path) == ["my word", "heron"]
    assert _in_file(path) == (["my word", "heron"], ["my word", "heron"])


@needs_exiftool
@pytest.mark.parametrize("entry", ["heron,lake", "heron, lake", "my word,heron"])
@pytest.mark.parametrize("parts_stay", [True, False])
def test_entry_with_commas_stays(tmp_path, entry, parts_stay):
    path = _photo(tmp_path, "my word")
    _tag(path, "heron", "lake")
    if not parts_stay:
        for tag in ("XMP-dc:Subject", "IPTC:Keywords"):
            _exiftool(path, f"-{tag}-=heron", f"-{tag}-=lake")
        _exiftool(xmp.get_xmp_path(path), "-XMP-dc:Subject=")
    _exiftool(path, f"-XMP-dc:Subject+={entry}", f"-IPTC:Keywords+={entry}")
    expected = sorted(["my word"] * parts_stay + [entry])
    for generated in ("river", "sky"):
        _tag(path, generated)
        assert sorted(_all_keywords(path)) == sorted(expected + [generated])
        assert [sorted(words) for words in _in_file(path)] == [sorted(expected + [generated])] * 2


@needs_exiftool
def test_two_files_with_one_sidecar_keep_their_own_keywords(tmp_path):
    tiff = _photo(tmp_path, "tiff word", name="bird.tif")  # stands for the RAW of a RAW and JPEG pair
    jpeg = _photo(tmp_path, "jpeg word", "heron")
    _tag(tiff, "heron")
    _tag(jpeg, "river")
    # "heron" was generated for the TIFF, but someone else wrote it into the JPEG.
    assert _all_keywords(jpeg) == ["tiff word", "jpeg word", "heron", "river"]
    _tag(tiff, "lake")
    assert _all_keywords(tiff) == ["tiff word", "jpeg word", "heron", "lake"]
    assert "tiff word" in _in_file(tiff)[0] and {"jpeg word", "heron"} <= set(_in_file(jpeg)[0])


@needs_exiftool
def test_generated_keywords_stay_known_after_a_failed_file_write(tmp_path, monkeypatch):
    path = _photo(tmp_path, "my word")
    _tag(path, "heron")
    with monkeypatch.context() as broken:
        broken.setattr(xmp, "_write_metadata_embedded", lambda *a, **kw: False)
        assert not _tag(path, "river").embedded
    assert sorted(_in_file(path)[0]) == ["heron", "my word"]
    _tag(path, "lake")
    assert _all_keywords(path) == ["my word", "lake"]
    assert sorted(_in_file(path)[0]) == ["lake", "my word"]


@needs_exiftool
@pytest.mark.parametrize("problem", ["file unreadable", "sidecar corrupt"])
def test_file_keywords_stay_if_they_cannot_be_merged(tmp_path, monkeypatch, problem):
    path = _photo(tmp_path, "my word")
    before = _in_file(path)
    side = Path(xmp.get_xmp_path(path))
    if problem == "sidecar corrupt":
        side.write_bytes(b"<corrupt")
    with monkeypatch.context() as broken:
        if problem == "file unreadable":
            broken.setattr(xmp, "_read_in_file_keywords", lambda path: None, raising=False)
        result = _tag(path, "heron", title="A bird")
    assert result.embedded is False
    assert _in_file(path) == before
    cmd = ["exiftool", "-s3", "-XMP-dc:Title", path]
    title = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
    assert title == ("" if problem == "file unreadable" else "A bird")
    if problem == "sidecar corrupt":
        assert side.read_bytes() == b"<corrupt" and not result.ok
        side.unlink()
    _tag(path, "river")
    assert _all_keywords(path) == ["my word", "river"]


@pytest.mark.parametrize("stdout, code", [
    ("", 1),
    ("not json", 0),
    ("[]", 0),
    ('[{"SourceFile": "bird.jpg"}]', 0),  # a file exiftool doesn't recognise
    ('[{"SourceFile": "bird.jpg", "FileType": "JPEG", "Error": "File format error"}]', 0),
    ('[{"SourceFile": "bird.jpg", ":FileType": "JPEG"}]', 1),
    # The damage isn't always the first warning.
    ('[{":FileType": "JPEG", ":Warning": "[minor] x", "Copy1:Warning": "XMP format error (no closing tag)"}]', 0),
    (subprocess.TimeoutExpired("exiftool", 30), 0),
    (FileNotFoundError("exiftool"), 0),
])
def test_unreadable_file_is_not_taken_for_one_without_keywords(tmp_path, monkeypatch, stdout, code):
    def run(cmd, **kw):
        if isinstance(stdout, Exception):
            raise stdout
        return SimpleNamespace(returncode=code, stdout=stdout, stderr="")

    monkeypatch.setattr("subprocess.run", run)
    assert xmp._read_in_file_keywords(str(tmp_path / "bird.jpg")) is None


def test_manual_keyword_edit_still_replaces_the_list_in_the_file(tmp_path, monkeypatch):
    image = tmp_path / "bird.jpg"
    image.touch()
    calls = []
    monkeypatch.setattr(
        "modules.exif_extractor.run_exiftool_write",
        lambda cmd, target: calls.append(cmd) or SimpleNamespace(returncode=0, stderr=""),
    )
    assert xmp.write_metadata_unified(str(image), keywords=["a", "b"], use_embedded=True)
    assert [cmd[2:-1] for cmd in calls] == [["-Keywords=a", "-XMP:Subject=a", "-Keywords=b", "-XMP:Subject=b"]]


@needs_exiftool
@pytest.mark.parametrize("tag", ["rdf:li", "rdf:Bag", "dc:subject", "rdf:RDF"])
def test_file_with_damaged_xmp_is_left_alone(tmp_path, tag):
    path = Path(_photo(tmp_path))
    _exiftool(path, "-XMP-dc:Subject+=my word", "-XMP-dc:Subject+=other word")
    data = path.read_bytes()
    assert f"</{tag}>".encode() in data
    path.write_bytes(data.replace(f"</{tag}>".encode(), f"</{tag[:-1]}X>".encode(), 1))
    before = path.read_bytes()
    for generated in ("heron", "river"):
        result = _tag(str(path), generated, title="A bird")
        # exiftool would drop the keywords here even if it only wrote the title.
        assert result.sidecar and result.embedded is False and path.read_bytes() == before
        assert _all_keywords(str(path)) == [generated]


@needs_exiftool
def test_control_character_in_the_file_does_not_block_the_sidecar(tmp_path):
    path = Path(_photo(tmp_path, "my#word"))
    data = path.read_bytes()
    path.write_bytes(data.replace(b"my#word", b"my\x01word"))
    before = path.read_bytes()
    assert before != data
    result = _tag(str(path), "heron", title="A bird")
    assert result.sidecar and result.embedded is False and path.read_bytes() == before
    assert _all_keywords(str(path)) == ["heron"]


def test_harmless_warning_does_not_stop_the_reader(tmp_path, monkeypatch):
    stdout = '[{":FileType": "JPEG", ":Warning": "[minor] XMP is missing xpacket wrapper", ":Subject": ["a", 2023, true]}]'
    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=stdout))
    assert xmp._read_in_file_keywords(str(tmp_path / "bird.jpg"))[:2] == (["a", "2023", "true"], [])


@needs_exiftool
@pytest.mark.parametrize("file_write_fails", [False, True])
def test_generated_word_added_later_by_the_user_stays(tmp_path, monkeypatch, file_write_fails):
    path = _photo(tmp_path, "my word")
    with monkeypatch.context() as broken:
        if file_write_fails:
            broken.setattr(xmp, "_write_metadata_embedded", lambda *a, **kw: False)
        assert _tag(path, "heron").embedded is not file_write_fails
    if not file_write_fails:
        _tag(path, "river")
    assert "heron" not in _in_file(path)[0]
    _exiftool(path, "-XMP-dc:Subject+=heron", "-IPTC:Keywords+=heron")
    _tag(path, "lake")
    assert sorted(_all_keywords(path)) == ["heron", "lake", "my word"]
    assert [sorted(words) for words in _in_file(path)] == [["heron", "lake", "my word"]] * 2


@needs_exiftool
def test_keyword_dropped_from_the_sidecar_by_the_app_comes_back_from_the_file(tmp_path):
    path = _photo(tmp_path, "my word")
    _tag(path, "heron")
    # As "fix image metadata" does for a JPEG, with the keywords of the database.
    assert xmp.write_metadata_unified(path, keywords=["heron"])
    assert _all_keywords(path) == ["heron"]
    _tag(path, "river")
    assert _all_keywords(path) == ["my word", "river"]
    assert [sorted(words) for words in _in_file(path)] == [["my word", "river"]] * 2


@needs_exiftool
def test_keyword_dropped_by_the_app_in_other_capitals_stays_in_the_file(tmp_path):
    path = _photo(tmp_path, "Heron")
    _tag(path, "lake")
    assert xmp.write_metadata_unified(path, keywords=["heron"])
    _tag(path, "lake")
    assert xmp.write_metadata_unified(path, keywords=["lake"])
    _tag(path, "river")
    assert "Heron" in _in_file(path)[0] and "Heron" in _all_keywords(path)


def _fix_image_metadata(path, *words):
    """As ScoringRunner.fix_image_metadata does for a RAW, with the keywords of the database."""
    assert xmp.write_metadata_unified(path, keywords=list(words), use_embedded=True)


@needs_exiftool
@pytest.mark.parametrize("tagged_before", [True, False])
def test_keyword_from_a_full_write_can_be_deleted_in_the_sidecar(tmp_path, tagged_before):
    path = _photo(tmp_path)
    if tagged_before:
        _tag(path, "heron")
    _fix_image_metadata(path, "heron", "my word")
    _edit_sidecar(path, "my word")
    for generated in ("river", "lake"):
        _tag(path, generated)
        assert "my word" not in _all_keywords(path) + _in_file(path)[0] + _in_file(path)[1]


@needs_exiftool
@pytest.mark.parametrize("file_write_fails", [False, True])
def test_word_added_by_the_user_after_a_full_write_stays(tmp_path, monkeypatch, file_write_fails):
    path = _photo(tmp_path)
    _tag(path, "heron")
    if file_write_fails:
        with monkeypatch.context() as broken:
            broken.setattr(xmp, "_write_metadata_embedded", lambda *a, **kw: False)
            _tag(path, "river")
    _fix_image_metadata(path, "river")
    assert _in_file(path) == (["river"], ["river"])
    _exiftool(path, "-XMP-dc:Subject+=heron", "-IPTC:Keywords+=heron")
    _tag(path, "lake")
    assert "heron" in _all_keywords(path)
    assert all("heron" in words for words in _in_file(path))


def test_generated_word_added_to_the_sidecar_after_a_full_write_stays(tmp_path):
    path = str(tmp_path / "bird.jpg")
    assert xmp.write_metadata_unified(path, keywords=["heron", "lake"], automatic=True)
    side = Path(xmp.get_xmp_path(path))
    side.write_text(side.read_text("utf-8").replace("<rdf:li>lake</rdf:li>", ""), "utf-8")
    assert xmp.write_metadata_unified(path, keywords=["river"])
    side.write_text(side.read_text("utf-8").replace("<rdf:li>river</rdf:li>", "<rdf:li>heron</rdf:li>"), "utf-8")
    assert xmp.write_metadata_unified(path, keywords=["sky", "lake"], automatic=True)
    assert _all_keywords(path) == ["heron", "sky"]  # and "lake", deleted by the user, stays deleted


@needs_exiftool
@pytest.mark.parametrize("name", ["keywords", "suppressed"])
def test_changed_capitals_stay_with_a_marker_of_an_earlier_version(tmp_path, name):
    path = _photo(tmp_path, "Heron")
    side = Path(xmp.get_xmp_path(path))
    assert xmp.write_metadata_unified(path, keywords=["heron"] if name == "keywords" else ["lake"])
    tree = xmp.ET.parse(side)
    xmp._put_ownership(xmp._get_keyword_description(tree.getroot()), {"version": 1, name: ["heron"]})
    tree.write(side)
    _tag(path, "river")
    assert "Heron" in _all_keywords(path)
    assert [sorted(words) for words in _in_file(path)] == [sorted(_all_keywords(path))] * 2


@needs_exiftool
@pytest.mark.parametrize("word", ["heron.", "heron?", "Heron"])
@pytest.mark.parametrize("tag", ["XMP-dc:Subject", "IPTC:Keywords"])
def test_keyword_that_resembles_a_generated_one_stays(tmp_path, word, tag):
    path = _photo(tmp_path)
    _tag(path, "heron")
    _exiftool(path, "-XMP-dc:Subject-=heron", "-IPTC:Keywords-=heron", f"-{tag}+={word}")
    for generated in ("river", "lake"):
        _tag(path, generated)
        assert _all_keywords(path) == [word, generated]
        assert [sorted(words) for words in _in_file(path)] == [sorted([word, generated])] * 2


@needs_exiftool
def test_utf8_iptc_without_a_declared_character_set(tmp_path):
    path = _photo(tmp_path)
    words = ["café", "сэр Áэ"]
    args = [f"-{tag}+={w}" for w in words for tag in ("XMP-dc:Subject", "IPTC:Keywords")]
    _exiftool(path, "-charset", "iptc=utf8", "-IPTC:CodedCharacterSet=", *args)
    before = _in_file(path)
    assert "cafÃ©" in before[1]  # how exiftool reads it
    for generated in ("heron", "river"):
        _tag(path, generated)
        assert _all_keywords(path) == words + [generated]
        assert _in_file(path) == (before[0] + [generated], before[1] + [generated])


@needs_exiftool
def test_png_with_xmp_after_the_image_data(tmp_path):
    path = Path(_photo(tmp_path, name="bird.png"))
    _exiftool(path, "-XMP-dc:Subject+=my word")
    data, pos, chunks = path.read_bytes(), 8, []
    while pos < len(data):
        end = pos + 12 + int.from_bytes(data[pos : pos + 4], "big")
        chunks.append(data[pos:end])
        pos = end
    text = [c for c in chunks if c[4:8] == b"iTXt"]
    others = [c for c in chunks if c[4:8] != b"iTXt"]
    assert text
    path.write_bytes(data[:8] + b"".join(others[:-1] + text + others[-1:]))
    _tag(str(path), "heron")
    assert _all_keywords(str(path)) == ["my word", "heron"]
