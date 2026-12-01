"""颁奖台视图：按颁奖批次核对哪些获奖者现在可以领证。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services import service_for

router = APIRouter(prefix="/api/award_batch", tags=["颁奖台"])


@router.get("/{batch_id}/view", response_model=dict)
def collection_view(batch_id: int) -> dict[str, Any]:
    service = service_for("award_batch")
    view = service.collection_view(batch_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"颁奖批次 {batch_id} 不存在或已归档")
    return view
