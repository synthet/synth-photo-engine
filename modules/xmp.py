"""
XMP Sidecar Module for Lightroom Cloud Integration

Non-destructive XMP sidecar file handler that writes star ratings and color labels
to .xmp sidecar files, which Lightroom Cloud can read when syncing.

This module NEVER modifies original RAW/JPEG files.
"""

import json
import logging
import os
import re
import stat
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree as ET

from modules import utils

logger = logging.getLogger(__name__)

# XMP Namespaces
NAMESPACES = {
    'x': 'adobe:ns:meta/',
    'rdf': 'http://www.w3.org/1999/02/22-rdf-syntax-ns#',
    'xmp': 'http://ns.adobe.com/xap/1.0/',
    'xmpMM': 'http://ns.adobe.com/xap/1.0/mm/',
    'dc': 'http://purl.org/dc/elements/1.1/',
    'photoshop': 'http://ns.adobe.com/photoshop/1.0/',
    'xmpDM': 'http://ns.adobe.com/xmp/1.0/DynamicMedia/',
    'MicrosoftPhoto': 'http://ns.microsoft.com/photo/1.0/',
    'iptcCore': 'http://iptc.org/std/Iptc4xmpCore/1.0/',
}

# Register namespaces for clean XML output
for prefix, uri in NAMESPACES.items():
    ET.register_namespace(prefix, uri)

_XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'


def _set_iptc_lang_alt_element(desc, local_name: str, text: str | None) -> None:
    """Write iptcCore AltTextAccessibility / ExtDescrAccessibility as rdf:Alt."""
    if not text or not str(text).strip():
        return
    iptc_ns = NAMESPACES['iptcCore']
    tag = f'{{{iptc_ns}}}{local_name}'
    existing = desc.find(f'.//{{{iptc_ns}}}{local_name}')
    if existing is not None:
        desc.remove(existing)
    elem = ET.SubElement(desc, tag)
    alt = ET.SubElement(elem, f'{{{NAMESPACES["rdf"]}}}Alt')
    li = ET.SubElement(alt, f'{{{NAMESPACES["rdf"]}}}li')
    li.set(_XML_LANG, 'x-default')
    li.text = str(text).strip()


def _read_iptc_lang_alt_element(desc, local_name: str) -> str | None:
    """Read x-default rdf:li from iptcCore accessibility Alt elements."""
    iptc_ns = NAMESPACES['iptcCore']
    elem = desc.find(f'.//{{{iptc_ns}}}{local_name}')
    if elem is None:
        return None
    li = elem.find('.//rdf:li', NAMESPACES) or elem.find(
        './/{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li'
    )
    if li is not None and li.text:
        return li.text.strip()
    return None


def get_xmp_path(image_path: str) -> str:
    """
    Returns the XMP sidecar path for an image.
    For 'IMG_001.NEF' -> 'IMG_001.xmp'
    
    Handles path conversion for WSL: database stores Windows paths,
    but we need local (WSL) paths for file operations.
    """
    # Convert to local path (WSL or Windows depending on platform)
    local_path = utils.convert_path_to_local(image_path)
    p = Path(local_path)
    return str(p.with_suffix('.xmp'))


def xmp_exists(image_path: str) -> bool:
    """Check if XMP sidecar exists for the image."""
    return os.path.exists(get_xmp_path(image_path))


def write_image_unique_id(image_path: str, image_uuid: str) -> bool:
    """
    Write ImageUniqueID to XMP sidecar.
    
    Args:
        image_path: Path to the image file
        image_uuid: UUID string to identify the image
        
    Returns:
        True if successful
    """
    if not image_uuid:
        return False
    
    try:
        root, xmp_path = _get_or_create_xmp(image_path)
        desc = _get_description(root)
        
        # Write xmp:ImageUniqueID
        desc.set(f'{{{NAMESPACES["xmp"]}}}ImageUniqueID', image_uuid)
        
        # Add modification timestamp
        desc.set(f'{{{NAMESPACES["xmp"]}}}ModifyDate', datetime.now().isoformat())
        
        # Write file
        tree = ET.ElementTree(root)
        _publish_xmp(tree, xmp_path)
        
        logger.debug(f"Wrote ImageUniqueID {image_uuid} to {xmp_path}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to write ImageUniqueID to XMP for {image_path}: {e}")
        return False


def write_burst_uuid(image_path: str, burst_uuid: str) -> bool:
    """
    Write BurstUUID/StackId to XMP sidecar.
    
    Uses MicrosoftPhoto:StackId for compatibility with Windows Photos
    and also writes a custom xmp:BurstUUID attribute.
    
    Args:
        image_path: Path to the image file
        burst_uuid: UUID string to identify the burst/stack
        
    Returns:
        True if successful
    """
    if not burst_uuid:
        logger.warning("Empty burst_uuid provided")
        return False
    
    try:
        root, xmp_path = _get_or_create_xmp(image_path)
        desc = _get_description(root)
        
        # Write MicrosoftPhoto:StackId (Windows Photos compatible)
        desc.set(f'{{{NAMESPACES["MicrosoftPhoto"]}}}StackId', burst_uuid)
        
        # Also write custom xmp:BurstUUID for our own use
        desc.set(f'{{{NAMESPACES["xmp"]}}}BurstUUID', burst_uuid)
        
        # Add modification timestamp
        desc.set(f'{{{NAMESPACES["xmp"]}}}ModifyDate', datetime.now().isoformat())
        
        # Write file
        tree = ET.ElementTree(root)
        _publish_xmp(tree, xmp_path)
        
        logger.debug(f"Wrote BurstUUID {burst_uuid} to {xmp_path}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to write BurstUUID to {image_path}: {e}")
        return False


