"""Read-only authenticated API for the QuantGrid AI organization ledger."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query

from Backend.application.agent_ledger import AgentLedger
from Backend.presentation.api.roles import require_roles

router = APIRouter(prefix="/api/ai-organization", tags=["AI Organization"])
_ALLOWED_ROLES = ("admin", "developer", "ops")


def _ledger() -> AgentLedger:
    configured = os.getenv("QUANTGRID_AGENT_LEDGER_PATH", "").strip()
    path = Path(configured) if configured else (
        Path(__file__).resolve().parents[2] / "data" / "agent_ledger.sqlite3"
    )
    return AgentLedger(path)


@router.get("/status")
def organization_status(_role: str = Depends(require_roles(*_ALLOWED_ROLES))):
    """Return actual local-ledger counts; never infer running agents from role inventory."""
    try:
        ledger = _ledger()
        tasks = ledger.list_tasks(limit=200)
        counts = {status: 0 for status in (
            "planned", "running", "blocked", "passed", "failed",
            "needs_owner_approval",
        )}
        for task in tasks:
            counts[task["status"]] = counts.get(task["status"], 0) + 1
        return {
            "status": "available",
            "source": "local_sqlite_agent_ledger",
            "task_counts": counts,
            "returned_tasks": len(tasks),
            "note": "Agent execution health is not inferred from task records.",
        }
    except (OSError, RuntimeError):
        raise HTTPException(status_code=503, detail="AI organization ledger unavailable")


@router.get("/tasks")
def organization_tasks(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _role: str = Depends(require_roles(*_ALLOWED_ROLES)),
):
    try:
        ledger = _ledger()
        return {"items": ledger.list_tasks(limit=limit, offset=offset), "limit": limit, "offset": offset}
    except (OSError, RuntimeError):
        raise HTTPException(status_code=503, detail="AI organization ledger unavailable")


@router.get("/tasks/{task_id}/events")
def organization_task_events(
    task_id: str,
    _role: str = Depends(require_roles(*_ALLOWED_ROLES)),
):
    try:
        ledger = _ledger()
        if ledger.get_task(task_id) is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return {"task_id": task_id, "events": ledger.list_events(task_id)}
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid task identifier")
    except (OSError, RuntimeError):
        raise HTTPException(status_code=503, detail="AI organization ledger unavailable")
