-- Idempotent migration for 7-horizon (3..60m) forecasting, confidence tiers, and normalized snapshots.
-- Safe to run repeatedly on both existing production volumes and freshly initialized databases.

DO $$
BEGIN
    IF to_regclass('model_inputs') IS NOT NULL THEN
        ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS confidence_tier text NOT NULL DEFAULT 'high';
        ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS indexed_log_current double precision;
        ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS extra jsonb;
        ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS sequence jsonb;
    END IF;
END $$;

ALTER TABLE forecast_snapshots ADD COLUMN IF NOT EXISTS confidence_tier text NOT NULL DEFAULT 'high';
ALTER TABLE forecast_snapshots ALTER COLUMN served_log_3 DROP NOT NULL;
ALTER TABLE forecast_snapshots ALTER COLUMN served_log_6 DROP NOT NULL;
ALTER TABLE forecast_snapshots ALTER COLUMN served_log_12 DROP NOT NULL;
ALTER TABLE forecast_snapshots ALTER COLUMN return_3 DROP NOT NULL;
ALTER TABLE forecast_snapshots ALTER COLUMN return_6 DROP NOT NULL;
ALTER TABLE forecast_snapshots ALTER COLUMN return_12 DROP NOT NULL;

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

-- Expand CHECK constraints on existing volumes (idempotent).
DO $$
BEGIN
    IF to_regclass('saved_comparisons') IS NOT NULL THEN
        ALTER TABLE saved_comparisons DROP CONSTRAINT IF EXISTS saved_comparisons_months_check;
        ALTER TABLE saved_comparisons ADD CONSTRAINT saved_comparisons_months_check
            CHECK (months IN (3, 6, 12, 24, 36, 48, 60));
    END IF;
    IF to_regclass('forecast_backtest_metrics') IS NOT NULL THEN
        ALTER TABLE forecast_backtest_metrics DROP CONSTRAINT IF EXISTS forecast_backtest_metrics_horizon_check;
        ALTER TABLE forecast_backtest_metrics ADD CONSTRAINT forecast_backtest_metrics_horizon_check
            CHECK (horizon IN (3, 6, 12, 24, 36, 48, 60));
        ALTER TABLE forecast_backtest_metrics DROP CONSTRAINT IF EXISTS forecast_backtest_metrics_model_check;
        ALTER TABLE forecast_backtest_metrics ADD CONSTRAINT forecast_backtest_metrics_model_check
            CHECK (model IN ('seoul', 'flat', 'drift'));
    END IF;
    IF to_regclass('forecast_outcomes') IS NOT NULL THEN
        ALTER TABLE forecast_outcomes DROP CONSTRAINT IF EXISTS forecast_outcomes_horizon_check;
        ALTER TABLE forecast_outcomes ADD CONSTRAINT forecast_outcomes_horizon_check
            CHECK (horizon IN (3, 6, 12, 24, 36, 48, 60));
    END IF;
END $$;

-- Backfill legacy 3/6/12m rows from forecast_snapshots into forecast_snapshot_horizons.
INSERT INTO forecast_snapshot_horizons (month, complex_id, area_group, horizon, served_log, return_pct)
SELECT month, complex_id, area_group, 3, served_log_3, return_3
FROM forecast_snapshots WHERE served_log_3 IS NOT NULL AND return_3 IS NOT NULL
ON CONFLICT (month, complex_id, area_group, horizon) DO NOTHING;

INSERT INTO forecast_snapshot_horizons (month, complex_id, area_group, horizon, served_log, return_pct)
SELECT month, complex_id, area_group, 6, served_log_6, return_6
FROM forecast_snapshots WHERE served_log_6 IS NOT NULL AND return_6 IS NOT NULL
ON CONFLICT (month, complex_id, area_group, horizon) DO NOTHING;

INSERT INTO forecast_snapshot_horizons (month, complex_id, area_group, horizon, served_log, return_pct)
SELECT month, complex_id, area_group, 12, served_log_12, return_12
FROM forecast_snapshots WHERE served_log_12 IS NOT NULL AND return_12 IS NOT NULL
ON CONFLICT (month, complex_id, area_group, horizon) DO NOTHING;