def read_burst_uuid_from_xmp(image_path: str) -> str | None:
    """
    Read BurstUUID/StackId from XMP sidecar.
    
    Returns:
        BurstUUID string if present, None otherwise
    """
    xmp_path = get_xmp_path(image_path)
    
    if not os.path.exists(xmp_path):
        return None
    
    try:
        tree = ET.parse(xmp_path)
        root = tree.getroot()
        
        desc = root.find('.//rdf:Description', NAMESPACES)
        if desc is None:
            return None
        
        # Try xmp:BurstUUID first (our custom attribute)
        burst_uuid = desc.get(f'{{{NAMESPACES["xmp"]}}}BurstUUID')
        if burst_uuid:
            return burst_uuid
        
        # Try MicrosoftPhoto:StackId
        stack_id = desc.get(f'{{{NAMESPACES["MicrosoftPhoto"]}}}StackId')
        if stack_id:
            return stack_id
        
        return None
        
    except Exception as e:
        logger.warning(f"Failed to read BurstUUID from {xmp_path}: {e}")
        return None


def read_xmp(image_path: str) -> dict:
    """
    Read existing XMP sidecar data.
    Returns dict with 'rating', 'label', 'picked' keys.
    """
    xmp_path = get_xmp_path(image_path)
    result = {'rating': None, 'label': None, 'picked': None}
    
    if not os.path.exists(xmp_path):
        return result
    
    try:
        tree = ET.parse(xmp_path)
        root = tree.getroot()
        
        # Find the Description element
        desc = root.find('.//rdf:Description', NAMESPACES)
        if desc is None:
            return result
        
        # Read rating
        rating = desc.get(f'{{{NAMESPACES["xmp"]}}}Rating')
        if rating:
            result['rating'] = int(rating)
        
        # Read label (color)
        label = desc.get(f'{{{NAMESPACES["xmp"]}}}Label')
        if label:
            result['label'] = label
            
        # Read pick flag (crs:Picked or xmp custom)
        picked = desc.get(f'{{{NAMESPACES["xmp"]}}}Picked')
        if picked:
            result['picked'] = picked.lower() == 'true'
            
    except Exception as e:
        logger.warning(f"Failed to read XMP {xmp_path}: {e}")
    
    return result


def _create_xmp_template() -> ET.Element:
    """Create a minimal XMP document structure."""
    # Root xmpmeta element
    root = ET.Element(f'{{{NAMESPACES["x"]}}}xmpmeta')
    root.set('x:xmptk', 'Vexlum Scoring')
    
    # RDF wrapper
    rdf = ET.SubElement(root, f'{{{NAMESPACES["rdf"]}}}RDF')
    
    # Description element (where all metadata goes)
    desc = ET.SubElement(rdf, f'{{{NAMESPACES["rdf"]}}}Description')
    desc.set(f'{{{NAMESPACES["rdf"]}}}about', '')
    
    return root


_OWNER = "{urn:synthet:synth-photo:metadata:1}Generated"
# Marker field: the keywords the photo file itself held after this app's last write, by file type.
_IN_FILE = "in_file"
# ... and the altered copies of keywords (cut, "?????") that IPTC in each file type holds.
_COPIES = "iptc_copies"

# exiftool warnings after which its list of keywords can be wrong. It still exits with 0.
_DAMAGED = re.compile(
    r"XMP format error|XMP character encoding error|Invalid XMP$|Missing xpacket end|Bad IPTC data|Ignored non-standard"
)

# Control characters that XML, and so a sidecar, can't hold.
_NOT_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

# Waits between attempts to replace a sidecar that another program has open.
_REPLACE_WAITS = (0.05, 0.1, 0.2, 0.4, 0.8)


def _replace_sidecar(temp, path, before):
    """Move temp over path. Windows refuses while another program has the sidecar open."""
    for wait in _REPLACE_WAITS:
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            time.sleep(wait)
        # Don't overwrite what the other program saved in the meantime.
        now = path.stat() if path.exists() else None
        if (now and (now.st_mtime_ns, now.st_size)) != (before and (before.st_mtime_ns, before.st_size)):
            raise OSError(f"Sidecar changed while waiting to write it: {path}")
    os.replace(temp, path)


def _publish_xmp(tree, path):
    path = Path(path)
    before = path.stat() if path.exists() else None
    mode = before.st_mode if before else None
    if mode is not None and not os.access(path, os.W_OK):
        raise PermissionError(f"Sidecar is read-only: {path}")
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tree.write(temp, encoding="utf-8", xml_declaration=True)
        ET.parse(temp)
        with open(temp, "rb+") as written:
            os.fsync(written.fileno())
        if mode is not None:
            os.chmod(temp, stat.S_IMODE(mode))
        _replace_sidecar(temp, path, before)
    finally:
        temp.unlink(missing_ok=True)


def _key(text):
    return unicodedata.normalize("NFC", text.strip()).casefold()


def _top_descriptions(root):
    """The descriptions of the photo; nested ones belong to other properties, such as a camera look."""
    rdf = _get_rdf(root)
    return rdf.findall('rdf:Description', NAMESPACES) if rdf is not None else []


def _markers(desc):
    """Ownership markers of a description. exiftool turns the attribute into an element."""
    found = [desc.get(_OWNER)] if _OWNER in desc.attrib else []
    return found + [element.text or "" for element in desc.findall(_OWNER)]


def _join_in_file(state, copy):
    if not isinstance(copy, dict) or not all(
        isinstance(words, list) and all(isinstance(w, str) for w in words) for words in copy.values()
    ):
        raise ValueError("Invalid keyword ownership")
    return {kind: sorted({*state.get(kind, []), *copy.get(kind, [])}) for kind in {*state, *copy}}


