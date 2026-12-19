CREATE TABLE IF NOT EXISTS public.jeonse_range_issues (
    m integer NOT NULL,
    district text NOT NULL,
    apt text NOT NULL,
    exact_area numeric NOT NULL CHECK (exact_area > 0),
    model_sha256 text NOT NULL CHECK (model_sha256 = '0913987a9a80060cd8d36635f576d399ca49a2d1941b1884de03977abc204f58'),
    data_sha256 text NOT NULL,
    code_sha256 text NOT NULL,
    source_sha256 text NOT NULL,
    issued_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    source_end integer GENERATED ALWAYS AS (m-2) STORED,
    target_start integer GENERATED ALWAYS AS (m+1) STORED,
    target_end integer GENERATED ALWAYS AS (m+3) STORED,
    issue_kind text NOT NULL DEFAULT 'prospective' CHECK (issue_kind = 'prospective'),
    complex_id text,
    inputs real[] NOT NULL CHECK (cardinality(inputs)=22),
    n integer NOT NULL CHECK (n>=3),
    cur double precision NOT NULL CHECK (cur>0),
    raw double precision[] NOT NULL CHECK (cardinality(raw)=5),
    offsets double precision[],
    adjusted double precision[],
    calibration_status text NOT NULL,
    exclusion text,
    beta_eligible boolean GENERATED ALWAYS AS (exclusion IS NULL) STORED,
    PRIMARY KEY (m,district,apt,exact_area,model_sha256,data_sha256,code_sha256),
    CONSTRAINT jeonse_range_scoring_key UNIQUE (m,district,apt,exact_area),
    CHECK ((calibration_status='raw_only' AND offsets IS NULL AND adjusted IS NULL)
        OR (calibration_status='calibrated' AND offsets IS NOT NULL AND adjusted IS NOT NULL
            AND cardinality(offsets)=5 AND cardinality(adjusted)=5))
);

CREATE TABLE IF NOT EXISTS public.jeonse_range_outcomes (
    m integer NOT NULL, district text NOT NULL, apt text NOT NULL, exact_area numeric NOT NULL,
    rid text NOT NULL, ym integer NOT NULL CHECK (ym BETWEEN m+1 AND m+3),
    y double precision NOT NULL CHECK (y>0),
    PRIMARY KEY (m,rid),
    FOREIGN KEY (m,district,apt,exact_area)
        REFERENCES public.jeonse_range_issues (m,district,apt,exact_area)
);

CREATE TABLE IF NOT EXISTS public.jeonse_range_evaluations (
    model_sha256 text NOT NULL, first_month integer NOT NULL,
    last_month integer NOT NULL CHECK (last_month=first_month+11),
    phase text NOT NULL CHECK (phase IN ('registration','decision')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    evidence jsonb NOT NULL,
    PRIMARY KEY (model_sha256, first_month, phase)
);

CREATE OR REPLACE FUNCTION public.guard_range_log() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    kst timestamp := clock_timestamp() AT TIME ZONE 'Asia/Seoul';
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'append-only JP8 log';
    END IF;
    IF NEW.m <> extract(year FROM kst)*12 + extract(month FROM kst)-1 THEN
        RAISE EXCEPTION 'JP8 issue month mismatch';
    END IF;
    NEW.issued_at := clock_timestamp();
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER range_month BEFORE INSERT ON public.jeonse_range_issues
    FOR EACH ROW EXECUTE FUNCTION public.guard_range_log();
CREATE OR REPLACE TRIGGER immutable_issues BEFORE UPDATE OR DELETE OR TRUNCATE ON public.jeonse_range_issues
    FOR EACH STATEMENT EXECUTE FUNCTION public.guard_range_log();
CREATE OR REPLACE TRIGGER immutable_outcomes BEFORE UPDATE OR DELETE OR TRUNCATE ON public.jeonse_range_outcomes
    FOR EACH STATEMENT EXECUTE FUNCTION public.guard_range_log();
CREATE OR REPLACE TRIGGER immutable_evaluations BEFORE UPDATE OR DELETE OR TRUNCATE ON public.jeonse_range_evaluations
    FOR EACH STATEMENT EXECUTE FUNCTION public.guard_range_log();

-- A source order identifies a contract only within its collection. Never mix
-- revisions for the same issuance and district/month of observed contracts.
CREATE TABLE IF NOT EXISTS public.jeonse_range_outcome_editions (
    m integer NOT NULL, district text NOT NULL, ym integer NOT NULL,
    collection_id bigint NOT NULL,
    PRIMARY KEY(m,district,ym)
);
CREATE OR REPLACE FUNCTION public.guard_range_outcome() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cid bigint := split_part(NEW.rid, ':', 1)::bigint;
    kst timestamp := clock_timestamp() AT TIME ZONE 'Asia/Seoul';
BEGIN
    IF NEW.m + 5 <> extract(year FROM kst)*12 + extract(month FROM kst)-1
       OR NEW.rid !~ '^[0-9]+:[0-9]+$' THEN
        RAISE EXCEPTION 'Invalid outcome maturity or key';
    END IF;
    INSERT INTO public.jeonse_range_outcome_editions VALUES (NEW.m,NEW.district,NEW.ym,cid)
        ON CONFLICT DO NOTHING;
    IF NOT EXISTS (SELECT 1 FROM public.jeonse_range_outcome_editions
            WHERE (m,district,ym,collection_id)=(NEW.m,NEW.district,NEW.ym,cid))
       OR EXISTS (SELECT 1 FROM public.jeonse_range_outcomes
            WHERE m=NEW.m AND rid=NEW.rid
              AND (district,apt,exact_area,ym,y) IS DISTINCT FROM
                  (NEW.district,NEW.apt,NEW.exact_area,NEW.ym,NEW.y)) THEN
        RAISE EXCEPTION 'Outcome edition mismatch';
    END IF;
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER range_outcome BEFORE INSERT ON public.jeonse_range_outcomes
    FOR EACH ROW EXECUTE FUNCTION public.guard_range_outcome();
CREATE OR REPLACE TRIGGER immutable_outcome_editions BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.jeonse_range_outcome_editions FOR EACH STATEMENT EXECUTE FUNCTION public.guard_range_log();
