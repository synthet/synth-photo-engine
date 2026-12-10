"""
Pipeline Phase Architecture — Configurable, data-driven processing phases.

Phases are registered in the DB (PIPELINE_PHASES table) and bound to
executors at runtime via PhaseRegistry.  A phase that exists in the DB
but has no registered executor will appear in the UI but cannot be triggered.

Status values (for IMAGE_PHASE_STATUS) -- see PhaseStatus and ALLOWED_TRANSITIONS below:
    not_started | queued | running | paused | cancel_requested
    | restarting | done | skipped | failed
Enforced in the database by ck_image_phase_status_status. Note ``job_phases.state``
is a *different* vocabulary (``completed`` rather than ``done``, plus ``interrupted``).

Folder-level summaries are computed live (no stored table).
"""

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Phase code enum — canonical identifiers
# ---------------------------------------------------------------------------

class PhaseCode(str, Enum):
    """
    Canonical phase codes.  Must match pipeline_phases.code in the DB.

    Using ``str`` mixin so values serialise cleanly to JSON / SQL.
    """
    INDEXING  = "indexing"
    METADATA  = "metadata"
    LOCALIZATION = "localization"
    SCORING   = "scoring"
    CULLING   = "culling"
    KEYWORDS  = "keywords"
    BIRD_SPECIES = "bird_species"


# Same execution order as PipelineOrchestrator.PHASE_ORDER — UI and job_phases must follow this.
PIPELINE_PHASE_ORDER: tuple[PhaseCode, ...] = (
    PhaseCode.INDEXING,
    PhaseCode.METADATA,
    PhaseCode.LOCALIZATION,
    PhaseCode.SCORING,
    PhaseCode.CULLING,
    PhaseCode.KEYWORDS,
    PhaseCode.BIRD_SPECIES,
)

_PHASE_ORDER_INDEX = {p: i for i, p in enumerate(PIPELINE_PHASE_ORDER)}

# Direct prerequisites per pipeline stage (must stay aligned with ``phase_executors.register_all``).
PHASE_PREREQUISITES: dict[str, tuple[str, ...]] = {
    PhaseCode.INDEXING.value: (),
    PhaseCode.METADATA.value: (PhaseCode.INDEXING.value,),
    PhaseCode.LOCALIZATION.value: (PhaseCode.METADATA.value,),
    PhaseCode.SCORING.value: (PhaseCode.METADATA.value,),
    PhaseCode.CULLING.value: (PhaseCode.SCORING.value,),
    # Tagging reads the thumbnail and the stored CLIP vector, never a score (#407).
    PhaseCode.KEYWORDS.value: (PhaseCode.METADATA.value,),
    PhaseCode.BIRD_SPECIES.value: (PhaseCode.KEYWORDS.value,),
}

CULLING_REQUIRES_SCORING_KEY = "pipeline.culling_requires_scoring"


def culling_requires_scoring() -> bool:
    """``pipeline.culling_requires_scoring`` (default true).  False lets culling group bursts
    before scoring and leave their picks pending (#407, spec 02 AC-10 to AC-12)."""
    from modules import config

    return bool(config.get_config_value(CULLING_REQUIRES_SCORING_KEY, True))


def phase_prerequisites(code: str) -> tuple[str, ...]:
    """Effective hard prerequisites of ``code``: :data:`PHASE_PREREQUISITES` plus the culling flag.

    Every reader of the table goes through this so gating, plan prefixes, auto-drive and the
    phase catalog agree.  Unknown codes have none.
    """
    if code == PhaseCode.CULLING.value and not culling_requires_scoring():
        return (PhaseCode.METADATA.value,)
    return PHASE_PREREQUISITES.get(code, ())


# Advisory ("preferred-before") edges: the key SHOULD be attempted before each listed
# consumer when both are co-requested, but its artifact is a *preferred input, not a hard
# prerequisite*.  A missing, negative, stale or failed result must never suppress the
# consumer's own full-frame path.
#
# Deliberately NOT consulted by ``missing_prerequisites`` or ``pipeline_prefix_through``:
# those two decide whether work is *blocked*, and a soft edge never blocks.  Keeping the
# two tables separate is what lets a phase be scheduled early without becoming a gate.
#
# See docs/architecture/pipeline/localization-rollout.md stage 4.
PHASE_PREFERRED_BEFORE: dict[str, tuple[str, ...]] = {
    PhaseCode.LOCALIZATION.value: (
        PhaseCode.SCORING.value,
        PhaseCode.BIRD_SPECIES.value,
    ),
}

