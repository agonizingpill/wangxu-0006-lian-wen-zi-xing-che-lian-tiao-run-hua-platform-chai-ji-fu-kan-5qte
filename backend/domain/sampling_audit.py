"""Sample-audit rounds: re-check model-passed runs for missed defects.

Only runs scored as normal (``routine``) are torn down here; the anomaly chain
(``tear_down`` -> ``reviewed`` -> ``sealed``) is untouched.  A lead locks the
submission roster for one lubrication batch; runs submitted afterwards belong
to a later round.  Every rostered run must finish scoring before an unbiased
draw of up to three routine runs is made, and the round only reports once every
drawn sample has been torn down and judged defective or sound.
"""
import hashlib
import random

from pydantic import BaseModel, Field

from core.errors import DomainError
from core.jobs import enqueue
from domain.bench_policy import SAMPLE_DRAW_SIZE, Phase
from domain.tear_down import cause
from domain.torque_log import run_record

OPEN_STATUSES = ("locked", "drawing")


class SampleTeardownReading(BaseModel):
    tag: str = Field(min_length=3, max_length=50, pattern=r"^[A-Z][A-Z0-9-]+$")
    witness_mark: str = Field(min_length=3, max_length=120)
    bearing_play_um: float = Field(ge=0, le=1000)
    race_dry: bool
    observation: str = Field(min_length=8, max_length=500)


def _batch_lock_key(batch: str) -> int:
    """Stable per-batch advisory-lock id so concurrent draws share one lock."""
    digest = hashlib.sha256(batch.encode()).hexdigest()
    return int(digest[:8], 16)


def open_round(conn, batch: str, *, lock: bool = False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM sampling_rounds WHERE lubricant_batch=%s "
        f"AND status = ANY(%s) ORDER BY id{clause}",
        (batch, list(OPEN_STATUSES)),
    ).fetchone()


def _rostered_runs(conn, round_id):
    return conn.execute(
        """
        SELECT r.*, j.status AS job_status, j.error AS job_error
        FROM sampling_roster s
        JOIN torque_runs r ON r.code = s.run_code
        JOIN jobs j ON j.id = r.job_id
        WHERE s.round_id=%s ORDER BY r.code
        """,
        (round_id,),
    ).fetchall()


def _retry_pending_scoring(conn, runs):
    """Re-queue rostered runs that never reached a verdict on their original run."""
    retried = []
    for run in runs:
        if run["phase"] != Phase.QUEUED:
            continue
        if run["job_status"] == "queued":
            continue
        job = enqueue(conn, "grade_torque_profile", {"code": run["code"]})
        conn.execute("UPDATE torque_runs SET job_id=%s WHERE code=%s", (job["id"], run["code"]))
        retried.append({"run_code": run["code"], "retry_job_id": job["id"], "previous_error": run["job_error"]})
    return retried


def lock_roster(conn, batch: str, actor: str):
    """Freeze the submission list of a lubrication batch as one audit round."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_batch_lock_key(batch),))
    existing = open_round(conn, batch, lock=True)
    if existing is not None:
        return {"round": existing, "roster": _rostered_runs(conn, existing["id"]),
                "retried": [], "already_locked": True}

    candidates = conn.execute(
        "SELECT code FROM torque_runs WHERE lubricant_batch=%s ORDER BY code",
        (batch,),
    ).fetchall()
    if not candidates:
        raise DomainError(404, "No submitted runs for this lubrication batch")

    round_row = conn.execute(
        "INSERT INTO sampling_rounds(lubricant_batch,status,locked_by) VALUES (%s,'locked',%s) RETURNING *",
        (batch, actor),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO sampling_roster(round_id,run_code) VALUES (%s,%s)",
            [(round_row["id"], row["code"]) for row in candidates],
        )
    rostered = _rostered_runs(conn, round_row["id"])
    retried = _retry_pending_scoring(conn, rostered)
    return {"round": round_row, "roster": rostered, "retried": retried, "already_locked": False}


def draw_samples(conn, batch: str, actor: str):
    """Wait for full scoring, then uniformly draw up to three normal runs."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_batch_lock_key(batch),))
    round_row = open_round(conn, batch, lock=True)
    if round_row is None:
        raise DomainError(404, "Lock the submission roster before drawing samples")
    if round_row["status"] == "drawing":
        # Two people submitting at once must produce a single draw sheet.
        return _round_detail(conn, round_row, redrawn=False)

    rostered = _rostered_runs(conn, round_row["id"])
    pending = [run["code"] for run in rostered if run["phase"] == Phase.QUEUED]
    if pending:
        raise DomainError(
            409,
            "Roster runs are still awaiting scoring; retry the failed jobs first: "
            + ",".join(pending),
        )

    normal_runs = [run for run in rostered if run["phase"] == Phase.ROUTINE]
    if not normal_runs:
        round_row = conn.execute(
            """
            UPDATE sampling_rounds SET status='empty', completed_at=now()
            WHERE id=%s RETURNING *
            """,
            (round_row["id"],),
        ).fetchone()
        return _round_detail(conn, round_row, redrawn=True)

    picks = random.sample(normal_runs, min(SAMPLE_DRAW_SIZE, len(normal_runs)))
    for run in picks:
        # Original verdict and finding stay in place; sampled is an audit overlay.
        conn.execute("UPDATE torque_runs SET phase=%s WHERE code=%s", (Phase.SAMPLED.value, run["code"]))
    round_row = conn.execute(
        """
        UPDATE sampling_rounds
        SET status='drawing', drawn_at=now(), sample_size=%s
        WHERE id=%s RETURNING *
        """,
        (len(picks), round_row["id"]),
    ).fetchone()
    return _round_detail(conn, round_row, redrawn=True)