def _take_ownership(root):
    """Remove every ownership marker from the sidecar and return them as one state."""
    descriptions = _top_descriptions(root)
    state = {"version": 1}
    for text in [text for desc in descriptions for text in _markers(desc)]:
        copy = json.loads(text)
        if not isinstance(copy, dict) or copy.get("version", 1) != 1:
            raise ValueError("Unknown metadata ownership format")
        for name in ("keywords", "suppressed"):
            values = copy.pop(name, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError("Invalid keyword ownership")
            copy[name] = list(dict.fromkeys(state.get(name, []) + values))
        for name in {_IN_FILE, _COPIES} & set(copy):
            copy[name] = _join_in_file(state.get(name, {}), copy[name])
        state.update(copy)
    for desc in descriptions:
        desc.attrib.pop(_OWNER, None)
        for element in desc.findall(_OWNER):
            desc.remove(element)
    return state


def _file_kind(image_path):
    """A RAW and a JPEG with the same name share a sidecar, but not their own keywords."""
    return Path(image_path).suffix.lower().lstrip(".")


def _exact(text):
    return unicodedata.normalize("NFC", text.strip())


def _keys(words):
    return {_key(w) for w in words}


class _InFile(NamedTuple):
    subjects: list[str]
    iptc: list[str]
    encoding: str = "cp1252"  # how the file stores IPTC text


def _fits_iptc(word, encoding="cp1252"):
    """Whether IPTC can hold the word unchanged."""
    try:
        word.encode(encoding)
    except UnicodeEncodeError:
        return False
    return len(word.encode()) <= 64


def _altered_copy(entry, words):
    """Whether an IPTC entry may be what is left of one of ``words``: cut, or in the wrong character set.

    This is a guess. It may only leave an entry alone, never delete one.
    """
    def plain(text):
        return unicodedata.normalize("NFD", text.strip().casefold())

    def as_latin(data):
        return "".join(bytes([b]).decode("cp1252", "ignore") or chr(b) for b in data)

    # exiftool shows up to three marks for a character that was cut.
    entry_plain, start = plain(entry), plain(re.sub(r"[.?]{1,3}$", "", entry.strip()))
    cut = len(entry.encode()) > 60  # 64 bytes, less if it was cut between two characters
    for word in words:
        for form in {word, unicodedata.normalize("NFC", word), unicodedata.normalize("NFD", word)}:
            copies = [
                *(form.encode(charset, "replace").decode(charset) for charset in ("cp1252", "ascii")),
                # Text in another character set that the file doesn't declare is read as Latin.
                *(as_latin(form.encode(charset, "replace")) for charset in ("utf-8", "cp1250", "cp1251", "mac_roman")),
            ]
            if entry_plain != plain(form) and (
                entry_plain in map(plain, copies) or (cut and any(plain(c).startswith(start) for c in [form, *copies]))
            ):
                return True
    return False


def _read_in_file_keywords(image_path):
    """Return the keywords inside the photo file, or None if they can't be read."""
    import subprocess

    from modules.exif_extractor import get_exiftool_timeout_seconds

    # -a -G4 lists every warning, not only the first.
    cmd = ["exiftool", "-j", "-a", "-G4", "-fast", "-FileType", "-Error", "-Warning"]
    cmd += ["-XMP-dc:Subject", "-IPTC:Keywords", "-IPTC:CodedCharacterSet"]
    found = {}
    try:
        result = subprocess.run(
            cmd + [utils.convert_path_to_local(image_path)],
            capture_output=True,
            encoding="utf-8",
            check=False,
            timeout=get_exiftool_timeout_seconds(write=False),
        )
        # Keywords such as 2023 or 1e5 arrive as JSON numbers; keep their spelling.
        for name, value in json.loads(result.stdout, parse_int=str, parse_float=str)[0].items():
            values = value if isinstance(value, list) else [value]
            words = [str(v).lower() if isinstance(v, bool) else str(v) for v in values]
            found.setdefault(name.rpartition(":")[2], []).extend(words)
        damage = [w for w in found.get("Warning", []) if _DAMAGED.search(w)] + found.get("Error", [])
        if any(_NOT_XML.search(w) for w in found.get("Subject", []) + found.get("Keywords", [])):
            damage.append("a keyword has control characters")
        # exiftool succeeds on a file it doesn't recognise, and then reports no keywords.
        if result.returncode or damage or "FileType" not in found:
            raise ValueError("; ".join(damage) or "not a readable photo")
    except (OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError, AttributeError) as e:
        logger.warning("Could not read the keywords inside %s: %s", image_path, e)
        return None
    charsets = set(found.get("CodedCharacterSet", []))
    encoding = "utf-8" if charsets == {"UTF8"} else "ascii" if charsets else "cp1252"
    return _InFile(*(list(dict.fromkeys(found.get(name, []))) for name in ("Subject", "Keywords")), encoding)


def _put_ownership(desc, state):
    desc.set(_OWNER, json.dumps(state, ensure_ascii=False, separators=(",", ":")))


def _merge_in_file(state, kept, in_file, file_kind):
    """Add the in-file keywords that this app didn't write to ``kept``, and return the ones it did.

    If in doubt, a keyword belongs to its author.
    """
    record = state.get(_IN_FILE)
    if record is None:
        # Sidecars of earlier versions don't say what went into the file.
        ours = [*state.get("keywords", []), *state.get("suppressed", [])]
    else:
        ours = record.get(file_kind, [])
    if in_file is None:
        return ours
    # Compare the spelling: the user may have changed only the capitals of a generated keyword.
    written = {_exact(w) for w in ours}
    others = [w for w in in_file.subjects if _key(w) and _exact(w) not in written]
    entries = [w for w in in_file.iptc if _key(w) and _exact(w) not in written]
    # An altered copy isn't a keyword of its own. Remember it: later its original may be gone.
    words = [*in_file.subjects, *kept, *ours, *state.get("keywords", []), *state.get("suppressed", [])]
    copies = state.get(_COPIES, {}).get(file_kind, [])
    copies = [w for w in entries if w in copies or not w.strip("? ") or _altered_copy(w, words)]
    if copies or _COPIES in state:
        state[_COPIES] = {**state.get(_COPIES, {}), file_kind: copies}
    known = _keys(kept)
    for word in [*others, *(w for w in entries if w not in copies)]:
        if _key(word) not in known:
            known.add(_key(word))
            kept.append(word.strip())
    return [w for w in {*in_file.subjects, *in_file.iptc} if _exact(w) in written]


def _merge_generated(root, desc, keywords, file_kind=None, in_file=None):
    """Merge generated keywords into desc; keywords written by anyone else are kept.

    Return the merged keywords and the in-file keywords that the marker lists for this file.
    ``file_kind`` is set if the keywords also go into the photo file. ``in_file`` holds the
    keywords found there, or None if they can't be read.
    """
    # A pre-existing keyword belongs to its author, even on a spelling match.
    state = _take_ownership(root)
    ours = []
    if keywords is not None:
        subject = desc.find("dc:subject", NAMESPACES)
        current = [el.text or "" for el in desc.findall("dc:subject//rdf:li", NAMESPACES)]
        owned = state.get("keywords", [])
        removed = set(state.get("suppressed", []))
        removed.update(_key(v) for v in owned if _key(v) not in {_key(w) for w in current})
        removed.difference_update(_key(v) for v in current)
        kept = [v for v in current if v not in owned]
        if file_kind is not None:
            ours = _merge_in_file(state, kept, in_file, file_kind)
        known = {_key(v) for v in kept}
        removed -= known
        state["suppressed"] = sorted(removed)
        added = []
        for word in keywords:
            if word.strip() and _key(word) not in known and _key(word) not in removed:
                known.add(_key(word))
                added.append(word.strip())
        state["keywords"] = added
        keywords = kept + added
        if file_kind is not None:
            # Both the old and the new keywords, until _record_in_file knows how the write went.
            record = [*ours, *_after_edit(in_file, keywords)] if in_file else ours
            state[_IN_FILE] = {**state.get(_IN_FILE, {}), file_kind: sorted({w.strip() for w in record})}
        if not keywords and subject is not None:
            desc.remove(subject)

    _put_ownership(desc, state)
    return keywords, ours


def _forget_replaced(root, desc, keywords):
    """A write replaces the whole list in the sidecar: that isn't the user deleting the other keywords.

    Without this, the next run would also remove them from the photo file, and would take a dropped
    generated keyword that the user adds again for its own.
    """
    try:
        state = _take_ownership(root)
    except ValueError:
        return  # an unknown marker stays as it is
    if len(state) == 1:
        return
    current = [el.text or "" for el in desc.findall("dc:subject//rdf:li", NAMESPACES)]
    owned = state.get("keywords", [])
    gone = _keys(w for w in current if w not in owned) - _keys(keywords)
    # Generated keywords that this write drops, or that the user deleted before, aren't generated again.
    dropped = _keys(owned) - (_keys(current) & _keys(keywords))
    state["suppressed"] = sorted({*state.get("suppressed", []), *dropped})
    state["keywords"] = [k.strip() for k in keywords if _exact(k) in map(_exact, owned)]
    if _IN_FILE in state:
        state[_IN_FILE] = {kind: [w for w in words if _key(w) not in gone] for kind, words in state[_IN_FILE].items()}
    _put_ownership(desc, state)


def _record_in_file(image_path, in_file, replaced=False):
    """Limit the sidecar's record of the photo file to the keywords that are in it now.

    If the write ``replaced`` the whole list in the file, they are also the new record.
    """
    root, xmp_path = _get_or_create_xmp(image_path)
    desc = _get_keyword_description(root)
    state = _take_ownership(root)
    kind = _file_kind(image_path)
    present = {_exact(w) for w in in_file}
    recorded = state.get(_IN_FILE, {}).get(kind, [])
    left = sorted({w.strip() for w in in_file}) if replaced else [w for w in recorded if _exact(w) in present]
    copies = state.get(_COPIES, {})
    if replaced and kind in copies:
        copies = {**copies, kind: []}
    if left != recorded or copies != state.get(_COPIES, {}):
        state[_IN_FILE] = {**state.get(_IN_FILE, {}), kind: left}
        if copies:
            state[_COPIES] = copies
        _put_ownership(desc, state)
        _publish_xmp(ET.ElementTree(root), xmp_path)


def _after_edit(in_file, keywords):
    """The keywords in the photo file once ``_in_file_keyword_edits`` are applied."""
    wanted = _keys(keywords)
    return [*keywords, *(w for w in [*in_file.subjects, *in_file.iptc] if _key(w) in wanted)]


def _in_file_keyword_edits(in_file, keywords, ours):
    """exiftool arguments that turn the in-file keywords into ``keywords`` without rewriting the others.

    IPTC gets only words that it can hold unchanged, and loses only entries that the marker lists (``ours``):
    generated ones, and the user's own that they deleted from the sidecar.
    """
    subjects, iptc, encoding = in_file
    wanted = _keys(keywords)
    keywords = list({_key(w): w for w in keywords}.values())
    args = [f"-XMP-dc:Subject-={w}" for w in subjects if _key(w) not in wanted]
    args += [f"-XMP-dc:Subject+={w}" for w in keywords if _key(w) not in _keys(subjects)]
    args += [f"-IPTC:Keywords-={w}" for w in iptc if w in ours and _key(w) not in wanted]
    args += [
        f"-IPTC:Keywords+={w}"
        for w in keywords
        if _fits_iptc(w, encoding) and _key(w) not in _keys(iptc) and not any(_altered_copy(e, [w]) for e in iptc)
    ]
    return args


def _get_rdf(root: ET.Element) -> ET.Element | None:
    tag = f'{{{NAMESPACES["rdf"]}}}RDF'
    return root if root.tag == tag else root.find(f'.//{tag}')


def _get_or_create_xmp(image_path: str) -> tuple[ET.Element, Path]:
    """
    Get existing XMP tree or create new one.
    Returns (root_element, xmp_path).
    """
    xmp_path = Path(get_xmp_path(image_path))
    
    if xmp_path.is_symlink():
        raise ValueError("Refusing a linked sidecar")
    # An empty file, such as one left by an interrupted write, holds nothing to keep.
    if xmp_path.exists() and xmp_path.stat().st_size:
        root = ET.parse(xmp_path).getroot()
        if _get_rdf(root) is None:
            raise ValueError("Unsupported sidecar structure")
        return root, xmp_path
    
    return _create_xmp_template(), xmp_path


def _get_description(root: ET.Element) -> ET.Element:
    """Get or create the rdf:Description element."""
    desc = root.find('.//rdf:Description', NAMESPACES)
    if desc is None:
        rdf = root.find('.//rdf:RDF', NAMESPACES)
        if rdf is None:
            rdf = ET.SubElement(root, f'{{{NAMESPACES["rdf"]}}}RDF')
        desc = ET.SubElement(rdf, f'{{{NAMESPACES["rdf"]}}}Description')
        desc.set(f'{{{NAMESPACES["rdf"]}}}about', '')
    return desc


def _get_keyword_description(root: ET.Element) -> ET.Element:
    """Get the description that holds the keywords; a sidecar can have several."""
    found = _top_descriptions(root)
    for desc in found:
        if desc.find('dc:subject', NAMESPACES) is not None:
            return desc
    for desc in found:
        if _markers(desc):
            return desc
    return _get_description(root)


def write_rating(image_path: str, rating: int) -> bool:
    """
    Write star rating (0-5) to XMP sidecar.
    Creates sidecar if it doesn't exist.
    """
    if not 0 <= rating <= 5:
        logger.error(f"Invalid rating {rating}, must be 0-5")
        return False
    
    try:
        root, xmp_path = _get_or_create_xmp(image_path)
        desc = _get_description(root)
        
        # Set rating attribute
        desc.set(f'{{{NAMESPACES["xmp"]}}}Rating', str(rating))
        
        # Write file
        tree = ET.ElementTree(root)
        _publish_xmp(tree, xmp_path)
        
        logger.info(f"Wrote rating {rating} to {xmp_path}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to write rating to {image_path}: {e}")
        return False


def write_label(image_path: str, label: str) -> bool:
    """
    Write color label to XMP sidecar.
    Valid labels: Red, Yellow, Green, Blue, Purple, None
    """
    valid_labels = ['Red', 'Yellow', 'Green', 'Blue', 'Purple', 'None', '']
    if label not in valid_labels:
        logger.error(f"Invalid label '{label}', must be one of {valid_labels}")
        return False
    
    try:
        root, xmp_path = _get_or_create_xmp(image_path)
        desc = _get_description(root)
        
        # Set or remove label
        if label and label != 'None':
            desc.set(f'{{{NAMESPACES["xmp"]}}}Label', label)
        else:
            # Remove label attribute if exists
            key = f'{{{NAMESPACES["xmp"]}}}Label'
            if key in desc.attrib:
                del desc.attrib[key]
        
        # Write file
        tree = ET.ElementTree(root)
        _publish_xmp(tree, xmp_path)
        
        logger.info(f"Wrote label '{label}' to {xmp_path}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to write label to {image_path}: {e}")
        return False


def write_pick_reject_flag(image_path: str, pick_status: int) -> bool:
    """
    Write Lightroom-compatible Pick/Reject flag to XMP sidecar.
    
    Args:
        image_path: Path to the image file
        pick_status: 1 = Picked, -1 = Rejected, 0 = Unflagged
    
    Uses xmpDM namespace properties:
        - xmpDM:pick: 1 (picked), -1 (rejected), 0 (unflagged)
        - xmpDM:good: true (picked), false (rejected)
    
    These are the standard Lightroom Classic 13.2+ flag properties.
    """
    if pick_status not in (1, -1, 0):
        logger.error(f"Invalid pick_status {pick_status}, must be 1, -1, or 0")
        return False
    
    try:
        root, xmp_path = _get_or_create_xmp(image_path)
        desc = _get_description(root)
        
        # Write xmpDM:pick (1, -1, or 0)
        desc.set(f'{{{NAMESPACES["xmpDM"]}}}pick', str(pick_status))
        
        # Write xmpDM:good (true/false) - only for picked/rejected, not unflagged
        if pick_status == 1:
            desc.set(f'{{{NAMESPACES["xmpDM"]}}}good', 'true')
        elif pick_status == -1:
            desc.set(f'{{{NAMESPACES["xmpDM"]}}}good', 'false')
        else:
            # Remove good attribute if unflagging
            good_key = f'{{{NAMESPACES["xmpDM"]}}}good'
            if good_key in desc.attrib:
                del desc.attrib[good_key]
        
        # Add modification timestamp
        desc.set(f'{{{NAMESPACES["xmp"]}}}ModifyDate', datetime.now().isoformat())
        
        # Write file
        tree = ET.ElementTree(root)
        _publish_xmp(tree, xmp_path)
        
        status_name = {1: 'Picked', -1: 'Rejected', 0: 'Unflagged'}[pick_status]
        logger.info(f"Wrote pick_status={status_name} to {xmp_path}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to write pick/reject flag to {image_path}: {e}")
        return False


def read_pick_reject_flag(image_path: str) -> int:
    """
    Read Lightroom Pick/Reject flag from XMP sidecar.
    
    Returns:
        1 = Picked, -1 = Rejected, 0 = Unflagged/Not set
    """
    xmp_path = get_xmp_path(image_path)
    
    if not os.path.exists(xmp_path):
        return 0
    
    try:
        tree = ET.parse(xmp_path)
        root = tree.getroot()
        
        desc = root.find('.//rdf:Description', NAMESPACES)
        if desc is None:
            return 0
        
        # Read xmpDM:pick
        pick = desc.get(f'{{{NAMESPACES["xmpDM"]}}}pick')
        if pick:
            return int(pick)
        
        return 0
        
    except Exception as e:
        logger.warning(f"Failed to read pick/reject flag from {xmp_path}: {e}")
        return 0


def read_xmp_full(image_path: str) -> dict:
    """
    Read full XMP sidecar data for IMAGE_XMP cache.
    
    Returns dict with keys: rating, label, pick_status, burst_uuid, stack_id,
    keywords, title, description, alt_text, extended_description,
    create_date, modify_date.
    """
    xmp_path = get_xmp_path(image_path)
    result = {
        'rating': None,
        'label': None,
        'pick_status': 0,
        'burst_uuid': None,
        'stack_id': None,
        'keywords': None,
        'title': None,
        'description': None,
        'alt_text': None,
        'extended_description': None,
        'create_date': None,
        'modify_date': None,
    }
    
    if not os.path.exists(xmp_path):
        return result
    
    try:
        tree = ET.parse(xmp_path)
        root = tree.getroot()
        
        desc = root.find('.//rdf:Description', NAMESPACES)
        if desc is None:
            return result
        
        # Attributes
        rating = desc.get(f'{{{NAMESPACES["xmp"]}}}Rating')
        if rating:
            try:
                result['rating'] = int(rating)
            except ValueError:
                pass
        
        label = desc.get(f'{{{NAMESPACES["xmp"]}}}Label')
        if label:
            result['label'] = label
        
        pick = desc.get(f'{{{NAMESPACES["xmpDM"]}}}pick')
        if pick:
            try:
                result['pick_status'] = int(pick)
            except ValueError:
                pass
        
        burst_uuid = desc.get(f'{{{NAMESPACES["xmp"]}}}BurstUUID')
        if burst_uuid:
            result['burst_uuid'] = burst_uuid
        
        stack_id = desc.get(f'{{{NAMESPACES["MicrosoftPhoto"]}}}StackId')
        if stack_id:
            result['stack_id'] = stack_id
        
        title = desc.get(f'{{{NAMESPACES["xmp"]}}}Title')
        if title:
            result['title'] = title
        
        description = desc.get(f'{{{NAMESPACES["xmp"]}}}Description')
        if description:
            result['description'] = description
        
        create_date = desc.get(f'{{{NAMESPACES["xmp"]}}}CreateDate')
        if create_date:
            result['create_date'] = create_date
        if not result['create_date']:
            ps_created = desc.get(f'{{{NAMESPACES["photoshop"]}}}DateCreated')
            if ps_created:
                result['create_date'] = ps_created

        modify_date = desc.get(f'{{{NAMESPACES["xmp"]}}}ModifyDate')
        if modify_date:
            result['modify_date'] = modify_date
        
        # dc:subject (rdf:Bag with rdf:li)
        dc_ns = NAMESPACES['dc']
        subject = _get_keyword_description(root).find(f'.//{{{dc_ns}}}subject')
        if subject is not None:
            li_elems = subject.findall('.//rdf:li', NAMESPACES)
            if not li_elems:
                li_elems = subject.findall('.//{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li')
            if li_elems:
                result['keywords'] = [li.text.strip() for li in li_elems if li.text and li.text.strip()]
        
        # dc:title / dc:description (rdf:Alt with rdf:li) - fallback if not in attributes
        if not result['title']:
            title_elem = desc.find(f'.//{{{dc_ns}}}title')
            if title_elem is not None:
                li = title_elem.find('.//rdf:li', NAMESPACES) or title_elem.find('.//{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li')
                if li is not None and li.text:
                    result['title'] = li.text.strip()
        
        if not result['description']:
            desc_elem = desc.find(f'.//{{{dc_ns}}}description')
            if desc_elem is not None:
                li = desc_elem.find('.//rdf:li', NAMESPACES) or desc_elem.find('.//{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li')
                if li is not None and li.text:
                    result['description'] = li.text.strip()

        alt_text = _read_iptc_lang_alt_element(desc, 'AltTextAccessibility')
        if alt_text:
            result['alt_text'] = alt_text

        extended = _read_iptc_lang_alt_element(desc, 'ExtDescrAccessibility')
        if extended:
            result['extended_description'] = extended
        
    except Exception as e:
        logger.warning(f"Failed to read XMP full {xmp_path}: {e}")
    
    return result


def extract_and_upsert_xmp(image_path: str, image_id: int) -> bool:
    """
    Read XMP sidecar and upsert into IMAGE_XMP table.
    
    Returns True if XMP sidecar existed and upsert succeeded.
    """
    from modules import db
    
    if not xmp_exists(image_path):
        return False
    data = read_xmp_full(image_path)
    return db.upsert_image_xmp(image_id, data)


def write_culling_results(image_path: str, rating: int = None, label: str = None, 
                          is_picked: bool = None) -> bool:
    """
    Write all culling results to XMP in a single operation.
    Only writes non-None values.
    """
    try:
        root, xmp_path = _get_or_create_xmp(image_path)
        desc = _get_description(root)
        
        if rating is not None and 0 <= rating <= 5:
            desc.set(f'{{{NAMESPACES["xmp"]}}}Rating', str(rating))
        
        if label is not None:
            if label and label != 'None':
                desc.set(f'{{{NAMESPACES["xmp"]}}}Label', label)
        
        if is_picked is not None:
            desc.set(f'{{{NAMESPACES["xmp"]}}}Picked', str(is_picked).lower())
        
        # Add modification timestamp
        desc.set(f'{{{NAMESPACES["xmp"]}}}ModifyDate', 
                datetime.now().isoformat())
        
        # Write file
        tree = ET.ElementTree(root)
        _publish_xmp(tree, xmp_path)
        
        logger.info(f"Wrote culling results to {xmp_path}")
        return True
        
    except Exception as e:
        logger.error(f"Failed to write culling results to {image_path}: {e}")
        return False


def delete_xmp(image_path: str) -> bool:
    """
    Delete XMP sidecar file (if user wants to remove culling decisions).
    """
    xmp_path = get_xmp_path(image_path)
    
    if os.path.exists(xmp_path):
        try:
            os.remove(xmp_path)
            logger.info(f"Deleted XMP sidecar: {xmp_path}")
            return True
        except Exception as e:
            logger.error(f"Failed to delete {xmp_path}: {e}")
            return False
    
    return True  # Nothing to delete


# =============================================================================
# Unified Metadata Write Functions
# =============================================================================

@dataclass(frozen=True)
class MetadataWriteResult:
    sidecar: bool | None
    embedded: bool | None

    @property
    def ok(self):
        return True in (self.sidecar, self.embedded)


def write_metadata_unified(*args, **kwargs) -> bool:
    """Compatibility wrapper: True if at least one requested write succeeded."""
    return write_metadata_result(*args, **kwargs).ok


def write_metadata_result(image_path: str,
                           rating: int = None, 
                           label: str = None,
                           keywords: list = None,
                           title: str = None,
                           description: str = None,
                           alt_text: str = None,
                           extended_description: str = None,
                           is_picked: bool = None,
                           use_sidecar: bool = True,
                           use_embedded: bool = False,
                           automatic: bool = False) -> MetadataWriteResult:
    """
    Unified metadata write function.
    
    Can write to XMP sidecar (non-destructive) and/or embedded EXIF/XMP.
    This provides a single entry point for all metadata operations.
    
    Args:
        image_path: Path to the image file
        rating: Star rating (0-5)
        label: Color label (Red, Yellow, Green, Blue, Purple, None)
        keywords: List of keyword strings
        title: Image title
        description: Image description/caption
        alt_text: IPTC Alt Text Accessibility (CLIP-generated when tagging)
        extended_description: IPTC Extended Description Accessibility
        is_picked: Pick/reject flag for culling
        use_sidecar: Write to .xmp sidecar file (default: True)
        use_embedded: Write to embedded EXIF/XMP in file (default: False)
        automatic: The keywords are generated: replace only generated ones, in the sidecar and the file
    
    Returns:
        Individual write outcomes. None means skipped or unrequested.
    """
    # Validate label against known values
    VALID_LABELS = {'Red', 'Yellow', 'Green', 'Blue', 'Purple', 'None', '', None}
    if label not in VALID_LABELS:
        logger.warning("Invalid label value '%s', ignoring", label)
        label = None

    sidecar = embedded = None
    merge_in_file = automatic and use_embedded and keywords is not None
    in_file = _read_in_file_keywords(image_path) if merge_in_file else None

    # 1. Write to XMP sidecar (preferred for non-destructive workflow)
    if use_sidecar:
        try:
            root, xmp_path = _get_or_create_xmp(image_path)
            desc = _get_description(root)
            
            keyword_desc = _get_keyword_description(root)
            if automatic:
                file_kind = _file_kind(image_path) if merge_in_file else None
                keywords, ours = _merge_generated(root, keyword_desc, keywords, file_kind, in_file)
            elif keywords:
                _forget_replaced(root, keyword_desc, keywords)
            if rating is not None and 0 <= rating <= 5:
                desc.set(f'{{{NAMESPACES["xmp"]}}}Rating', str(rating))
            
            if label is not None:
                if label and label != 'None':
                    desc.set(f'{{{NAMESPACES["xmp"]}}}Label', label)
                else:
                    key = f'{{{NAMESPACES["xmp"]}}}Label'
                    if key in desc.attrib:
                        del desc.attrib[key]
            
            if is_picked is not None:
                desc.set(f'{{{NAMESPACES["xmp"]}}}Picked', str(is_picked).lower())
            
            # Keywords as dc:subject (Dublin Core)
            if keywords:
                # Add dc namespace if needed
                dc_ns = 'http://purl.org/dc/elements/1.1/'
                ET.register_namespace('dc', dc_ns)
                
                # Remove existing subjects
                existing_subject = keyword_desc.find(f'{{{dc_ns}}}subject')
                if existing_subject is not None:
                    keyword_desc.remove(existing_subject)
                
                # Add new subjects as RDF Bag
                subject = ET.SubElement(keyword_desc, f'{{{dc_ns}}}subject')
                bag = ET.SubElement(subject, f'{{{NAMESPACES["rdf"]}}}Bag')
                for kw in keywords:
                    li = ET.SubElement(bag, f'{{{NAMESPACES["rdf"]}}}li')
                    li.text = kw.strip()
            
            if title:
                desc.set(f'{{{NAMESPACES["xmp"]}}}Title', title)
                # Also add dc:title
                dc_ns = 'http://purl.org/dc/elements/1.1/'
                existing_title = desc.find(f'{{{dc_ns}}}title')
                if existing_title is not None:
                    desc.remove(existing_title)
                title_elem = ET.SubElement(desc, f'{{{dc_ns}}}title')
                alt = ET.SubElement(title_elem, f'{{{NAMESPACES["rdf"]}}}Alt')
                li = ET.SubElement(alt, f'{{{NAMESPACES["rdf"]}}}li')
                li.set('{http://www.w3.org/XML/1998/namespace}lang', 'x-default')
                li.text = title
            
            if description:
                desc.set(f'{{{NAMESPACES["xmp"]}}}Description', description)
                # Also add dc:description
                dc_ns = 'http://purl.org/dc/elements/1.1/'
                existing_desc = desc.find(f'{{{dc_ns}}}description')
                if existing_desc is not None:
                    desc.remove(existing_desc)
                desc_elem = ET.SubElement(desc, f'{{{dc_ns}}}description')
                alt = ET.SubElement(desc_elem, f'{{{NAMESPACES["rdf"]}}}Alt')
                li = ET.SubElement(alt, f'{{{NAMESPACES["rdf"]}}}li')
                li.set(_XML_LANG, 'x-default')
                li.text = description

            if alt_text:
                _set_iptc_lang_alt_element(desc, 'AltTextAccessibility', alt_text)

            if extended_description:
                _set_iptc_lang_alt_element(desc, 'ExtDescrAccessibility', extended_description)
            
            # Add modification timestamp
            desc.set(f'{{{NAMESPACES["xmp"]}}}ModifyDate', datetime.now().isoformat())
            
            # Write file
            tree = ET.ElementTree(root)
            _publish_xmp(tree, xmp_path)
            
            logger.info(f"Wrote metadata to XMP sidecar: {xmp_path}")
            sidecar = True
        except Exception as e:
            sidecar = False
            logger.error(f"Failed to write XMP sidecar for {image_path}: {e}")
    
    # 2. Write to embedded EXIF/XMP via exiftool (optional)
    if merge_in_file and in_file is None:
        # With damaged XMP, exiftool drops the keywords even if it writes only a title.
        logger.warning("Left %s unchanged", image_path)
        embedded = False
    elif use_embedded:
        # Without the merged list and its record in the sidecar, the file keeps its keywords.
        skip_keywords = merge_in_file and not sidecar
        if skip_keywords:
            logger.warning("Left the keywords inside %s unchanged", image_path)
            keywords = None
        try:
            embedded_success = _write_metadata_embedded(
                image_path,
                rating,
                label,
                keywords,
                title,
                description,
                alt_text=alt_text,
                extended_description=extended_description,
                keyword_edits=(
                    _in_file_keyword_edits(in_file, keywords, ours) if merge_in_file and not skip_keywords else None
                ),
            )
            embedded = bool(embedded_success) and not skip_keywords
        except Exception as e:
            embedded = False
            logger.error(f"Failed to write embedded metadata for {image_path}: {e}")
        try:
            if merge_in_file and not skip_keywords:
                _record_in_file(image_path, _after_edit(in_file, keywords) if embedded else [*in_file.subjects, *in_file.iptc])
            elif embedded and sidecar and keywords and not automatic:
                _record_in_file(image_path, keywords, replaced=True)
        except Exception as e:
            logger.warning("Could not update the keyword record in the sidecar of %s: %s", image_path, e)
    return MetadataWriteResult(sidecar, embedded)


def _write_metadata_embedded(image_path: str, 
                              rating: int = None, 
                              label: str = None,
                              keywords: list = None,
                              title: str = None,
                              description: str = None,
                              alt_text: str = None,
                              extended_description: str = None,
                              keyword_edits: list[str] | None = None) -> bool:
    """
    Write metadata to embedded EXIF/IPTC/XMP using exiftool.
    This modifies the original file. ``keyword_edits`` are exiftool arguments that add and remove
    single keywords. Without them, ``keywords`` replaces the whole list.
    """
    import subprocess
    
    # Convert to local path
    local_path = utils.convert_path_to_local(image_path)
    
    if not os.path.exists(local_path):
        logger.error(f"File not found: {local_path}")
        return False
    
    cmd = ['exiftool', '-overwrite_original']
    base_length = len(cmd)
    
    # Build command arguments
    if rating is not None and 0 <= rating <= 5:
        cmd.append(f'-Rating={rating}')
        cmd.append(f'-XMP:Rating={rating}')
    
    if label:
        cmd.append(f'-Label={label}')
        cmd.append(f'-XMP:Label={label}')
    
    if keyword_edits is not None:
        cmd.extend(keyword_edits)
    elif keywords:
        for word in keywords:
            cmd.extend([f"-Keywords={word}"] * _fits_iptc(word) + [f"-XMP:Subject={word}"])
        if not any(map(_fits_iptc, keywords)):
            cmd.append("-Keywords=")
    
    if title:
        cmd.append(f'-Title={title}')
        cmd.append(f'-XMP:Title={title}')
        cmd.append(f'-XPTitle={title}')
    
    if description:
        cmd.append(f'-Description={description}')
        cmd.append(f'-ImageDescription={description}')
        cmd.append(f'-XMP:Description={description}')
        cmd.append(f'-XPComment={description}')
        cmd.append(f'-IPTC:Caption-Abstract={description}')

    if alt_text:
        cmd.append(f'-XMP-iptcCore:AltTextAccessibility={alt_text}')

    if extended_description:
        cmd.append(f'-XMP-iptcCore:ExtDescrAccessibility={extended_description}')
    
    # Only run if we have something to write
    if len(cmd) == base_length:
        logger.debug("No metadata to write")
        return True
    
    cmd.append(local_path)
    
    try:
        from modules.exif_extractor import get_exiftool_timeout_seconds

        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=get_exiftool_timeout_seconds(write=True)
        )
        if result.returncode == 0:
            logger.info(f"Wrote embedded metadata to {local_path}")
            return True
        else:
            logger.warning(f"exiftool failed: {result.stderr}")
            return False
    except subprocess.TimeoutExpired:
        logger.error(f"exiftool timeout for {local_path}")
        return False
    except FileNotFoundError:
        logger.error("exiftool not found in PATH")
        return False
    except Exception as e:
        logger.error(f"Embedded metadata write failed: {e}")
        return False


