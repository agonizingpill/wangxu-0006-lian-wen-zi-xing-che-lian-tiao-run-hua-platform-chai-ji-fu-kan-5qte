"""Tear down drawn samples and judge whether the model missed a defect."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.sampling_audit import SampleTeardownReading, record_sample_teardown

router = APIRouter(prefix="/runs/{code}", tags=["抽样拆机"])


@router.post("/sample-teardown", status_code=201)
def tear_down_sample(code: str, body: SampleTeardownReading, actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return record_sample_teardown(conn, code, body, actor["username"])
