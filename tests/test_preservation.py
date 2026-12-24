import os
from pathlib import Path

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
