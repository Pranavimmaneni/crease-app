"""GET /api/viz/samples: the 4 sample charts for the /dev/ui page. Admin only (plan v4 P-2).

L adds it in main.py: `from app.viz.router import router as viz_router` and `app.include_router(viz_router)`.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app.accounts import require_admin
from app.data.warehouse import page_warehouse
from app.viz import samples

router = APIRouter(prefix="/api/viz", dependencies=[Depends(require_admin)])


@router.get("/samples")
def sample_charts() -> dict:
    return {"charts": samples.charts(page_warehouse())}
