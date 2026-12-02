-- 润滑批抽样复勘：只对模型判正常(routine)的跑次拆机，复核模型漏判。
-- 班长锁定送测名单后，新提交的跑次不属于本轮，自动归入下一次抽检。

CREATE TABLE sampling_rounds (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lubricant_batch text NOT NULL,
    status text NOT NULL CHECK (status IN ('locked','drawing','completed','empty')),
    locked_by text NOT NULL,
    locked_at timestamptz NOT NULL DEFAULT now(),
    drawn_at timestamptz,
    completed_at timestamptz,
    sample_size integer NOT NULL DEFAULT 0 CHECK (sample_size >= 0),
    defective_count integer NOT NULL DEFAULT 0 CHECK (defective_count >= 0),
    CHECK (defective_count <= sample_size)
);
-- 同一润滑批同时只允许一个未结束的抽签单；结束的轮次保留为历史。
CREATE UNIQUE INDEX sampling_rounds_one_open
    ON sampling_rounds(lubricant_batch) WHERE status IN ('locked','drawing');

CREATE TABLE sampling_roster (
    round_id bigint NOT NULL REFERENCES sampling_rounds(id),
    run_code text NOT NULL REFERENCES torque_runs(code),
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (round_id, run_code)
);

ALTER TABLE torque_runs
    DROP CONSTRAINT torque_runs_phase_check,
    ADD CONSTRAINT torque_runs_phase_check
    CHECK (phase IN ('queued','routine','tear_down','reviewed','sealed','sampled'));

CREATE TABLE sample_teardowns (
    run_code text PRIMARY KEY REFERENCES torque_runs(code),
    round_id bigint NOT NULL REFERENCES sampling_rounds(id),
    tag text NOT NULL UNIQUE,
    witness_mark text NOT NULL,
    bearing_play_um double precision NOT NULL CHECK (bearing_play_um BETWEEN 0 AND 1000),
    race_dry boolean NOT NULL,
    observation text NOT NULL CHECK (char_length(observation) >= 8),
    likely_cause text NOT NULL CHECK (likely_cause IN ('bearing_play','dry_race','surface_mark','source_unconfirmed')),
    defective boolean NOT NULL,
    inspected_by text NOT NULL,
    inspected_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sample_teardowns_round ON sample_teardowns(round_id);
