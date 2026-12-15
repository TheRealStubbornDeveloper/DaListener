from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .background_capture import BackgroundCapture, ListeningSettings
from .desktop import set_sign_in, sign_in_enabled
from .inbox_notes import CaptureNotes, NotesBusy


class StartupSetting(BaseModel):
    enabled: bool


class CaptureUpdate(BaseModel):
    kept: bool | None = None
    pinned: bool | None = None
    title: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=20)
    collection: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=20_000)
    summary: str | None = Field(default=None, max_length=20_000)
    trim_start: int | None = Field(default=None, ge=0)
    trim_end: int | None = Field(default=None, ge=0)


def capture_routes(capture: BackgroundCapture, capture_notes: CaptureNotes, require_session) -> APIRouter:
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_session)])
    inbox = capture.inbox

    async def call(operation, *args):
        try:
            return await asyncio.to_thread(operation, *args)
        except KeyError as exc:
            raise HTTPException(404, "Capture not found.") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/listening")
    async def listening(refresh: bool = False):
        status = await capture.refresh_inventory() if refresh else capture.status()
        return {**status, "start_at_sign_in": sign_in_enabled()}

    @router.put("/listening")
    async def configure(settings: ListeningSettings):
        try:
            status = capture.configure(settings)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {**status, "start_at_sign_in": sign_in_enabled()}

    @router.put("/listening/startup")
    async def startup(update: StartupSetting):
        await call(set_sign_in, update.enabled)
        return {"enabled": sign_in_enabled()}

    @router.get("/captures")
    async def captures(
        kept: bool = False, q: str = Query("", max_length=250), source: str = Query("", max_length=520),
        collection: str = Query("", max_length=120), since: float | None = None, before: float | None = None,
        offset: int = Query(0, ge=0),
    ):
        return await call(inbox.list, kept, q.strip(), source, collection, since, before, offset)

    @router.get("/captures/{capture_id}")
    async def detail(capture_id: str):
        return await call(inbox.detail, capture_id)

    @router.patch("/captures/{capture_id}")
    async def update(capture_id: str, request: CaptureUpdate):
        changes = request.model_dump(exclude_unset=True)
        changes = {key: value for key, value in changes.items() if value is not None or key.startswith("trim_")}
        if "tags" in changes:
            changes["tags"] = list(dict.fromkeys(tag.strip()[:60] for tag in changes["tags"] if tag.strip()))
        for field in ("title", "collection"):
            if field in changes:
                changes[field] = changes[field].strip()
        result = await call(inbox.update, capture_id, changes)
        capture.dirty.set()
        return result

    @router.delete("/captures/{capture_id}")
    async def discard(capture_id: str):
        await call(inbox.discard, capture_id)
        capture.dirty.set()
        return {"ok": True}

    @router.post("/captures/{capture_id}/finish", status_code=202)
    async def finish(capture_id: str):
        try:
            return await capture.finish_capture(capture_id)
        except KeyError as exc:
            raise HTTPException(404, "Capture not found.") from exc

    @router.post("/captures/{capture_id}/notes", status_code=202)
    async def notes(capture_id: str):
        try:
            return capture_notes.start(capture_id)
        except NotesBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, "Capture not found.") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/captures/{capture_id}/notes/status")
    async def note_status(capture_id: str):
        return capture_notes.status(capture_id)

    @router.get("/captures/{capture_id}/export")
    async def export(capture_id: str, markdown: bool = True):
        text = await call(inbox.export, capture_id, markdown)
        extension = "md" if markdown else "txt"
        return PlainTextResponse(text, headers={"Content-Disposition": f'attachment; filename="DaListener-capture.{extension}"'})

    return router