# Attempt-before edges (#407, spec 02 AC-3): when a run plan requests a listed consumer, the
# key is inserted ahead of it if any in-scope image still lacks a current *attempt*
# (``detected``, ``no_detection``, ``terminal_error`` or ``disabled``).  It waits for an attempt,
# not a success: a ``retryable_error`` leaves the consumer on its full-frame fallback.  Like
# ``PHASE_PREFERRED_BEFORE`` it never blocks -- ``missing_prerequisites`` does not read it.
PHASE_ATTEMPT_BEFORE: dict[str, tuple[str, ...]] = {
    PhaseCode.LOCALIZATION.value: (PhaseCode.SCORING.value,),
}

# Attempt-before edges that stay inert until the consumer reads the producer's output.  Scoring
# reads no region until spec 04 ships, so waiting for the detector would gain nothing (#681).
PHASE_ATTEMPT_BEFORE_CONFIG_KEYS: dict[str, str] = {
    PhaseCode.LOCALIZATION.value: "scoring.subject.enabled",
}

# Phases that are registered but gated by a config flag.  While the flag is false the
# phase is omitted from public phase lists and any submission naming it is rejected
# (#387 decision 1).  Registering it anyway keeps the vocabulary, executor and schema in
# place so enabling is a config change, not a deploy.
PHASE_ENABLED_CONFIG_KEYS: dict[str, str] = {
    PhaseCode.LOCALIZATION.value: "localization.enabled",
}


def is_phase_enabled(phase: "PhaseCode | str") -> bool:
    """False only for a config-gated phase whose flag is off.  Ungated phases are enabled."""
    code = phase.value if isinstance(phase, PhaseCode) else str(phase or "").strip().lower()
    key = PHASE_ENABLED_CONFIG_KEYS.get(code)
    if key is None:
        return True
    from modules import config

    return bool(config.get_config_value(key, default=False))


def attempt_edge_enabled(producer: str) -> bool:
    """False while a gated attempt-before edge's flag is off.  Ungated edges are enabled."""
    key = PHASE_ATTEMPT_BEFORE_CONFIG_KEYS.get(producer)
    if key is None:
        return True
    from modules import config

    return bool(config.get_config_value(key, default=False))


def public_phase_codes() -> list[str]:
    """Phase codes in canonical order, minus config-gated phases that are switched off."""
    return [p.value for p in PIPELINE_PHASE_ORDER if is_phase_enabled(p)]


def disabled_phase_submission_error(phases: Iterable["PhaseCode | str"]) -> str | None:
    """Rejection message for a submission that names a switched-off phase, else ``None``.

    The message names the config key, so the operator knows what gates the phase.
    """
    for phase in phases or []:
        code = phase.value if isinstance(phase, PhaseCode) else str(phase or "").strip().lower()
        if not is_phase_enabled(code):
            return (
                f"Phase '{code}' is disabled: set {PHASE_ENABLED_CONFIG_KEYS[code]}=true "
                f"to submit it."
            )
    return None

# Entry runner for a phase: the ``jobs.job_type`` used when a phase is the first
# (or only) stage of a submitted plan.  Single source for a map that was previously
# hand-written in electron_runs_lifecycle, runs_autodrive and workflow_healing.
PHASE_TO_JOB_TYPE: dict[str, str] = {
    PhaseCode.INDEXING.value: "indexing",
    PhaseCode.METADATA.value: "metadata",
    PhaseCode.LOCALIZATION.value: "localization",
    PhaseCode.SCORING.value: "scoring",
    PhaseCode.CULLING.value: "selection",
    PhaseCode.KEYWORDS.value: "tagging",
    PhaseCode.BIRD_SPECIES.value: "bird_species",
}


# Inverse of ``PHASE_TO_JOB_TYPE``, plus the legacy ``jobs.job_type`` spellings that
# have no ``PhaseCode`` twin.  ``clustering`` and ``selection`` are two runners for the
# same phase (see ``phase_executors.register_all``), so both map to ``culling``.
JOB_TYPE_TO_PHASE: dict[str, str] = {
    **{job_type: phase for phase, job_type in PHASE_TO_JOB_TYPE.items()},
    "clustering": PhaseCode.CULLING.value,
    "bird-species": PhaseCode.BIRD_SPECIES.value,
}