def record_sample_teardown(conn, code: str, body: SampleTeardownReading, actor: str):
    run = run_record(conn, code)
    # A run can appear on several historical rosters; resolve the active round of its batch.
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_batch_lock_key(run["lubricant_batch"]),))
    round_row = open_round(conn, run["lubricant_batch"], lock=True)
    if round_row is None:
        raise DomainError(409, "No open sampling round for this lubrication batch")
    on_roster = conn.execute(
        "SELECT 1 FROM sampling_roster WHERE round_id=%s AND run_code=%s",
        (round_row["id"], code),
    ).fetchone()
    if on_roster is None:
        raise DomainError(404, "Run is not on the active sampling roster")
    if round_row["status"] != "drawing":
        raise DomainError(409, "Samples can only be inspected after the draw sheet is issued")
    run = conn.execute("SELECT * FROM torque_runs WHERE code=%s FOR UPDATE", (code,)).fetchone()
    if run["phase"] != Phase.SAMPLED:
        raise DomainError(409, "Only runs drawn on the audit sheet require a sample teardown")

    judged_cause = cause(body)
    defective = judged_cause.value != "source_unconfirmed"
    record = conn.execute(
        """
        INSERT INTO sample_teardowns(run_code,round_id,tag,witness_mark,bearing_play_um,race_dry,
            observation,likely_cause,defective,inspected_by)
        VALUES (%(code)s,%(round_id)s,%(tag)s,%(witness_mark)s,%(bearing_play_um)s,%(race_dry)s,
            %(observation)s,%(likely_cause)s,%(defective)s,%(actor)s) RETURNING *
        """,
        {**body.model_dump(), "code": code, "round_id": round_row["id"],
         "likely_cause": judged_cause.value, "defective": defective, "actor": actor},
    ).fetchone()

    inspected = conn.execute(
        "SELECT count(*) AS done FROM sample_teardowns WHERE round_id=%s",
        (round_row["id"],),
    ).fetchone()["done"]
    if inspected >= round_row["sample_size"]:
        totals = conn.execute(
            "SELECT count(*) AS samples, count(*) FILTER (WHERE defective) AS defective "
            "FROM sample_teardowns WHERE round_id=%s",
            (round_row["id"],),
        ).fetchone()
        round_row = conn.execute(
            """
            UPDATE sampling_rounds
            SET status='completed', completed_at=now(), defective_count=%s
            WHERE id=%s RETURNING *
            """,
            (totals["defective"], round_row["id"]),
        ).fetchone()
    return {"teardown": record, "round": round_row,
            "inspected": inspected, "sample_size": round_row["sample_size"]}


def _round_detail(conn, round_row, *, redrawn):
    roster = _rostered_runs(conn, round_row["id"])
    samples = conn.execute(
        """
        SELECT t.*, r.lubricant_batch
        FROM sample_teardowns t JOIN torque_runs r ON r.code = t.run_code
        WHERE t.round_id=%s ORDER BY t.run_code
        """,
        (round_row["id"],),
    ).fetchall()
    sample_size = round_row["sample_size"] or len(samples)
    defective = round_row["defective_count"]
    ratio = (defective / sample_size) if sample_size else None
    return {
        "round": round_row,
        "redrawn": redrawn,
        "roster": roster,
        "samples": samples,
        "sample_defect_ratio": ratio,
        "has_sample": round_row["status"] != "empty",
    }


def round_detail(conn, batch: str):
    round_row = open_round(conn, batch)
    if round_row is None:
        history = conn.execute(
            "SELECT * FROM sampling_rounds WHERE lubricant_batch=%s ORDER BY id DESC LIMIT 1",
            (batch,),
        ).fetchone()
        if history is None:
            raise DomainError(404, "No sampling round for this lubrication batch")
        round_row = history
    return _round_detail(conn, round_row, redrawn=False)


def list_rounds(conn):
    return {"rounds": conn.execute(
        "SELECT * FROM sampling_rounds ORDER BY id DESC LIMIT 100"
    ).fetchall()}
