CREATE TABLE IF NOT EXISTS public.rental_activity_collections (
    collection_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    district text NOT NULL,
    month text NOT NULL CHECK (month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'),
    collected_at timestamptz NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    raw_count integer NOT NULL CHECK (raw_count >= 0),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    UNIQUE (district, month, collected_at)
);

CREATE TABLE IF NOT EXISTS public.rental_activity_rows (
    collection_id bigint NOT NULL REFERENCES public.rental_activity_collections,
    source_order integer NOT NULL CHECK (source_order > 0),
    raw jsonb NOT NULL,
    apt_seq text,
    use_rr_right text,
    exact_area numeric,
    fingerprint text,
    PRIMARY KEY (collection_id, source_order)
);

CREATE INDEX IF NOT EXISTS stage2_apt_lookup
    ON public.rental_activity_rows (trim(apt_seq), collection_id);

CREATE TABLE IF NOT EXISTS public.rental_update_quota (
    kst_day date PRIMARY KEY
);

-- Run after rental_trades.sql and the sale tables on a fresh volume.
ALTER TABLE IF EXISTS public.rental_trades
    ADD COLUMN IF NOT EXISTS apt_seq text,
    ADD COLUMN IF NOT EXISTS use_rr_right text,
    ADD COLUMN IF NOT EXISTS collection_id bigint REFERENCES public.rental_activity_collections;

DO $$
BEGIN
    IF to_regclass('public.rental_trades') IS NOT NULL THEN
        IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public'
                   AND table_name='rental_trades' AND column_name='area' AND numeric_scale IS NOT NULL) THEN
            ALTER TABLE public.rental_trades ALTER COLUMN area TYPE numeric;
        END IF;
        CREATE INDEX IF NOT EXISTS rental_activity_reverse ON public.rental_trades(trim(apt_seq));
    END IF;
    IF to_regclass('public.trades') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS rental_activity_exact_sale ON public.trades(complex_id,area);
    END IF;
END $$;