def job_type_for_phase(phase: "PhaseCode | str | None", default: str = "scoring") -> str:
    """Return the entry ``job_type`` that runs ``phase``, or ``default`` if unknown."""
    if phase is None:
        return default
    code = phase.value if isinstance(phase, PhaseCode) else str(phase).strip().lower()
    return PHASE_TO_JOB_TYPE.get(code, default)


def phase_for_job_type(job_type: "PhaseCode | str | None", default: str = "scoring") -> str:
    """Return the ``phase_code`` a ``jobs.job_type`` belongs to.

    Inverse of :func:`job_type_for_phase`, and the one place the legacy job-type
    spellings (``tagging``, ``clustering``, ``selection``) are resolved.  A value that
    is already a phase code passes through unchanged.
    """
    if job_type is None:
        return default
    code = job_type.value if isinstance(job_type, PhaseCode) else str(job_type).strip().lower()
    if not code:
        return default
    if code in PHASE_PREREQUISITES:
        return code
    return JOB_TYPE_TO_PHASE.get(code, default)


SCORING_EXECUTOR_VERSION = "5.2.0"  # upright-v1 plus independent model-input routing

# Scoring skip written when one required model keeps failing for an image (see
# ResultWorker in modules/pipeline.py). The skip is terminal until it expires, then
# phases_policy lets scoring run again and the re-targeting selectors pick it up.
REQUIRED_MODEL_FAILED_SKIP_PREFIX = "required_model_failed:"
REQUIRED_MODEL_FAILED_SKIP_TTL_DAYS = 30


def missing_prerequisites(
    requested: Iterable[str],
    satisfied: Iterable[str],
) -> dict[str, list[str]]:
    """Return phases whose direct prerequisites are not met.

    A prerequisite *pre* for requested phase *P* is satisfied when *pre* is in
    ``satisfied`` (e.g. scope preview marks stage ``done``) or when *pre* appears
    **earlier than** *P* in ``requested``.

    Co-request is judged by plan position, not set membership: ``requested`` is an
    execution order, so a prerequisite scheduled after the phase that needs it does
    not satisfy it. ``["culling", "scoring"]`` is rejected while
    ``["scoring", "culling"]`` is accepted. Siblings that share a prerequisite
    (``localization``, ``scoring`` and ``keywords``, all under ``metadata``) are
    unordered relative to each other and pass either way.

    Callers that ``sort_phase_value_strings`` before gating are unaffected —
    canonical order already places every prerequisite first. ``/api/pipeline/submit``
    is the one caller that preserves the client's submitted order.
    """
    requested_norm: list[str] = []
    seen_req: set[str] = set()
    for raw in requested:
        c = (str(raw or "")).strip().lower()
        if not c or c in seen_req:
            continue
        seen_req.add(c)
        requested_norm.append(c)

    # Deduped above, so one position per code. Absent codes sort after everything.
    position = {code: i for i, code in enumerate(requested_norm)}
    not_requested = len(requested_norm)
    satisfied_set = {(str(s or "")).strip().lower() for s in satisfied}

    missing_map: dict[str, list[str]] = {}
    for phase in requested_norm:
        if phase not in PHASE_PREREQUISITES:
            continue
        prereqs = phase_prerequisites(phase)
        missing_list = [
            pre for pre in prereqs
            if pre not in satisfied_set
            and position.get(pre, not_requested) > position[phase]
        ]
        if missing_list:
            missing_map[phase] = missing_list
    return missing_map


