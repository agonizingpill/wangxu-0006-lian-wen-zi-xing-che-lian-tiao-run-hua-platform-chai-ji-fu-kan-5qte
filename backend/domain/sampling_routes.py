"""Lock submission rosters and draw unbiased audit samples per lubrication batch."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from core.access import allow
from core.db import transaction
from domain.bench_policy import Code
from domain.sampling_audit import draw_samples, list_rounds, lock_roster, round_detail

router = APIRouter(prefix="/sampling", tags=["润滑批抽样复勘"])


class BatchRequest(BaseModel):
    lubricant_batch: Code


@router.get("/rounds")
def all_rounds(_actor=Depends(allow())):
    with transaction() as conn:
        return list_rounds(conn)


@router.post("/rounds/lock")
def lock_batch(body: BatchRequest, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return lock_roster(conn, body.lubricant_batch, actor["username"])


@router.post("/rounds/draw")
def draw_batch(body: BatchRequest, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return draw_samples(conn, body.lubricant_batch, actor["username"])


@router.get("/rounds/{lubricant_batch}")
def get_round(lubricant_batch: Code, _actor=Depends(allow())):
    with transaction() as conn:
        return round_detail(conn, lubricant_batch)
