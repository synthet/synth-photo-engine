"""
Bird species classification using BioCLIP 2.

Provides BioCLIPClassifier (zero-shot species identification via OpenCLIP) and
BirdSpeciesRunner (background thread runner following the same interface as TaggingRunner).

Only images that already have the "birds" keyword are processed — all others are skipped.
Top predicted species are stored as "species:Common Name" keywords.
"""

import logging
import os
import threading
from decimal import Decimal
from pathlib import Path

from modules import db
from modules.localization_selection import write_legacy_bird_bbox
from modules.model_release import ModelLease

logger = logging.getLogger(__name__)

BIRD_SPECIES_RUNNER_VERSION = "1.0.0"

#: ``image_keywords.source`` for species predicted from a localization region crop (stage 5,
#: #444). The legacy path (embedded detector crop or full frame) keeps ``"bioclip"``.
SOURCE_BIOCLIP = "bioclip"
SOURCE_BIOCLIP_REGION = "bioclip_region"

USE_REGIONS_KEY = "bird_species.use_regions"

#: Abstention floor (#422): at or below this top-1 probability no species is stored and the image
#: takes the ``no_species_match`` path. 0.5 is calibrated on the 199 judge-panel frames in
#: ``docs/reports/bird-species-abstention-2026-10-08.md``. A job's explicit ``threshold`` wins.
MIN_CONFIDENCE_KEY = "bird_species.min_confidence"
DEFAULT_MIN_CONFIDENCE = 0.5

# Geometry-only small selections passed the box gate but failed the species gate (#593).
MIN_REGION_AREA = 0.005

#: The active production selection (#484): only regions that passed a promotion gate. The
#: current run is not used, because for most images it is an unpromoted shadow run (#592).
_SELECTED_REGION_SQL = """
    SELECT s.localization_run_id AS run_id, s.region_id, g.x1, g.y1, g.x2, g.y2,
           localization_selection_is_fresh(s.id) AS selection_fresh,
           localization_selection_species_allowed(s.id) AS species_allowed
    FROM image_localization_selections s
    JOIN image_regions g ON g.id = s.region_id
    WHERE s.image_id = ? AND s.detector_key = 'bird' AND s.revoked_at IS NULL
"""


def use_regions_enabled() -> bool:
    """``bird_species.use_regions``; default ``False`` keeps the embedded-detector path."""
    from modules import config

    return bool(config.get_config_value(USE_REGIONS_KEY, default=False))


def min_confidence() -> float:
    """``bird_species.min_confidence``; the threshold for jobs that do not pass one (#422)."""
    from modules import config

    return float(config.get_config_value(MIN_CONFIDENCE_KEY, default=DEFAULT_MIN_CONFIDENCE))


def region_species_eligible(region) -> bool:
    """Compare unpadded normalized area using stored decimal coordinates at the boundary."""
    x1, y1, x2, y2 = (Decimal(str(value)) for value in region)
    return (x2 - x1) * (y2 - y1) >= Decimal(str(MIN_REGION_AREA))


def bioclip_input_mode(region, last_bbox) -> str:
    """Which pixels a classify embedded: ``region``, ``detector_crop`` or ``full_frame`` (#641).

    ``classify`` crops to a region when one is passed, and to the embedded detector's box only
    when ``last_bbox`` holds real coordinates; a not-detected or scan-failed sentinel means the
    whole frame was used.
    """
    if region is not None:
        return "region"
    if isinstance(last_bbox, dict) and "x1" in last_bbox:
        return "detector_crop"
    return "full_frame"


def species_input_for_image(image_id: int) -> dict:
    """Choose the BioCLIP input from the image's active ``bird`` localization selection.

    Stage 5 of the localization rollout: species consumes a gated localization region instead
    of running its own YOLO. Returns ``{"mode", "region", "run_id", "region_id"}`` where
    ``mode`` is

    * ``"region"`` -- an active selection: classify a padded crop of the selected region
      (``region`` is its normalized ``(x1, y1, x2, y2)``);
    * ``"legacy"`` -- no active selection, a failed lookup, or selected area < 0.005:
      the embedded detector path. Excluded selections retain identity and a reason,
      with no selected crop. Area is measured before padding. Shadow runs never feed species.
    """
    legacy = {"mode": "legacy", "region": None, "run_id": None, "region_id": None}
    try:
        row = db.get_connector().query_one(_SELECTED_REGION_SQL, (int(image_id),))
    except Exception:  # noqa: BLE001 -- a lookup failure must not cost the image its species
        logger.warning("bird_species: region lookup failed for image_id=%s", image_id, exc_info=True)
        return legacy
    if not row or row.get("region_id") is None:
        return legacy
    region = tuple(float(row[key]) for key in ("x1", "y1", "x2", "y2"))
    identity = {"run_id": row["run_id"], "region_id": row["region_id"]}
    if row.get("selection_fresh", True) is not True:
        return {"mode": "legacy", "region": None, **identity,
                "exclusion_reason": "selection_stale"}
    if not region_species_eligible(region):
        return {"mode": "legacy", "region": None, **identity,
                "exclusion_reason": "selected_area_below_0.005"}
    if row.get('species_allowed',True) is not True:
        return {"mode":"legacy","region":None,**identity,"exclusion_reason":"selection_not_species_qualified"}
    return {"mode": "region", "region": region, **identity}