def compute_satisfied_phases_for_scope(scope_paths: Iterable[str]) -> set[str]:
    """Aggregate per-stage status across folders and return phases counted as satisfied.

    A phase is satisfied for the scope when, summed across all folders:
      - total_count == 0 (no images to gate on), OR
      - done + skipped == total AND failed == 0

    Mirrors the semantics of ``api._compute_scope_preview_for_resolved_paths``
    so submit-time gating and heal-time gating cannot disagree.
    """
    from modules import db  # lazy: db imports phases

    stage_total: dict[str, int] = {}
    stage_done_or_skipped: dict[str, int] = {}
    stage_failed: dict[str, int] = {}

    for raw_path in scope_paths or []:
        path = (str(raw_path or "")).strip()
        if not path:
            continue
        try:
            summary = db.get_folder_phase_summary(path, force_refresh=False)
        except Exception:
            logger.exception("compute_satisfied_phases_for_scope: summary failed for %s", path)
            continue
        for row in summary or []:
            code = (row.get("code") or "").strip()
            if not code:
                continue
            stage_total[code] = stage_total.get(code, 0) + int(row.get("total_count") or 0)
            stage_done_or_skipped[code] = (
                stage_done_or_skipped.get(code, 0)
                + int(row.get("done_count") or 0)
                + int(row.get("skipped_count") or 0)
            )
            stage_failed[code] = stage_failed.get(code, 0) + int(row.get("failed_count") or 0)

    satisfied: set[str] = set()
    for code, total in stage_total.items():
        if total <= 0:
            satisfied.add(code)
            continue
        if stage_done_or_skipped.get(code, 0) >= total and stage_failed.get(code, 0) == 0:
            satisfied.add(code)
    return satisfied


def assert_prereqs_for_scope(
    phase_values: Iterable[str],
    scope_paths: Iterable[str],
) -> dict[str, list[str]]:
    """Return the {phase: [missing_prereqs]} map for the given scope.

    Empty dict means all requested phases have their prereqs satisfied (or
    co-requested earlier in the same submission — see
    :func:`missing_prerequisites`). ``phase_values`` is therefore the order the
    plan will execute in, not an unordered set. Callers decide policy:
    ``submit_run`` raises 400 on a non-empty result; heal records a per-folder
    skip and continues.
    """
    satisfied = compute_satisfied_phases_for_scope(scope_paths)
    return missing_prerequisites(phase_values or [], satisfied)


def attempt_pending(producer: str, scope_paths: Iterable[str]) -> bool:
    """True when running ``producer`` over ``scope_paths`` would claim at least one image.

    Uses the dispatcher's own selection -- a dry-run ``plan_phase`` plus, for localization,
    the ``new_images_only`` scope -- so an inserted stage is never a no-op that planning
    would re-insert on every tick.
    """
    from modules.run_phase_planner import plan_phase

    planned = plan_phase([str(p) for p in scope_paths if p], producer, dry_run=True)
    if planned and producer == PhaseCode.LOCALIZATION.value:
        from modules.localization_policy import auto_scope

        planned = auto_scope(planned)
    return bool(planned)


def insert_attempt_before(
    phase_values: Iterable[str],
    scope_paths: Iterable[str],
    *,
    pending: Callable[[str, list[str]], bool] | None = None,
) -> list[str]:
    """Return ``phase_values`` with attempt-before producers inserted (spec 02 AC-4 to AC-6).

    A producer from :data:`PHASE_ATTEMPT_BEFORE` goes immediately ahead of the first
    requested consumer when it is enabled (AC-5), its edge is on (:func:`attempt_edge_enabled`),
    it is not already planned, and some image in ``scope_paths`` lacks a current attempt
    (``pending``, default :func:`attempt_pending`).
    Without scope paths (image-id selectors) the plan is returned unchanged, matching the
    prerequisite gate.  ``/api/runs/submit``, ``/api/pipeline/submit`` and heal call this before
    ``assert_prereqs_for_scope`` so identical requests produce identical plans (AC-13).
    Auto-drive does not: its folders get localization from the idle-path lane (#527).
    """
    plan: list[str] = []
    for raw in phase_values or []:
        code = str(raw or "").strip().lower()
        if code and code not in plan:
            plan.append(code)
    paths = [str(p) for p in scope_paths or [] if p]
    if not paths:
        return plan
    check = pending or attempt_pending
    for producer, consumers in PHASE_ATTEMPT_BEFORE.items():
        if producer in plan:
            continue
        index = next((i for i, code in enumerate(plan) if code in consumers), None)
        if index is None or not is_phase_enabled(producer) or not attempt_edge_enabled(producer):
            continue
        if check(producer, paths):
            plan.insert(index, producer)
    return plan


def sort_phase_codes_canonical(phases: list[PhaseCode]) -> list[PhaseCode]:
    """Order phase codes in pipeline sequence (not insertion order)."""
    return sorted(phases, key=lambda ph: _PHASE_ORDER_INDEX.get(ph, 999))


def phase_string_sort_key(code: str) -> int:
    """Sort key for persisted phase_code strings; bird_species runs after keywords."""
    c = (code or "").strip()
    try:
        return _PHASE_ORDER_INDEX[PhaseCode(c)]
    except ValueError:
        return 999