def write_gps_and_location_to_files(
    image_path: str,
    lat: float,
    lon: float,
    *,
    city: str | None = None,
    state: str | None = None,
    country: str | None = None,
    location_label: str | None = None,
    write_embedded: bool = True,
    write_sidecar: bool = True,
) -> bool:
    """
    Write GPS and optional IPTC-style location tags using exiftool.
    Skips sidecar if the .xmp file does not exist (does not create it).
    """
    import subprocess

    from modules.exif_extractor import get_exiftool_path, get_exiftool_timeout_seconds

    exiftool = get_exiftool_path()
    if not exiftool:
        logger.error("exiftool not found in PATH for GPS/location write")
        return False

    local_path = utils.convert_path_to_local(image_path)
    if not local_path or not os.path.exists(local_path):
        logger.error("File not found for GPS/location write: %s", image_path)
        return False

    def _args_for_target(target: str) -> list:
        cmd = [exiftool, "-overwrite_original", "-P", "-m"]
        gps_lat = abs(float(lat))
        gps_lat_ref = "N" if float(lat) >= 0 else "S"
        gps_lon = abs(float(lon))
        gps_lon_ref = "E" if float(lon) >= 0 else "W"
        cmd.append(f"-GPS:GPSLatitude={gps_lat}")
        cmd.append(f"-GPS:GPSLatitudeRef={gps_lat_ref}")
        cmd.append(f"-GPS:GPSLongitude={gps_lon}")
        cmd.append(f"-GPS:GPSLongitudeRef={gps_lon_ref}")
        if city:
            cmd.append(f"-City={city}")
        if state:
            cmd.append(f"-State={state}")
        if country:
            cmd.append(f"-Country={country}")
        if location_label:
            cmd.append(f"-Location={location_label}")
        cmd.append(target)
        return cmd

    success = False
    timeout = get_exiftool_timeout_seconds(write=True)
    if write_embedded:
        try:
            result = subprocess.run(
                _args_for_target(local_path),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if result.returncode == 0:
                success = True
                logger.info("Wrote GPS/location to embedded metadata: %s", local_path)
            else:
                logger.warning("exiftool embedded GPS/location: %s", result.stderr)
        except subprocess.TimeoutExpired:
            logger.error("exiftool timeout writing GPS to %s", local_path)
        except Exception as e:
            logger.error("exiftool embedded GPS/location failed: %s", e)
    if write_sidecar:
        xmp_path = get_xmp_path(image_path)
        if os.path.exists(xmp_path):
            try:
                result = subprocess.run(
                    _args_for_target(xmp_path),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                )
                if result.returncode == 0:
                    success = True
                    logger.info("Wrote GPS/location to XMP sidecar: %s", xmp_path)
                else:
                    logger.warning("exiftool XMP GPS/location: %s", result.stderr)
            except subprocess.TimeoutExpired:
                logger.error("exiftool timeout writing GPS to XMP %s", xmp_path)
            except Exception as e:
                logger.error("exiftool XMP GPS/location failed: %s", e)
        else:
            logger.debug("No XMP sidecar for GPS write: %s", xmp_path)
    return success


def sync_xmp_to_db(image_path: str) -> dict:
    """
    Read XMP sidecar and return data that can be used to update database.
    Useful for importing Lightroom edits back into the scoring database.
    
    Returns dict with rating, label, picked suitable for db.update_image_metadata()
    """
    return read_xmp(image_path)