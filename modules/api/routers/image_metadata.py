"""API routes: custom metadata entries of photos (storage in modules/image_metadata.py).

Not mirrored on /public/api, because entries can hold private notes, positions and serial numbers.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AwareDatetime

from modules import image_metadata as store
from modules.api_models import (
    MetadataEntry,
    MetadataEntryBatchRequest,
    MetadataEntryBatchResponse,
    MetadataEntryDeleteResponse,
    MetadataEntryListResponse,
    MetadataEntryPatchRequest,
    MetadataEntryPutRequest,
    MetadataEntrySearchResponse,
    MetadataEntrySummaryResponse,
    MetadataSimilarRequest,
    MetadataSimilarResponse,
)

ImageId = Annotated[int, Path(ge=1, le=2_147_483_647)]
EntryId = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]
Kind = Annotated[str | None, Query(max_length=64, description="Only this kind")]
Source = Annotated[str | None, Query(max_length=128, description="Only this source")]
_CONFLICT = {409: {"description": "Conflict - the entry exists already or was changed since it was read"}}


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except store.EntryNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except store.EntryConflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except store.SearchTimeout as e:
        raise HTTPException(status_code=503, detail=str(e)) from None
    except store.PostgresRequired as e:
        raise HTTPException(status_code=501, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


def _json_param(text: str, name: str) -> object:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        raise ValueError(f"{name} isn't valid JSON") from None


class _MetadataRoute(APIRoute):
    """Answers 422 without repeating the input, which can be large or not valid in JSON (NaN, deep nesting)."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as e:
                errors = [{key: error[key] for key in ("type", "loc", "msg")} for error in e.errors()]
                raise HTTPException(status_code=422, detail=errors) from None

        return handle


def create_image_metadata_router() -> APIRouter:
    router = APIRouter(route_class=_MetadataRoute)

    # Plain functions: FastAPI runs them in its thread pool, so database work never blocks the server.

    @router.get(
        "/images/{image_id}/metadata",
        response_model=MetadataEntryListResponse,
        summary="List custom metadata entries of an image",
        description="Notes, descriptions, LLM and model output, vectors and EXIF/XMP dumps stored for one image. "
        "JSON fields are only returned with include_data, vectors only as their size.",
    )
    def list_image_metadata(image_id: ImageId, kind: Kind = None, source: Source = None, include_data: bool = False):
        with _http_errors():
            entries = store.list_entries(image_id, kind=kind, source=source, include_data=include_data)
        return {"image_id": image_id, "entries": entries}

    @router.put(
        "/images/{image_id}/metadata",
        response_model=MetadataEntry,
        summary="Create or replace a custom metadata entry of an image",
        description="The key is kind, source, name and version. The same key replaces the whole entry, a new version is "
        "stored beside the old one. Replacing an entry with source user needs expected_updated_at, otherwise 409.",
        responses=_CONFLICT,
    )
    def put_image_metadata(image_id: ImageId, request: MetadataEntryPutRequest):
        with _http_errors():
            return store.upsert_entry(image_id, **request.model_dump())

    @router.get(
        "/metadata",
        response_model=MetadataEntrySearchResponse,
        summary="Search custom metadata entries of all images",
        description="Newest first. Content is shortened to 1,000 characters.",
    )
    def search_metadata(
        kind: Kind = None,
        source: Source = None,
        name: Annotated[str | None, Query(max_length=128)] = None,
        version: Annotated[str | None, Query(max_length=64)] = None,
        text: Annotated[str | None, Query(max_length=1000, description="Part of the content, any case")] = None,
        contains: Annotated[
            str | None,
            Query(max_length=10_000, description='JSON object that the data must contain, e.g. {"label": "owl"}'),
        ] = None,
        include_data: bool = False,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    ):
        with _http_errors():
            entries, has_more = store.search(
                kind=kind, source=source, name=name, version=version, text=text,
                contains=_json_param(contains, "contains") if contains else None,
                include_data=include_data, limit=limit, offset=offset,
            )
        return {"entries": entries, "limit": limit, "offset": offset, "has_more": has_more}

    @router.get(
        "/metadata/summary",
        response_model=MetadataEntrySummaryResponse,
        summary="Count custom metadata entries by kind, source and version",
    )
    def get_metadata_summary():
        with _http_errors():
            return {"sets": store.summary()}

    @router.post(
        "/metadata/batch",
        response_model=MetadataEntryBatchResponse,
        summary="Create or replace many custom metadata entries",
        description="At most 500 entries, all or nothing. Entries with source user are refused.",
    )
    def put_metadata_batch(request: MetadataEntryBatchRequest):
        with _http_errors():
            return {"ids": store.upsert_entries(entry.model_dump() for entry in request.entries)}

    @router.post(
        "/metadata/similar",
        response_model=MetadataSimilarResponse,
        summary="Find images with similar custom vectors",
        description="Exact cosine search within one kind, source, name and version. Give entry_id, or embedding with "
        "source. For the built-in embedding spaces use the similarity endpoints.",
    )
    def find_similar_metadata(request: MetadataSimilarRequest):
        with _http_errors():
            return {"matches": store.similar(**request.model_dump())}

    @router.get(
        "/metadata/{entry_id}",
        response_model=MetadataEntry,
        summary="Get one custom metadata entry",
    )
    def get_metadata_entry(entry_id: EntryId, include_embedding: bool = False):
        with _http_errors():
            return store.get_entry(entry_id, include_embedding=include_embedding)

    @router.patch(
        "/metadata/{entry_id}",
        response_model=MetadataEntry,
        summary="Change content, data or provenance of a custom metadata entry",
        description="Fields that are left out stay as they are. Changing an entry with source user needs "
        "expected_updated_at, otherwise 409.",
        responses=_CONFLICT,
    )
    def patch_metadata_entry(entry_id: EntryId, request: MetadataEntryPatchRequest):
        changes = request.model_dump(exclude_unset=True)
        expected = changes.pop("expected_updated_at", None)
        with _http_errors():
            return store.update_entry(entry_id, changes, expected_updated_at=expected)

    @router.delete(
        "/metadata/{entry_id}",
        response_model=MetadataEntryDeleteResponse,
        summary="Delete a custom metadata entry",
        responses=_CONFLICT,
    )
    def delete_metadata_entry(
        entry_id: EntryId,
        expected_updated_at: Annotated[
            AwareDatetime | None, Query(description="Delete only if the entry still has this updated_at")
        ] = None,
    ):
        with _http_errors():
            store.delete_entry(entry_id, expected_updated_at=expected_updated_at)
        return {"deleted": True, "id": entry_id}

    return router