def stored_box_input(image_id: int, choice: dict) -> dict:
    """BioCLIP input when the embedded detector is retired (#638): no YOLO run.

    Crops to the stored compatibility box (``read_bird_bbox``, which follows
    ``localization.read_normalized_first``) as ``"stored_box"``, or classifies the whole frame as
    ``"full_frame"`` when there is no real box, the lookup fails, or a small selection was
    excluded from region species (its stored box is that same small crop, #598).

    For #869 it also says why there is no box: ``stored_not_detected`` when the stored value is the
    detector's "no bird" sentinel (species may abstain for good), ``lookup_failed`` when the lookup
    raised, and ``below_threshold`` when the image's selection was revoked, or its newest run
    declined, below the recorded threshold T: the stored box is an older one nobody checked against T,
    so it is ignored. Anything else without a box (never scanned, a failed scan, a malformed payload)
    is retried, not abstained.
    """
    region = None
    lookup_failed = False
    not_detected = False
    below_threshold = False
    if not choice.get("exclusion_reason"):
        from modules.bird_detection import is_not_detected_sentinel, stored_box_region
        from modules import localization_auto_select as auto
        from modules.localization_legacy import read_bird_bbox

        try:
            conn = db.get_connector()
            below_threshold = auto.below_threshold(conn, int(image_id))
            if not below_threshold:
                raw = read_bird_bbox(conn, int(image_id))
                region = stored_box_region(raw)
                not_detected = region is None and is_not_detected_sentinel(raw)
        except Exception:  # noqa: BLE001 -- a lookup failure is retried, never an abstention
            logger.warning("bird_species: stored box lookup failed for image_id=%s", image_id, exc_info=True)
            lookup_failed = True
    out = {**choice, "mode": "stored_box" if region else "full_frame", "region": region}
    if lookup_failed:
        out["lookup_failed"] = True
    if not_detected:
        out["stored_not_detected"] = True
    if below_threshold:
        out["below_threshold"] = True
    return out


def no_box_outcome(choice: dict, classifier) -> str | None:
    """Whether a classify ran on the whole frame only because no bird box was found (#869).

    ``"no_box"``: the detector ran and found no bird (the embedded detector's not-detected result,
    or that sentinel stored for the retired-detector path), or the image's selection was revoked or
    declined below the recorded threshold T (af-x4ej7, af-f1ws4). Species abstains with ``no_bird_box``;
    the whole-frame embedding is still kept. ``"transient"``: no box is available yet for any other
    reason (a scan error, the detector unavailable, a stored box never scanned or malformed, a failed
    lookup); store nothing and retry. ``None``: a box was used, the classify failed (``last_error``),
    or a small selection was excluded on purpose (#598), which keeps its current behaviour.
    """
    if getattr(classifier, "last_error", None) is not None:
        return None
    mode = choice.get("mode")
    if mode == "full_frame":
        if choice.get("exclusion_reason"):
            return None
        return "no_box" if choice.get("stored_not_detected") or choice.get("below_threshold") else "transient"
    if mode == "legacy":
        bbox = getattr(classifier, "last_bbox", None)
        if not isinstance(bbox, dict) or "x1" in bbox:
            return None
        return "transient" if bbox.get("error") else "no_box"
    return None


# Default candidate species list (common North American names)
_DEFAULT_SPECIES_LIST_PATH = Path(__file__).resolve().parent.parent / "data" / "bird_species_list.txt"


def _load_default_species() -> list[str]:
    """Load species names from the bundled list file."""
    try:
        with open(_DEFAULT_SPECIES_LIST_PATH, "r", encoding="utf-8") as f:
            return [
                line.strip()
                for line in f
                if line.strip() and not line.startswith("#")
            ]
    except FileNotFoundError:
        logger.warning("Default species list not found at %s", _DEFAULT_SPECIES_LIST_PATH)
        return []


def _resolve_inference_path(row: dict, file_path: str) -> str:
    """Return the best image path for ML inference.

    Prefers the **original** file — including RAW — because ``open_image_for_ml`` decodes RAW
    via the full-preview chain (embedded JPEG at >=1000px, then rawpy, then ImageMagick at
    2048px). The detector needs that resolution: localizing a bird on a 512px thumbnail and
    cropping it yields a tiny, low-detail crop for BioCLIP. See the model repo's
    ``docs/guides/BACKEND_INTEGRATION.md`` ("resolve full embedded JPEG preview — not 512px
    thumbnails").

    Falls back to the cached thumbnail for RAW only when the original file is not present.
    """
    if file_path and os.path.exists(file_path):
        return file_path

    ext = os.path.splitext(file_path)[1].lower()
    if ext in {".nef", ".nrw", ".arw", ".cr2", ".cr3", ".dng", ".orf", ".rw2"}:
        try:
            from modules.thumbnails import get_thumb_wsl
            thumb = get_thumb_wsl(row)
            if thumb and os.path.exists(thumb):
                return thumb
        except Exception:
            pass
    return file_path


def _get_image_ids_with_species_keyword(image_ids: list[int]) -> set:
    """Return the subset of image_ids that already have at least one 'species:' keyword."""
    if not image_ids:
        return set()
    from modules import db as _db
    conn = _db.get_db()
    c = conn.cursor()
    
    found_ids = set()
    try:
        # Firebird's parameter limit is ~1500 in v3, higher in v4. Chunk at 900 for safety.
        chunk_size = 900
        for i in range(0, len(image_ids), chunk_size):
            chunk = image_ids[i:i + chunk_size]
            placeholders = ",".join("?" * len(chunk))
            c.execute(
                f"SELECT DISTINCT ik.image_id FROM image_keywords ik "
                f"JOIN keywords_dim kd ON ik.keyword_id = kd.keyword_id "
                f"WHERE ik.image_id IN ({placeholders}) "
                f"AND LOWER(kd.keyword_norm) LIKE 'species:%'",
                tuple(int(x) for x in chunk),
            )
            found_ids.update(row[0] for row in c.fetchall())
        return found_ids
    except Exception as exc:
        logger.warning("_get_image_ids_with_species_keyword failed: %s", exc)
        return found_ids
    finally:
        conn.close()


