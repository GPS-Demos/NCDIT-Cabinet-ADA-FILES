#!/usr/bin/env python3
"""
Ada Compliance Engine - Unified Pipeline Service

Single FastAPI service deployable as extractor, renderer, or auditor.
Each request gets an isolated temp workspace that is cleaned up on completion.
"""

import asyncio
import logging
import os
import re
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from sanitize import sanitize_error

from lib.workspace import create_workspace
from lib.metadata import publish_step_event
from lib.storage import download_artifacts, upload_artifacts
from lib.runners.extract import run_extraction
from lib.runners.render import run_render
from lib.runners.audit import run_audit

try:
    from ada_analytics import PipelineAnalyticsCollector
    _HAS_ANALYTICS = True
except ImportError:
    _HAS_ANALYTICS = False

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

TENANT_ID = os.getenv("TENANT_ID", "")


def _sanitize_log(val: object) -> str:
    """Sanitize inputs before writing to logs, removing control characters and line separators."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", "", str(val))


_DOCUMENT_ID_RE = re.compile(r"[a-zA-Z0-9_()][a-zA-Z0-9_.\-()]{0,199}")
_PROCESS_ID_RE = re.compile(r"[a-zA-Z0-9_.\-]{1,128}")


def _validate_document_id(raw_id: str) -> str:
    """Validate document_id directly without path rewriting to prevent traversal."""
    if not isinstance(raw_id, str) or not _DOCUMENT_ID_RE.fullmatch(raw_id) or ".." in raw_id:
        raise HTTPException(status_code=400, detail="Invalid document ID format")
    return raw_id


def _read_report(path: Path) -> str | None:
    """Read a report file and return its contents as a string, or None if absent."""
    try:
        return path.read_text(encoding="utf-8") if path.exists() else None
    except Exception:
        return None

app = FastAPI(
    title="Ada Compliance Engine - Pipeline Service",
    description="Unified service for extract, render, and audit pipelines",
    version="2.0.0",
)


class PipelineRequest(BaseModel):
    document_id: str = Field(
        ...,
        min_length=1,
        max_length=200,
        pattern=r"^[a-zA-Z0-9_()][a-zA-Z0-9_.\-()]{0,199}$",
        description="Document identifier",
    )
    process_id: str | None = Field(
        None,
        min_length=1,
        max_length=128,
        pattern=r"^[a-zA-Z0-9_.\-]{1,128}$",
        description="Optional process identifier",
    )

    @field_validator("document_id", "process_id")
    @classmethod
    def _reject_parent_traversal(cls, v: str | None) -> str | None:
        if v is not None and ".." in v:
            raise ValueError("Identifier must not contain '..'")
        return v


@app.get("/health")
async def health_check():
    """Health check endpoint for Cloud Run."""
    return {"status": "healthy"}


@app.post("/extract")
async def do_extract(request: PipelineRequest):
    """Run the extraction pipeline on a single document."""
    document_id = _validate_document_id(request.document_id)
    try:
        await publish_step_event(document_id, "extract", "processing")

        with create_workspace(document_id) as ws:
            await download_artifacts(ws, ["source_pdf"])
            await asyncio.to_thread(run_extraction, ws)
            uploaded = await upload_artifacts(ws, [
                "extracted_json",
                "extracted_html",
                "summary_json",
                "quality_report_html",
            ])
            if _HAS_ANALYTICS:
                try:
                    collector = PipelineAnalyticsCollector(tenant_id=TENANT_ID)
                    collector.record_reports(document_id, {
                        "extracted": _read_report(ws.output_dir / f"{document_id}.json"),
                    })
                    collector.flush()
                except Exception:
                    logger.debug("Analytics error recording reports in /extract", exc_info=True)

        await publish_step_event(document_id, "extract", "completed", artifacts=list(uploaded.keys()))
        return {"status": "completed", "document_id": document_id, "outputs": uploaded}

    except HTTPException:
        raise
    except Exception as e:
        safe_err = _sanitize_log(sanitize_error(str(e)))
        logger.error("Extraction failed for %s: %s", _sanitize_log(document_id), safe_err)
        try:
            await publish_step_event(document_id, "extract", "failed", error=safe_err)
        except Exception:
            logger.error("Failed to publish failure event for %s", _sanitize_log(document_id))
        raise HTTPException(status_code=500, detail="An internal error occurred during extraction processing.")


@app.post("/render")
async def do_render(request: PipelineRequest):
    """Run the render pipeline on a single document."""
    document_id = _validate_document_id(request.document_id)
    try:
        await publish_step_event(document_id, "render", "processing")

        with create_workspace(document_id) as ws:
            artifacts = await download_artifacts(ws, [
                "source_pdf",
                "extracted_json",
            ])
            await asyncio.to_thread(run_render, ws, artifacts["extracted_json"])
            uploaded = await upload_artifacts(ws, ["rendered_html"])

        await publish_step_event(document_id, "render", "completed", artifacts=list(uploaded.keys()))
        return {"status": "completed", "document_id": document_id, "outputs": uploaded}

    except HTTPException:
        raise
    except Exception as e:
        safe_err = _sanitize_log(sanitize_error(str(e)))
        logger.error("Render failed for %s: %s", _sanitize_log(document_id), safe_err)
        try:
            await publish_step_event(document_id, "render", "failed", error=safe_err)
        except Exception:
            logger.error("Failed to publish failure event for %s", _sanitize_log(document_id))
        raise HTTPException(status_code=500, detail="An internal error occurred during render processing.")


@app.post("/audit")
async def do_audit(request: PipelineRequest):
    """Run the audit pipeline on a single document."""
    document_id = _validate_document_id(request.document_id)
    try:
        await publish_step_event(document_id, "audit", "processing")

        with create_workspace(document_id) as ws:
            artifacts = await download_artifacts(ws, [
                "source_pdf",
                "extracted_json",
                "rendered_html",
            ])
            await asyncio.to_thread(run_audit, ws, artifacts["extracted_json"], artifacts["rendered_html"])
            uploaded = await upload_artifacts(ws, ["audit_report"])
            if _HAS_ANALYTICS:
                try:
                    collector = PipelineAnalyticsCollector(tenant_id=TENANT_ID)
                    collector.record_reports(document_id, {
                        "audit": _read_report(ws.output_dir / f"{document_id}-audit-report.json"),
                        "fidelity": _read_report(ws.output_dir / "fidelity-report.json"),
                        "axe": _read_report(ws.output_dir / "axe-report.json"),
                    })
                    collector.flush()
                except Exception:
                    logger.debug("Analytics error recording reports in /audit", exc_info=True)

        await publish_step_event(document_id, "audit", "completed", artifacts=list(uploaded.keys()))
        return {"status": "completed", "document_id": document_id, "outputs": uploaded}

    except HTTPException:
        raise
    except Exception as e:
        safe_err = _sanitize_log(sanitize_error(str(e)))
        logger.error("Audit failed for %s: %s", _sanitize_log(document_id), safe_err)
        try:
            await publish_step_event(document_id, "audit", "failed", error=safe_err)
        except Exception:
            logger.error("Failed to publish failure event for %s", _sanitize_log(document_id))
        raise HTTPException(status_code=500, detail="An internal error occurred during audit processing.")


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8080))
    uvicorn.run(app, host="0.0.0.0", port=port)