def sort_phase_value_strings(codes: list[str]) -> list[str]:
    """Sort phase_code strings in canonical pipeline order (bird_species after keywords)."""
    if not codes:
        return []
    return sorted(codes, key=lambda s: phase_string_sort_key(s))


def pipeline_prefix_through(phase: str) -> list[str]:
    """Return the canonical contiguous prefix of required phases up to and
    including ``phase`` (transitive closure over :data:`PHASE_PREREQUISITES`).

    ``keywords`` hangs off ``metadata`` while ``culling`` hangs off ``scoring``, so this
    walks the dependency DAG rather than slicing a linear order::

        pipeline_prefix_through("keywords") -> ["indexing", "metadata", "keywords"]
        pipeline_prefix_through("culling")  -> ["indexing", "metadata", "scoring", "culling"]

    Used by the legacy single-phase ``/start`` endpoints so a downstream phase
    can never be enqueued ahead of its prerequisites. An unknown phase returns
    ``[phase]`` unchanged.
    """
    target = (str(phase or "")).strip().lower()
    if not target:
        return []
    collected: set[str] = set()
    stack = [target]
    while stack:
        cur = stack.pop()
        if cur in collected:
            continue
        collected.add(cur)
        for pre in phase_prerequisites(cur):
            if pre not in collected:
                stack.append(pre)
    return sort_phase_value_strings(list(collected))