def scan_bird_bbox_only(row: dict, detector) -> dict:
    """Detect the bird box for one image row and return a ``bird_bbox`` payload.

    Detector only: no BioCLIP inference, no keyword or embedding writes. Repairs images
    whose species work is already done (or exhausted) but that never got a box. Always
    returns a payload, so the row stops matching ``bbox_needs_scan`` and the auto-drive
    queue converges instead of re-offering the same image every tick.
    """
    from modules.bird_detection import bbox_scan_failed, bird_bbox_payload
    from modules.thumbnails import open_oriented_for_ml

    file_path = row.get("file_path") or ""
    inference_path = _resolve_inference_path(row, file_path)
    if not inference_path or not os.path.exists(inference_path):
        return bbox_scan_failed("file_missing")

    # Display orientation, so the stored coordinates match the classify path in
    # ``BioCLIPClassifier.classify``.
    try:
        img = open_oriented_for_ml(inference_path)
    except Exception as exc:  # noqa: BLE001 — record the failure, don't abort the batch
        return bbox_scan_failed(f"decode_error: {exc}")

    try:
        return bird_bbox_payload(detector.detect_best_box(img))
    except Exception as exc:  # noqa: BLE001 — record the failure, don't abort the batch
        return bbox_scan_failed(f"detect_error: {exc}")


def _decode_for_species(image_path: str):
    """Upright pixels for ``classify``, plus the decode route's value (#870).

    The route can differ between calls on one RAW when exiftool times out, and the box and crop
    then sit on another rendition than a different call's, so a fallback route is logged.
    """
    from modules.rendition import DecodeRoute
    from modules.thumbnails import open_oriented_rendition_for_ml

    img, route = open_oriented_rendition_for_ml(image_path)
    if route not in (DecodeRoute.DIRECT, DecodeRoute.RAW_JPG_FROM_RAW):
        logger.info("bird_species: %s decoded via fallback route %s", image_path, route.value)
    return img, route.value


class BioCLIPClassifier:
    """
    Zero-shot bird species classifier using BioCLIP 2 via OpenCLIP.

    Loads lazily on first call to classify(). Text embeddings for the candidate
    species list are pre-computed once per batch to avoid redundant encoding.

    Usage:
        classifier = BioCLIPClassifier()
        results = classifier.classify("/path/img.jpg", ["American Robin", "Mallard"])
        # → [("American Robin", 0.82), ("Mallard", 0.09)]
    """

    MODEL_ID = "hf-hub:imageomics/bioclip-2"

    def __init__(self, device: str = None):
        if device is None:
            # Only a local classifier needs torch here; the GPU-runner proxy passes "cpu".
            import torch

            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.device = device
        self.model = None
        self.preprocess = None
        self.tokenizer = None
        # Cache text embeddings when species list is stable across a batch
        self._cached_species_list: list[str] | None = None
        self._cached_text_features = None
        # Most-recent BioCLIP image embedding (768-d, L2-normalized) populated
        # as a side effect of classify() so BirdSpeciesRunner can persist it
        # without an extra forward pass: ``bioclip_2_image`` for a full frame,
        # ``bioclip_2_crop`` for a crop, per ``last_input_mode`` (#641).
        self.last_image_embedding = None
        self.last_input_mode: str | None = None
        # Optional YOLO bird detector used to crop to the bird before classifying.
        # ``_detector_state`` is one of: None (not yet resolved), "enabled",
        # "disabled" (unavailable / fail-open). ``last_bbox`` is populated as a
        # side effect of classify() so BirdSpeciesRunner can persist it.
        self.detector = None
        self._detector_state: str | None = None
        self.last_bbox: dict | None = None
        #: ``DecodeRoute`` value of the last ``classify`` decode; ``None`` if it failed (#870).
        self.last_decode_route: str | None = None
        # Crop-only helper for region mode; never loads a model.
        self._region_cropper = None

    def load_model(self):
        """Lazily load BioCLIP 2. Call once before running a batch."""
        if self.model is not None:
            return
        import open_clip
        logger.info("Loading BioCLIP 2 model (%s) on %s...", self.MODEL_ID, self.device)
        self.model, _, self.preprocess = open_clip.create_model_and_transforms(self.MODEL_ID)
        self.model = self.model.to(self.device).eval()
        self.tokenizer = open_clip.get_tokenizer(self.MODEL_ID)
        logger.info("BioCLIP 2 loaded.")

    def _get_text_features(self, species_names: list[str]):
        """Return cached (or freshly computed) normalized text embeddings."""
        import torch
        if species_names == self._cached_species_list and self._cached_text_features is not None:
            return self._cached_text_features
        prompts = [f"a photo of {name}, a bird species" for name in species_names]
        tokens = self.tokenizer(prompts).to(self.device)
        with torch.no_grad():
            text_features = self.model.encode_text(tokens)
            text_features = text_features / text_features.norm(dim=-1, keepdim=True)
        self._cached_species_list = species_names
        self._cached_text_features = text_features
        return text_features

    def _ensure_detector(self):
        """Resolve the optional bird detector once (lazy, fail-open).

        Returns the ``BirdDetector`` when enabled and available, else ``None``.
        On the first call it loads the YOLO model; if the detector is disabled in
        config or its dependencies/weights are unavailable,
        it is marked ``disabled`` and never retried per image.
        """
        if self._detector_state == "enabled":
            return self.detector
        if self._detector_state == "disabled":
            return None

        try:
            from modules.bird_detection import BirdDetector

            detector = BirdDetector(device=self.device)
            if not detector.enabled:
                logger.info("Bird detector disabled via config; classifying whole images.")
                self._detector_state = "disabled"
                return None
            detector.load_model()
            self.detector = detector
            self._detector_state = "enabled"
            return detector
        except Exception as exc:  # noqa: BLE001 — fail open to whole-image classify
            logger.warning(
                "Bird detector unavailable (%s); falling back to whole-image classification.",
                exc,
            )
            self._detector_state = "disabled"
            return None

    def _crop_region(self, img, region):
        """Crop ``img`` to a normalized region with the detector's configured padding."""
        from modules.bird_detection import BirdDetector

        if self._region_cropper is None:
            self._region_cropper = BirdDetector(device="cpu")
        w, h = img.size
        box = {"x1": int(round(region[0] * w)), "y1": int(round(region[1] * h)),
               "x2": int(round(region[2] * w)), "y2": int(round(region[3] * h))}
        return self._region_cropper.crop_to_box(img, box)

    def classify(
        self,
        image_path: str,
        candidate_species: list[str],
        threshold: float = 0.1,
        top_k: int = 1,
        region: tuple[float, float, float, float] | None = None,
        use_detector: bool = True,
    ) -> list[tuple[str, float]]:
        """
        Classify a single image against candidate_species.

        ``region`` (normalized display-space ``x1, y1, x2, y2``) classifies a padded crop of that
        region and skips the embedded detector; ``use_detector=False`` without a region
        classifies the whole frame. In both cases ``last_bbox`` stays ``None``: the caller owns
        the box (stage 5, #444).

        Returns:
            List of (species_name, confidence) tuples sorted by confidence descending,
            only including results strictly above threshold (#422), capped at top_k.
            Returns [] on error.
        """
        import torch

        self.load_model()
        self.last_image_embedding = None
        self.last_input_mode = None
        self.last_bbox = None
        self.last_decode_route = None
        #: ``None`` after a successful forward pass; the error text when ``[]`` means failure, not abstention.
        self.last_error = None
        try:
            # Display orientation, so detection, the crop, and the persisted bbox
            # coordinates all share it.
            img, self.last_decode_route = _decode_for_species(image_path)

            # Localize the bird and crop to its box before classifying. Falls back
            # to the whole image when the detector is unavailable or finds no bird.
            # Always set last_bbox so callers persist a scan outcome (never leave NULL
            # after bird_species classifies — including detector_unavailable).
            from modules.bird_detection import BBOX_NOT_DETECTED, bbox_scan_failed

            if region is not None or not use_detector:
                # Localization owns the box (stage 5, #444): crop to its region, or keep the
                # full frame when it found no bird. The embedded detector does not run.
                if region is not None:
                    img = self._crop_region(img, region)
            else:
                detector = self._ensure_detector()
                if detector is not None:
                    try:
                        box = detector.detect_best_box(img)
                        if box:
                            self.last_bbox = box
                            img = detector.crop_to_box(img, box)
                        else:
                            self.last_bbox = dict(BBOX_NOT_DETECTED)
                    except Exception as det_err:  # noqa: BLE001 — fall back to whole image
                        logger.debug("Bird detection failed for %s: %s", image_path, det_err)
                        self.last_bbox = bbox_scan_failed(f"detect_error: {det_err}")
                else:
                    self.last_bbox = bbox_scan_failed("detector_unavailable")
            self.last_input_mode = bioclip_input_mode(region, self.last_bbox)

            img_tensor = self.preprocess(img).unsqueeze(0).to(self.device)

            text_features = self._get_text_features(candidate_species)

            with torch.no_grad():
                img_features = self.model.encode_image(img_tensor)
                img_features = img_features / img_features.norm(dim=-1, keepdim=True)
                # Temperature-scaled cosine similarity → softmax probabilities
                logits = (img_features @ text_features.T) * 100
                probs = logits.softmax(dim=-1)[0].tolist()

            try:
                from modules.embeddings_extract import extract_bioclip_image_features

                self.last_image_embedding = extract_bioclip_image_features(img_features)
            except Exception as emb_err:  # noqa: BLE001 — best-effort side effect
                logger.debug("BioCLIP embedding extraction failed: %s", emb_err)

            results = sorted(
                zip(candidate_species, probs),
                key=lambda x: -x[1],
            )
            return [
                (name, round(prob, 4))
                for name, prob in results
                if prob > threshold
            ][:top_k]
        except Exception as exc:
            logger.error("BioCLIP classify error for %s: %s", image_path, exc)
            self.last_error = str(exc)[:200]
            return []


