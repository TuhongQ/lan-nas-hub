"""Backup & sync jobs and execution history routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from app import db, security
from app.models import SyncJobCreate, SyncJobUpdate
from app.services import sync_engine

router = APIRouter(prefix="/api/sync", tags=["sync"], dependencies=[Depends(security.require_web_auth)])


@router.get("/jobs")
async def list_jobs() -> dict:
    jobs = db.list_sync_jobs()
    for j in jobs:
        j["is_running"] = sync_engine.is_job_running(j["id"])
    return {"jobs": jobs}


@router.post("/jobs")
async def create_job(body: SyncJobCreate) -> dict:
    job = db.create_sync_job(body.model_dump())
    job["is_running"] = False
    return {"job": job}


@router.put("/jobs/{job_id}")
async def update_job(job_id: str, body: SyncJobUpdate) -> dict:
    job = db.update_sync_job(job_id, body.model_dump(exclude_unset=True))
    if not job:
        raise HTTPException(status_code=404, detail="同步任务不存在")
    job["is_running"] = sync_engine.is_job_running(job_id)
    return {"job": job}


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str) -> dict:
    if sync_engine.is_job_running(job_id):
        raise HTTPException(status_code=409, detail="任务正在运行中，请先取消")
    ok = db.delete_sync_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="同步任务不存在")
    return {"ok": True}


@router.post("/jobs/{job_id}/run")
async def run_job(job_id: str, dry_run: bool = False) -> dict:
    try:
        run = sync_engine.start_sync_job(job_id, dry_run=dry_run)
        return {"run": run}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict:
    ok = sync_engine.cancel_sync_job(job_id)
    return {"ok": ok}


@router.get("/runs")
async def list_runs(job_id: Optional[str] = None, limit: int = 30) -> dict:
    return {"runs": db.list_sync_runs(job_id=job_id, limit=max(1, min(limit, 200)))}


@router.get("/runs/{run_id}")
async def get_run(run_id: str) -> dict:
    run = db.get_sync_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return {"run": run}