def sort_job_phase_rows_for_display(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort job_phases rows for API/UI in the run's own execution order.

    A run's ``phase_order`` is the submitted plan, which need not be canonical —
    ``pipeline_submit`` preserves the client's ``stage_codes`` sequence, so a
    ``metadata, score, tag, cluster`` submit stores ``keywords`` before
    ``culling``. Sorting by canonical pipeline order and renumbering would report
    the stages in an order the run never executed. Keep the stored
    ``phase_order`` and fall back to canonical order only for rows that lack one.
    """
    if not rows:
        return []

    def _key(row: dict[str, Any]) -> tuple[int, int]:
        canonical = phase_string_sort_key(str(row.get("phase_code") or ""))
        try:
            return int(row["phase_order"]), canonical
        except (KeyError, TypeError, ValueError):
            return 999, canonical

    return [dict(r) for r in sorted(rows, key=_key)]


PHASE_CODE_ALIASES = {
    "score": PhaseCode.SCORING.value,
    "tag": PhaseCode.KEYWORDS.value,
    "cluster": PhaseCode.CULLING.value,
    "bird-species": PhaseCode.BIRD_SPECIES.value,
}


def normalize_phase_codes(phase_codes: list[Any] | None) -> list[PhaseCode]:
    """Normalize API/job payload phase codes into canonical PhaseCode values."""
    normalized: list[PhaseCode] = []
    for phase in phase_codes or []:
        if isinstance(phase, PhaseCode):
            candidate = phase
        else:
            raw = str(phase or "").strip()
            if not raw:
                continue
            if raw.startswith("PhaseCode."):
                raw = raw.split(".", 1)[1]
            raw = PHASE_CODE_ALIASES.get(raw.lower(), raw.lower())
            try:
                candidate = PhaseCode(raw)
            except ValueError:
                logger.warning("Ignoring unknown phase code: %s", phase)
                continue
        if candidate not in normalized:
            normalized.append(candidate)
    return sort_phase_codes_canonical(normalized)


# ---------------------------------------------------------------------------
# Phase status enum
# ---------------------------------------------------------------------------

class PhaseStatus(str, Enum):
    NOT_STARTED = "not_started"
    QUEUED      = "queued"
    RUNNING     = "running"
    PAUSED      = "paused"
    CANCEL_REQUESTED = "cancel_requested"
    RESTARTING  = "restarting"
    DONE        = "done"
    SKIPPED     = "skipped"
    FAILED      = "failed"

# Allowed transitions for ``set_image_phase_status`` updates: from_status -> set of to_statuses.
# Anything not in this map is treated as suspicious and logged at WARNING (or, when
# ``database.strict_phase_transitions`` is true, raised as a ValueError). The map is the
# state-machine contract; expand it consciously when adding a new code path.
#
# Notes on the explicit edges below:
#   - "X -> X" (idempotent): callers occasionally re-emit the same status and we do not
#     want to flag those as transition violations.
#   - "NOT_STARTED -> DONE/SKIPPED/FAILED": legitimate one-shot writes from backfill /
#     ad-hoc maintenance paths that never go through RUNNING.
#   - "RUNNING/DONE/FAILED/SKIPPED -> NOT_STARTED": heal reset paths (see
#     ``reset_image_phase_status``); kept here so direct callers also stay legal.
ALLOWED_TRANSITIONS = {
    PhaseStatus.NOT_STARTED: {
        PhaseStatus.NOT_STARTED, PhaseStatus.QUEUED, PhaseStatus.RUNNING,
        PhaseStatus.DONE, PhaseStatus.SKIPPED, PhaseStatus.FAILED,  # one-shot writes
    },
    PhaseStatus.QUEUED: {
        PhaseStatus.QUEUED, PhaseStatus.RUNNING, PhaseStatus.NOT_STARTED,
        PhaseStatus.CANCEL_REQUESTED, PhaseStatus.SKIPPED,
    },
    PhaseStatus.RUNNING: {
        PhaseStatus.RUNNING, PhaseStatus.PAUSED, PhaseStatus.DONE, PhaseStatus.FAILED,
        PhaseStatus.SKIPPED, PhaseStatus.CANCEL_REQUESTED, PhaseStatus.RESTARTING,
        PhaseStatus.NOT_STARTED,  # heal reset of in-flight ghost rows
    },
    PhaseStatus.PAUSED: {
        PhaseStatus.PAUSED, PhaseStatus.RUNNING, PhaseStatus.CANCEL_REQUESTED,
        PhaseStatus.RESTARTING, PhaseStatus.NOT_STARTED,
    },
    PhaseStatus.CANCEL_REQUESTED: {
        PhaseStatus.CANCEL_REQUESTED, PhaseStatus.SKIPPED, PhaseStatus.FAILED,
        PhaseStatus.NOT_STARTED,
    },
    PhaseStatus.RESTARTING: {
        PhaseStatus.RESTARTING, PhaseStatus.QUEUED, PhaseStatus.RUNNING,
        PhaseStatus.FAILED, PhaseStatus.NOT_STARTED,
    },
    PhaseStatus.DONE: {
        PhaseStatus.DONE, PhaseStatus.RESTARTING, PhaseStatus.RUNNING,
        PhaseStatus.NOT_STARTED,  # heal reset
    },
    PhaseStatus.FAILED: {
        PhaseStatus.FAILED, PhaseStatus.RESTARTING, PhaseStatus.RUNNING,
        PhaseStatus.NOT_STARTED,
    },
    PhaseStatus.SKIPPED: {
        PhaseStatus.SKIPPED, PhaseStatus.RESTARTING, PhaseStatus.RUNNING,
        PhaseStatus.NOT_STARTED,
    },
}


def is_transition_allowed(from_status, to_status) -> bool:
    """Membership check against ``ALLOWED_TRANSITIONS``; tolerant to str inputs."""
    def _coerce(s):
        if isinstance(s, PhaseStatus):
            return s
        try:
            return PhaseStatus(str(s).strip().lower())
        except (ValueError, AttributeError):
            return None

    a = _coerce(from_status)
    b = _coerce(to_status)
    if a is None or b is None:
        return True  # unknown status — let caller proceed; not our place to gate
    return b in ALLOWED_TRANSITIONS.get(a, set())


# ---------------------------------------------------------------------------
# Folder-level summary status
# ---------------------------------------------------------------------------

class FolderPhaseStatus(str, Enum):
    NOT_STARTED = "not_started"
    PARTIAL     = "partial"
    DONE        = "done"
    FAILED      = "failed"


# ---------------------------------------------------------------------------
# Phase executor — binds a code to its run logic
# ---------------------------------------------------------------------------

@dataclass
class PhaseExecutor:
    """
    Binds a phase code to its actual execution logic.

    Attributes:
        code:             Phase code (must match PIPELINE_PHASES.code).
        executor_version: Version of the algo/model.  Bumped when the model
                          or algorithm changes — independent of APP_VERSION.
        run_folder:       ``fn(folder_path, job_id) -> None``
        run_image:        ``fn(image_path, job_id) -> None``  (optional)
        depends_on:       Hard prerequisites — phase codes that must be ``done``
                          before this phase can run.  Derived from
                          :data:`PHASE_PREREQUISITES` by
                          ``phase_executors.register_all`` so the two cannot
                          drift; the gate itself runs in
                          :func:`assert_prereqs_for_scope` at submit time, not
                          off this field.
        preferred_before: Advisory consumers — phases this one SHOULD be
                          attempted before when co-requested, but never blocks.
                          Derived from :data:`PHASE_PREFERRED_BEFORE`.
    """
    code:             str
    executor_version: str
    run_folder:       Callable[..., Any] | None = None
    run_image:        Callable[..., Any] | None = None
    depends_on:       list[str] = field(default_factory=list)
    preferred_before: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Phase registry — runtime lookup
# ---------------------------------------------------------------------------

class PhaseRegistry:
    """
    Runtime registry mapping ``phase_code -> PhaseExecutor``.

    Executors are registered at app startup; the Folder Tree UI queries this
    to decide which buttons are active.
    """
    _executors: dict[str, PhaseExecutor] = {}

    @staticmethod
    def _key(code: "PhaseCode | str | None") -> str:
        """Normalize to the plain phase_code string.

        Registration passes ``PhaseCode`` members while nearly every caller looks up
        a string.  Today those are interchangeable only because the ``str`` mixin's
        ``__hash__``/``__eq__`` win over ``Enum``'s; dropping the mixin would silently
        turn every string lookup into a miss.  Storing one canonical key form removes
        that dependency, and also absorbs ``None`` and stray whitespace.
        """
        if isinstance(code, PhaseCode):
            return code.value
        return str(code or "").strip()

    @classmethod
    def register(cls, executor: PhaseExecutor):
        logger.info("PhaseRegistry: registered executor for '%s' (v%s)",
                     executor.code, executor.executor_version)
        cls._executors[cls._key(executor.code)] = executor

    @classmethod
    def get(cls, code: str) -> PhaseExecutor | None:
        return cls._executors.get(cls._key(code))

    @classmethod
    def get_all(cls) -> list[PhaseExecutor]:
        return list(cls._executors.values())

    @classmethod
    def is_registered(cls, code: str) -> bool:
        return cls._key(code) in cls._executors


# ---------------------------------------------------------------------------
# Seed data — inserted into PIPELINE_PHASES on first startup
# ---------------------------------------------------------------------------

SEED_PHASES = [
    {
        "code": PhaseCode.INDEXING,
        "name": "Indexing",
        "description": "Scan folder, create/update DB records, compute file hash and register image paths.",
        "sort_order": 1,
        "enabled": 1,
        "optional": 0,
        "default_skip": False,
    },
    {
        "code": PhaseCode.METADATA,
        "name": "Physical Metadata",
        "description": "Extract EXIF/XMP tags, generate thumbnails, and prepare files for scoring.",
        "sort_order": 2,
        "enabled": 1,
        "optional": 0,
        "default_skip": False,
    },
    {
        # ``pipeline_phases.enabled`` follows ``localization.enabled`` (see
        # ``PHASE_ENABLED_CONFIG_KEYS``), re-synced at every seed, so the folder
        # summary hides the phase while it is switched off.
        "code": PhaseCode.LOCALIZATION,
        "name": "Localization",
        "description": "Detect subject regions (bird YOLO) and store them with provenance. Shadow-only.",
        "sort_order": 25,
        "optional": True,
        "default_skip": False,
    },
    {
        "code": PhaseCode.SCORING,
        "name": "Scoring",
        "description": "AI quality scoring (MUSIQ, SPAQ, AVA, LIQE, etc.)",
        "sort_order": 30,
        "optional": False,
        "default_skip": False,
    },
    {
        "code": PhaseCode.CULLING,
        "name": "Culling & Stacks",
        "description": "Clustering into stacks, cull/pick decisions",
        "sort_order": 40,
        "optional": True,
        "default_skip": False,
    },
    {
        "code": PhaseCode.KEYWORDS,
        "name": "Keywords",
        "description": "CLIP keyword tagging + BLIP captioning",
        "sort_order": 50,
        "optional": True,
        "default_skip": False,
    },
    {
        "code": PhaseCode.BIRD_SPECIES,
        "name": "Bird Species",
        "description": "Identify and classify bird species in images",
        "sort_order": 60,
        "optional": True,
        "default_skip": False,
    },
]