def new_bioclip_classifier():
    """``BioCLIPClassifier``, or its GPU-runner proxy when ``gpu_runner.phases.bird_species`` is remote."""
    from modules.remote_gpu.client import phase_is_remote

    if phase_is_remote("bird_species"):
        from modules.remote_gpu.client import ready_client
        from modules.remote_gpu.proxies import RemoteBioCLIPClassifier

        return RemoteBioCLIPClassifier(ready_client("bird_species"))
    return BioCLIPClassifier()


class BirdSpeciesRunner:
    """
    Runs bird species classification in a background thread.

    Follows the same interface as TaggingRunner (start_batch / get_status / stop).
    Only images that already have the 'birds' keyword are processed.
    """

    def __init__(self):
        self.stop_event = threading.Event()
        self.classifier: BioCLIPClassifier | None = None
        self.model_lease = ModelLease(self._drop_models)

        self.is_running = False
        self.log_history: list[str] = []
        self.status_message = "Idle"
        self._thread: threading.Thread | None = None
        self.current_count = 0
        self.total_count = 0

    def _drop_models(self) -> None:
        """Forget a local BioCLIP (its bird detector goes with it). A GPU-runner proxy stays."""
        if isinstance(self.classifier, BioCLIPClassifier) and not getattr(type(self.classifier), "runs_remotely", False):
            self.classifier = None

    def get_status(self):
        """Return (is_running, log_text, status_message, current_count, total_count)."""
        return self.is_running, "\n".join(self.log_history), self.status_message, self.current_count, self.total_count

    def stop(self):
        """Signal the running batch to stop after the current image."""
        self.stop_event.set()

    def _persist_bioclip_embedding(self, image_id: int) -> None:
        """Upsert the BioCLIP image embedding produced during the last classify.

        Best-effort: any DB or numpy error is logged at DEBUG and swallowed so
        embedding persistence never fails a bird-species job. No-op on
        non-Postgres engines (see ``db.update_image_embeddings_batch_for_space``).
        Gated by ``config.embeddings.persist_bioclip_image`` (default true).
        """
        if image_id is None or self.classifier is None:
            return
        vec = getattr(self.classifier, "last_image_embedding", None)
        if vec is None:
            return
        try:
            from modules import config as _cfg
            from modules import db as _db
            from modules.embedding_spaces import BIOCLIP_CROP_SPACE_CODE, BIOCLIP_IMAGE_SPACE_CODE

            # Full frames and crops never share a space (#641). An unknown mode cannot be placed.
            space = {
                "full_frame": BIOCLIP_IMAGE_SPACE_CODE,
                "region": BIOCLIP_CROP_SPACE_CODE,
                "detector_crop": BIOCLIP_CROP_SPACE_CODE,
            }.get(getattr(self.classifier, "last_input_mode", None))
            if space is None:
                logger.debug("bird_species: no input mode for image_id=%s; embedding not persisted", image_id)
                return
            emb_section = _cfg.get_config_section('embeddings') or {}
            if not bool(emb_section.get('persist_bioclip_image', True)):
                return
            versions = emb_section.get('model_versions') or {}
            model_version = versions.get(space) or getattr(
                self.classifier, "MODEL_ID", None
            )
            _db.update_image_embeddings_batch_for_space(
                space,
                [(image_id, vec, model_version)],
            )
        except Exception as exc:  # noqa: BLE001 — best-effort
            logger.debug(
                "bird_species: BioCLIP embedding upsert failed for image_id=%s: %s",
                image_id,
                exc,
            )

    def start_batch(
        self,
        input_path: str,
        job_id: int = None,
        candidate_species: list[str] = None,
        threshold: float | None = None,
        top_k: int = 1,
        overwrite: bool = False,
        resolved_image_ids: list[int] = None,
    ) -> str:
        """Start classification in a background thread. Returns 'Started' or error string.

        ``threshold=None`` uses ``bird_species.min_confidence`` (#422).
        """
        if self.is_running:
            return "Error: Already running."
        if threshold is None:
            threshold = min_confidence()

        self.is_running = True
        self.log_history = []
        self.status_message = "Starting..."
        self.current_count = 0
        self.total_count = 0

        if job_id is None:
            from modules import db as _db
            job_id = _db.create_job(input_path or "BIRD_SPECIES")

        def target():
            from modules.pipeline import safe_runner_thread
            def target_wrapper():
                try:
                    from modules.pipeline_diagnostics import phase_timer
                    with phase_timer("BirdSpeciesRunner.batch", job_id):
                        self._run_batch_internal(
                            input_path, candidate_species, threshold, top_k,
                            overwrite, job_id=job_id, resolved_image_ids=resolved_image_ids,
                        )
                except Exception:
                    self.status_message = "Failed"
                    raise
                finally:
                    if "Error" in self.status_message:
                        self.status_message = "Failed"
                    elif not self.status_message.startswith("Done"):
                        self.status_message = "Done"

            safe_runner_thread(self, job_id, target_wrapper)

        self._thread = threading.Thread(target=target, name="bird-species-runner", daemon=True)
        self._thread.start()
        return "Started"

    def _process_authority_species(self,row,species_list,threshold,top_k,*,refresh=False):
        from modules.localization_authority_worker import observe_source
        from modules.localization_species import CPU_ACTIONS,SpeciesStore

        conn=db.get_connector()
        if not hasattr(conn,'query_one'):
            return None
        try:
            ctl=conn.query_one('SELECT mode FROM localization_authority_control WHERE id=1') or {}
            state=conn.query_one("SELECT (localization_species_input(?)->>'managed')::boolean AS managed",(int(row['id']),)) or {}
        except Exception:
            # Unknown authority state: the legacy writers still refuse managed images.
            logger.warning('bird_species: authority state unavailable; using the legacy path', exc_info=True)
            return None
        try:
            if ctl.get('mode')!='active':
                return (0,1) if state.get('managed') else None
            source=observe_source(row['file_path'])
            store=SpeciesStore(conn)
            work=store.observe(int(row['id']),source_observation=source)
            if not work or work['status']=='completed':
                return 0,1
            claim=store.claim_next(image_id=int(row['id']))
            if not claim:
                return 0,1
            if claim['action'] in CPU_ACTIONS:
                store.publish(claim,source_observation=source)
                return 0,1
        except Exception:
            logger.exception('bird_species: authority admission unavailable')
            return 0,1
        finished=threading.Event()
        def renew():
            while not finished.wait(20):
                if not store.renew(claim):
                    return
        heartbeat=threading.Thread(target=renew,name='species-lease',daemon=True)
        heartbeat.start()
        try:
            selected=claim['input_state']['semantic']['selection']
            choice=({'mode':'region','region':selected['region']} if selected else species_input_for_image(int(row['id'])))
            from modules.bird_detection import embedded_detector_enabled
            if not selected and not embedded_detector_enabled():
                choice=stored_box_input(int(row['id']),choice)
            path=_resolve_inference_path(row,row['file_path'])
            predictions=self.classifier.classify(path,species_list,threshold=threshold,top_k=top_k,
                                                 region=choice.get('region'),use_detector=choice['mode']=='legacy')
            error=getattr(self.classifier,'last_error',None)
            if error:
                store.fail(claim,error)
                return 0,1
            # No bird box: abstain instead of a whole-frame species, keep the embedding (#869, E1).
            no_box=no_box_outcome(choice,self.classifier)
            if no_box=='transient':
                bbox=getattr(self.classifier,'last_bbox',None) or {}
                detail=(bbox.get('error') if choice['mode']=='legacy'
                        else 'stored_box_lookup_failed' if choice.get('lookup_failed') else 'stored_box_unavailable')
                store.fail(claim,f'no_bird_box_transient: {detail}')
                return 0,1
            if no_box=='no_box':
                predictions=[]
            vec=getattr(self.classifier,'last_image_embedding',None)
            mode=getattr(self.classifier,'last_input_mode',None)
            space={'full_frame':'bioclip_2_image','region':'bioclip_2_crop','detector_crop':'bioclip_2_crop'}.get(mode)
            if space is None:
                raise ValueError('species classifier did not identify its embedding input')
            from modules import config
            emb=config.get_config_section('embeddings') or {}
            version=(emb.get('model_versions') or {}).get(space) or getattr(self.classifier,'MODEL_ID','authority-species/1')
            published=store.publish(claim,predictions=predictions,embedding=vec,space_code=space,
                                    model_version=version,source_observation=observe_source(row['file_path']),
                                    no_match_reason='no_bird_box' if no_box=='no_box' else 'no_species_match')
            return (1,0) if published and predictions else (0,1)
        except Exception as exc:
            store.fail(claim,type(exc).__name__)
            logger.exception('bird_species: atomic authority publication failed')
            return 0,1
        finally:
            finished.set()
            heartbeat.join(timeout=1)

    def _process_bird_species_image_row(
        self,
        row,
        *,
        species_list,
        threshold,
        top_k,
        phase_code,
        log,
        refresh: bool = False,
    ):
        """Classify one bird-tagged image. Returns (processed_delta, skipped_delta).

        ``refresh`` (an explicit ``overwrite`` run) lets an abstention remove the image's stale
        ``species:*`` keywords; otherwise existing species results are preserved.
        """
        managed=self._process_authority_species(row,species_list,threshold,top_k,refresh=refresh)
        if managed is not None:
            return managed
        file_path = row["file_path"]
        inference_path = _resolve_inference_path(row, file_path)

        if not inference_path or not os.path.exists(inference_path):
            try:
                from modules.bird_detection import bbox_scan_failed

                write_legacy_bird_bbox(int(row["id"]), bbox_scan_failed("file_missing"))
            except Exception:
                logger.warning(
                    "bird_species: bird_bbox persist failed for image_id=%s",
                    row.get("id"),
                    exc_info=True,
                )
            db.set_image_phase_status(
                row["id"],
                phase_code,
                "skipped",
                skip_reason="file_missing",
                skipped_by="bird_species_runner",
                executor_version=BIRD_SPECIES_RUNNER_VERSION,
            )
            log(f"Skipped (file not found): {os.path.basename(file_path)}", "WARNING")
            return 0, 1

        choice = species_input_for_image(int(row["id"])) if use_regions_enabled() else {"mode": "legacy"}
        from modules.bird_detection import embedded_detector_enabled

        if choice["mode"] == "legacy" and not embedded_detector_enabled():
            choice = stored_box_input(int(row["id"]), choice)
        if choice.get("exclusion_reason"):
            logger.info("bird_species: legacy inference image_id=%s run_id=%s region_id=%s exclusion=%s",
                        row["id"], choice.get("run_id"), choice.get("region_id"), choice["exclusion_reason"])
        try:
            predictions = self.classifier.classify(
                inference_path, species_list, threshold=threshold, top_k=top_k,
                region=choice.get("region"), use_detector=choice["mode"] == "legacy",
            )

            try:
                self._persist_bioclip_embedding(row["id"])
            except Exception:
                logger.debug(
                    "bird_species: BioCLIP embedding persist failed for image_id=%s",
                    row.get("id"),
                    exc_info=True,
                )

            # classify() always sets last_bbox (box, not-detected, or scan-failed). In region
            # mode the selection already projects ``bird_bbox`` (modules/localization_selection.py,
            # its only writer), so nothing is written here.
            bbox = getattr(self.classifier, "last_bbox", None)
            if choice["mode"] == "legacy":
                if bbox is not None:
                    try:
                        write_legacy_bird_bbox(int(row["id"]), bbox)
                    except Exception:
                        logger.warning(
                            "bird_species: bird_bbox persist failed for image_id=%s",
                            row.get("id"),
                            exc_info=True,
                        )
                else:
                    logger.warning(
                        "bird_species: classify left last_bbox unset for image_id=%s",
                        row.get("id"),
                    )

            # No bird box: never store a species from the whole frame (#869). The embedding above
            # is kept (E1); a box we could not look up right now is retried, not abstained.
            no_box = no_box_outcome(choice, self.classifier)
            if no_box == "transient":
                detail = ((bbox or {}).get("error") if choice["mode"] == "legacy"
                          else "stored_box_lookup_failed" if choice.get("lookup_failed") else "stored_box_unavailable")
                db.set_image_phase_status(
                    row["id"],
                    phase_code,
                    "failed",
                    error=f"no_bird_box_transient: {detail}",
                    executor_version=BIRD_SPECIES_RUNNER_VERSION,
                )
                log(f"{os.path.basename(file_path)}: no bird box yet ({detail}); will retry", "WARNING")
                return 0, 1
            if no_box == "no_box":
                predictions = []

            if predictions:
                from modules.bird_species_eligibility import build_bird_species_keyword_csv

                new_species_kws = [f"species:{name}" for name, _ in predictions]
                merged_str = build_bird_species_keyword_csv(
                    int(row["id"]),
                    legacy_csv=(row.get("keywords") or ""),
                    new_species=new_species_kws,
                )

                confidence_map = {
                    f"species:{name}".lower(): float(prob)
                    for name, prob in predictions
                }
                source = SOURCE_BIOCLIP_REGION if choice["mode"] == "region" else SOURCE_BIOCLIP
                source_map = {
                    f"species:{name}".lower(): source
                    for name, _ in predictions
                }
                db.update_image_keywords_for_image(
                    row["id"],
                    merged_str,
                    source="auto",
                    confidence_map=confidence_map,
                    source_map=source_map,
                    scope="species",
                )
                db.set_image_phase_status(
                    row["id"],
                    phase_code,
                    "done",
                    executor_version=BIRD_SPECIES_RUNNER_VERSION,
                )
                mode = "" if choice["mode"] == "legacy" else f" [{choice['mode']}]"
                log(f"{os.path.basename(file_path)}: {', '.join(new_species_kws)}{mode}")
                return 1, 0

            from modules.bird_species_eligibility import (
                BIRD_SPECIES_NO_BOX_SKIP_REASON,
                BIRD_SPECIES_NO_MATCH_SKIP_REASON,
                build_bird_species_keyword_csv,
                mark_species_exhausted,
            )

            # Only a real abstention clears a stale label; a classify failure also returns [].
            if refresh and getattr(self.classifier, "last_error", "unknown") is None:
                existing = row.get("keywords") or ""
                cleared = build_bird_species_keyword_csv(int(row["id"]), legacy_csv=existing, new_species=[])
                if "species:" in (db.get_resolved_image_keywords(int(row["id"]), legacy_fallback=existing,
                                                                 hide_internal=False) or "").lower():
                    db.update_image_keywords_for_image(row["id"], cleared, source="auto", scope="species")
            reason = BIRD_SPECIES_NO_BOX_SKIP_REASON if no_box == "no_box" else BIRD_SPECIES_NO_MATCH_SKIP_REASON
            mark_species_exhausted(int(row["id"]), skip_reason=reason)
            what = "no bird box" if no_box == "no_box" else "no species above threshold"
            log(f"{os.path.basename(file_path)}: {what} (bird_species IPS skipped / {reason})")
            return 0, 1

        except Exception as exc:
            try:
                from modules.bird_detection import bbox_scan_failed

                write_legacy_bird_bbox(
                    int(row["id"]), bbox_scan_failed(f"classify_error: {exc}")
                )
            except Exception:
                logger.warning(
                    "bird_species: bird_bbox persist failed for image_id=%s",
                    row.get("id"),
                    exc_info=True,
                )
            db.set_image_phase_status(
                row["id"],
                phase_code,
                "failed",
                error=str(exc),
                executor_version=BIRD_SPECIES_RUNNER_VERSION,
            )
            log(f"Error classifying {os.path.basename(file_path)}: {exc}", "ERROR")
            logger.exception("BirdSpeciesRunner error on %s", file_path)
            return 0, 1

    def _run_bbox_only_pass(self, rows: list, *, job_id, log) -> tuple[int, bool]:
        """Rescan ``rows`` with the detector alone. Returns ``(rescanned, stopped)``.

        Writes ``images.bird_bbox`` and nothing else — no BioCLIP, no keywords, no
        embeddings, no phase-status changes. The rows are already species-complete;
        only the box was missing.
        """
        from modules.events import event_manager

        # Borrow the classifier's cached detector without loading BioCLIP: it is
        # resolved lazily and independently of ``load_model``.
        from modules.remote_gpu.client import current_mode_or_none

        self.classifier = current_mode_or_none(self.classifier, "bird_species", BioCLIPClassifier)
        if not self.classifier:
            self.classifier = new_bioclip_classifier()
        detector = self.classifier._ensure_detector()
        if detector is None:
            log(
                f"Bird detector unavailable; leaving {len(rows)} images unscanned "
                f"(they stay queued for a later run).",
                "WARNING",
            )
            self.total_count -= len(rows)
            return 0, False

        log(f"Rescanning {len(rows)} images for bird box only (no re-classification).")
        rescanned = 0
        for row in rows:
            if self.stop_event.is_set():
                log("Stopped by user.", "WARNING")
                return rescanned, True
            if job_id and db.job_should_stop_processing(job_id):
                self.stop_event.set()
                log("Paused (job status).", "WARNING")
                return rescanned, True

            bbox = scan_bird_bbox_only(row, detector)
            try:
                if write_legacy_bird_bbox(int(row["id"]), bbox):
                    rescanned += 1
            except Exception:
                logger.warning(
                    "bird_species: bird_bbox persist failed for image_id=%s",
                    row.get("id"),
                    exc_info=True,
                )

            self.current_count += 1
            if self.current_count % 5 == 0:
                event_manager.broadcast_threadsafe("job_progress", {
                    "job_id": job_id,
                    "job_type": "bird_species",
                    "current": self.current_count,
                    "total": self.total_count,
                })
        return rescanned, False

    def _run_batch_internal(
        self,
        input_path: str,
        candidate_species: list[str] | None,
        threshold: float,
        top_k: int,
        overwrite: bool,
        job_id: int = None,
        resolved_image_ids: list[int] | None = None,
    ):
        from modules import db
        from modules.events import event_manager
        from modules.run_log import runner_emit

        def log(msg: str, level: str = "INFO") -> None:
            runner_emit(self.log_history, job_id, msg, level, phase="bird_species")

        self.stop_event.clear()
        log(f"Starting bird species classification on {input_path or 'Selected Images'}...")
        self.status_message = "Running..."

        if job_id:
            db.update_job_status(job_id, "running")
            event_manager.broadcast_threadsafe("job_started", {
                "job_id": job_id,
                "job_type": "bird_species",
                "input_path": input_path,
            })

        # --- Load candidate species list ---
        species_list = candidate_species or _load_default_species()
        if not species_list:
            log(
                "Error: No candidate species list available. "
                "Add species to data/bird_species_list.txt or pass candidate_species.",
                "ERROR",
            )
            self.status_message = "Error: no species list"
            if job_id:
                db.update_job_status(job_id, "failed")
            return

        log(f"Using {len(species_list)} candidate species.")

        def load_classifier() -> bool:
            """Load BioCLIP lazily. Returns False (and fails the job) on error.

            Deferred until after the work partition so a batch that only needs a bird-box
            rescan never pays for the BioCLIP model load.
            """
            from modules.remote_gpu.client import current_mode_or_none

            self.classifier = current_mode_or_none(self.classifier, "bird_species", BioCLIPClassifier)
            if self.classifier:
                return True
            try:
                log("Loading BioCLIP 2 model (first run may take a while)...")
                self.classifier = new_bioclip_classifier()
                self.classifier.load_model()
                log("Model loaded.")
                return True
            except ImportError:
                log("Error: open_clip not installed. Run: pip install open_clip_torch", "ERROR")
                self.status_message = "Error: open_clip not installed"
                if job_id:
                    db.update_job_status(job_id, "failed")
                return False
            except Exception as exc:
                log(f"Error loading BioCLIP 2: {exc}", "ERROR")
                self.status_message = "Error loading model"
                if job_id:
                    db.update_job_status(job_id, "failed")
                return False

        # --- Fetch images that have "birds" keyword ---
        log("Querying images with 'birds' keyword...")
        all_images = db.get_images_with_keyword(
            folder_path=input_path,
            keyword="birds",
            resolved_image_ids=resolved_image_ids,
        )
        log(f"Found {len(all_images)} bird-tagged images.")

        if not all_images:
            # Check if reason for empty set is because Tagging hasn't run at all
            if resolved_image_ids:
                log("No images with 'birds' keyword found in selection. Ensure the Tagging phase has completed first.", "WARNING")
            else:
                log("No images with 'birds' keyword found in folder. Ensure images are tagged first.", "WARNING")
            
            self.status_message = "Done (no bird images)"
            if job_id:
                db.update_job_status(job_id, "completed")
                event_manager.broadcast_threadsafe("job_completed", {"job_id": job_id, "status": "completed"})
            return

        # --- Partition: full classification vs bird-box-only rescan (unless overwrite) ---
        # The bird box is a product of this phase, so an image whose species work is done
        # (or exhausted) but that never got a box still owes work. Those need the detector
        # only — re-running BioCLIP would rewrite species keywords for no reason.
        #
        # The bbox branch is decided from the row's own column plus a species-only
        # completeness check, not from ``explain_phase_run_decision``: IPS-``skipped`` rows
        # (the ``no_species_match`` path) short-circuit at ``already_skipped_current_executor``
        # before data validation, so a policy-based split would leave exhausted images
        # unrepairable while ``get_phase_incomplete_sql`` kept advertising them as work.
        bbox_only: list = []
        if not overwrite:
            from modules.bird_detection import bbox_needs_scan, embedded_detector_enabled
            from modules.phases import PhaseCode
            from modules.phases_policy import explain_phase_run_decision

            filtered = []
            skipped_policy = 0
            # With the embedded detector retired (#638) a missing box is localization's work, not ours.
            rescan_boxes = embedded_detector_enabled()
            for row in all_images:
                if rescan_boxes and bbox_needs_scan(row.get("bird_bbox")) and db.is_image_bird_species_complete(
                    int(row["id"]), include_bbox=False
                ):
                    bbox_only.append(row)
                    continue
                decision = explain_phase_run_decision(
                    int(row["id"]),
                    PhaseCode.BIRD_SPECIES,
                    current_executor_version=BIRD_SPECIES_RUNNER_VERSION,
                    force_run=False,
                )
                if decision.get("should_run"):
                    filtered.append(row)
                else:
                    skipped_policy += 1
            if skipped_policy:
                log(
                    f"Skipping {skipped_policy} bird images already current "
                    f"(use overwrite=true to re-classify)."
                )
            all_images = filtered

        self.total_count = len(all_images) + len(bbox_only)
        self.current_count = 0

        if self.total_count == 0:
            log("All bird images already classified.")
            self.status_message = "Done (all already classified)"
            if job_id:
                db.update_job_status(job_id, "completed")
                event_manager.broadcast_threadsafe("job_completed", {"job_id": job_id, "status": "completed"})
            return

        processed = 0
        skipped = 0
        rescanned = 0

        # --- Bird-box-only rescan pass (no BioCLIP, no keyword writes) ---
        if bbox_only:
            rescanned, stopped = self._run_bbox_only_pass(
                bbox_only, job_id=job_id, log=log
            )
            if stopped:
                all_images = []

        if all_images and not load_classifier():
            return

        if all_images:
            log(f"Classifying {len(all_images)} images...")

        # Track phase status for each image
        phase_code = "bird_species"

        for row in all_images:
            if self.stop_event.is_set():
                log("Stopped by user.", "WARNING")
                break
            if job_id and db.job_should_stop_processing(job_id):
                self.stop_event.set()
                log("Paused (job status).", "WARNING")
                break

            processed_delta, skipped_delta = self._process_bird_species_image_row(
                row,
                species_list=species_list,
                threshold=threshold,
                top_k=top_k,
                phase_code=phase_code,
                log=log,
                refresh=overwrite,
            )
            processed += processed_delta
            skipped += skipped_delta

            self.current_count += 1
            if self.current_count % 5 == 0:
                event_manager.broadcast_threadsafe("job_progress", {
                    "job_id": job_id,
                    "job_type": "bird_species",
                    "current": self.current_count,
                    "total": self.total_count,
                })

        rescan_note = f", Box rescanned: {rescanned}" if rescanned else ""
        log(f"Done. Classified: {processed}, Skipped: {skipped}{rescan_note}")
        self.status_message = f"Done ({processed} classified, {skipped} skipped)"

        if job_id:
            if self.stop_event.is_set() or db.job_should_stop_processing(job_id):
                try:
                    db.reconcile_stale_running_phases_for_jobs(
                        [job_id],
                        error_message=db.GRACEFUL_PAUSE_MSG,
                        in_flight_to="not_started",
                    )
                except Exception:
                    logger.exception("bird_species: reconcile after stop failed (job_id=%s)", job_id)
                j = db.get_job(job_id)
                st = (j.get("status") or "").strip().lower() if j else ""
                if st == "running":
                    try:
                        db.update_job_status(job_id, "paused", "\n".join(self.log_history))
                    except Exception:
                        pass
                event_manager.broadcast_threadsafe(
                    "job_completed",
                    {"job_id": job_id, "status": (j or {}).get("status") or "paused"},
                )
            else:
                db.update_job_status(job_id, "completed")
                event_manager.broadcast_threadsafe("job_completed", {
                    "job_id": job_id,
                    "status": "completed",
                })
