"""Rules for the values of ``config.json`` and ``environment.json``. They read no file, setting or database.

Shared by ``modules.config.validate_config`` and the vexlum action ``local.check_config_file``.
"""

from __future__ import annotations

from typing import Any

_OBJECTS = ("processing", "scoring", "database", "indexing")


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name)
    return value if isinstance(value, dict) else {}


def value_issues(data: dict[str, Any], *, engine: str | None = None, tensorflow_installed: bool = True) -> list[str]:
    """What is wrong with the values in ``data``. Without ``engine``, the database settings are not checked."""
    issues = [f"{name} must be an object" for name in _OBJECTS if data.get(name) and not isinstance(data[name], dict)]

    proc = _section(data, "processing")
    for key in ("prep_queue_size", "scoring_queue_size", "result_queue_size"):
        v = proc.get(key)
        if v is not None and (not isinstance(v, int) or v <= 0):
            issues.append(f"processing.{key} must be a positive integer (got {v!r})")

    cb = proc.get("clustering_batch_size")
    if cb is not None and (not isinstance(cb, int) or cb <= 0):
        issues.append(f"processing.clustering_batch_size must be a positive integer (got {cb!r})")

    me = proc.get("mobilenet_engine")
    if me is not None and me not in ("tensorflow", "torch"):
        issues.append(f"processing.mobilenet_engine must be 'tensorflow' or 'torch' (got {me!r})")

    mq = _section(data, "scoring").get("musiq_engine")
    if mq is not None and mq not in ("tensorflow", "pyiqa"):
        issues.append(f"scoring.musiq_engine must be 'tensorflow' or 'pyiqa' (got {mq!r})")

    for name, value in (("processing.mobilenet_engine", me), ("scoring.musiq_engine", mq)):
        if value == "tensorflow" and not tensorflow_installed:
            issues.append(f"{name} is 'tensorflow', but TensorFlow is not installed (the app image has none)")

    for key in ("strict_job_completion_verify", "post_run_data_quality_audit", "post_run_audit_fail_job_on_issues"):
        v = proc.get(key)
        if v is not None and not isinstance(v, bool):
            issues.append(f"processing.{key} must be a boolean when set (got {v!r})")

    if engine is not None:
        issues += _database_issues(_section(data, "database"), engine)

    idx = _section(data, "indexing")
    if idx.get("nikon_nef_only") is not None and not isinstance(idx.get("nikon_nef_only"), bool):
        issues.append("indexing.nikon_nef_only must be a boolean when set")
    excl = idx.get("excluded_paths")
    if excl is not None and (not isinstance(excl, list) or any(not isinstance(x, str) for x in excl)):
        issues.append("indexing.excluded_paths must be a list of strings when set")
    return issues


def _database_issues(database: dict[str, Any], engine: str) -> list[str]:
    if engine == "firebird":
        if not str(database.get("filename") or "").strip():
            return ["database.filename should be set to the Firebird database file name"]
        return []
    if engine == "postgres":
        postgres = _section(database, "postgres")
        return [
            f"database.postgres.{k} is required when engine is postgres"
            for k in ("host", "port", "dbname", "user")
            if not postgres.get(k)
        ]
    if engine == "api":
        if not str(database.get("api_url") or _section(database, "api").get("url") or "").strip():
            return ["database.api_url (or database.api.url) is required when engine is api"]
        return []
    return [f"database.engine must be 'firebird', 'postgres', or 'api' (got {engine!r})"]
