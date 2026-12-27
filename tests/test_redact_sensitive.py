"""modules.redact_sensitive — key-based redaction."""

from modules.redact_sensitive import redact_json_obj


def test_redacts_nested_secret_keys():
    raw = {"client_secret": "x", "nested": {"refresh_token": "y", "ok": 1}}
    out = redact_json_obj(raw)
    assert out["client_secret"] == "<redacted>"
    assert out["nested"]["refresh_token"] == "<redacted>"
    assert out["nested"]["ok"] == 1


def test_redacts_a_name_that_is_split_over_two_levels():
    out = redact_json_obj({"api": {"url": "u", "key": "x", "keywords": ["a"]}, "cache": {"key": "k"}, "dbPass": "x"})
    assert out["api"] == {"url": "u", "key": "<redacted>", "keywords": ["a"]}
    assert out["cache"] == {"key": "k"}
    assert out["dbPass"] == "<redacted>"
    assert redact_json_obj({"api": [{"key": "x"}]}) == {"api": [{"key": "<redacted>"}]}
    nested = redact_json_obj({"api": {"prod": {"url": "u", "key": "x"}}, "session": {"id": "x"}})
    assert nested == {"api": {"prod": {"url": "u", "key": "<redacted>"}}, "session": {"id": "<redacted>"}}
