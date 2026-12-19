-- Forecast performance (operations/forecast-performance.md, plan-long-horizon.md §4-1).
-- These tables hold records of what was measured or served, so nothing here refers to external tables:
-- complex deletion and the first start of a new volume, which runs db/*.sql by file name, never depend on them.

-- official: the 2025-04..09 holdout; trend: the same model over a longer test period.
CREATE TABLE IF NOT EXISTS forecast_backtest_runs (
    role text PRIMARY KEY CHECK (role IN ('official', 'trend')),
    model_sha256 text NOT NULL CHECK (model_sha256 ~ '^[0-9a-f]{64}$'),
    model_cutoff text NOT NULL,
    test_start text NOT NULL, test_end text NOT NULL, as_of text NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now()
);

-- Aggregates only. district (code) is set for scope 'district', month (YYYY-MM) for scope 'month'.
CREATE TABLE IF NOT EXISTS forecast_backtest_metrics (
    role text NOT NULL REFERENCES forecast_backtest_runs(role) ON DELETE CASCADE,
    scope text NOT NULL CHECK (scope IN ('horizon', 'district', 'month')),
    horizon smallint NOT NULL CHECK (horizon IN (3, 6, 12, 24, 36, 48, 60)),
    district text NOT NULL DEFAULT '',
    month text NOT NULL DEFAULT '',
    model text NOT NULL CHECK (model IN ('seoul', 'flat', 'drift')),
    eligible integer NOT NULL, scored integer NOT NULL,
    mae_pp double precision, bias_pp double precision,
    direction_pct double precision, coverage_pct double precision,
    PRIMARY KEY (role, scope, horizon, district, month, model)
);

-- The forecasts the site served, one row per input month. Only the current month is rewritten, so each
-- finished month keeps the values of its last daily update.
CREATE TABLE IF NOT EXISTS forecast_snapshots (
    month text NOT NULL,
    complex_id text NOT NULL, area_group integer NOT NULL,
    district text NOT NULL,
    representative_area double precision NOT NULL,
    log_current double precision NOT NULL,
    served_log_3 double precision,
    served_log_6 double precision,
    served_log_12 double precision,
    return_3 double precision,
    return_6 double precision,
    return_12 double precision,
    indexed_reference boolean NOT NULL,
    model_sha256 text NOT NULL, model_cutoff text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    confidence_tier text NOT NULL DEFAULT 'high',
    PRIMARY KEY (month, complex_id, area_group)
);

-- Normalized per-horizon served forecasts (supports 3, 6, 12, 24, 36, 48, 60m and optional 80% intervals).
CREATE TABLE IF NOT EXISTS forecast_snapshot_horizons (
    month text NOT NULL,
    complex_id text NOT NULL,
    area_group integer NOT NULL,
    horizon smallint NOT NULL CHECK (horizon IN (3, 6, 12, 24, 36, 48, 60)),
    served_log double precision NOT NULL,
    return_pct double precision NOT NULL,
    low_pct double precision,
    high_pct double precision,
    PRIMARY KEY (month, complex_id, area_group, horizon),
    FOREIGN KEY (month, complex_id, area_group)
        REFERENCES forecast_snapshots(month, complex_id, area_group) ON DELETE CASCADE
);

-- Each snapshot is scored once per horizon. actual_pct is NULL when the target window had no trade.
CREATE TABLE IF NOT EXISTS forecast_outcomes (
    month text NOT NULL, complex_id text NOT NULL, area_group integer NOT NULL,
    horizon smallint NOT NULL CHECK (horizon IN (3, 6, 12, 24, 36, 48, 60)),
    district text NOT NULL, model_sha256 text NOT NULL,
    predicted_pct double precision NOT NULL,
    actual_pct double precision,
    evaluated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (month, complex_id, area_group, horizon)
);

-- Reproduced by price_metrics.official_prices from the pinned Seoul holdout.
-- No updates to existing runs or metrics. No historical issued intervals exist.
CREATE TABLE IF NOT EXISTS forecast_official_prices (
    model_sha256 text NOT NULL, model_cutoff text NOT NULL,
    test_start text NOT NULL, test_end text NOT NULL, as_of text NOT NULL,
    horizon smallint NOT NULL CHECK (horizon IN (3, 6, 12)),
    eligible int NOT NULL, price_n int NOT NULL,
    mae_pp float8 NOT NULL, bias_pp float8 NOT NULL,
    price_mape_pct float8 NOT NULL, price_medape_pct float8 NOT NULL,
    PRIMARY KEY (model_sha256, model_cutoff, test_start, test_end, as_of, horizon)
);
INSERT INTO forecast_official_prices
SELECT 'a14c58a98323f0e39c609f95599590be5c6211018425f84ddeb5c27e8bc5f8fc',
       '2025-04', '2025-04', '2025-09', '2026-11', v.*
FROM (VALUES
    (3, 30717, 23255, 7.77339465829616, -5.469443137642889, 6.855390991919019, 5.0162658924541),
    (6, 30717, 21901, 11.157039273468916, -9.083980193864896, 9.24103857640866, 7.453110186269098),
    (12, 30717, 22051, 16.24943201515914, -14.217674997756708, 12.622801890694838, 11.83448621680198)
) AS v
ON CONFLICT DO NOTHING;
