CREATE TABLE IF NOT EXISTS rental_trades (
    district text NOT NULL,
    complex_id text NOT NULL,
    area_group integer NOT NULL,
    area numeric NOT NULL CHECK (area > 0 AND area < 'Infinity'::numeric),
    contract_date date NOT NULL,
    floor integer,
    deposit_manwon numeric NOT NULL CHECK (deposit_manwon >= 0 AND deposit_manwon < 'Infinity'::numeric),
    monthly_rent_manwon numeric NOT NULL CHECK (monthly_rent_manwon >= 0 AND monthly_rent_manwon < 'Infinity'::numeric),
    rental_type text NOT NULL,
    contract_kind text NOT NULL CHECK (contract_kind IN ('new', 'renewal', 'unknown')),
    fingerprint text PRIMARY KEY,
    CHECK ((rental_type = 'jeonse' AND monthly_rent_manwon = 0 AND deposit_manwon > 0)
        OR (rental_type = 'monthly' AND monthly_rent_manwon > 0))
);
CREATE INDEX IF NOT EXISTS rental_trades_complex_area_date_idx
    ON rental_trades (complex_id, area_group, contract_date DESC);
CREATE INDEX IF NOT EXISTS rental_trades_district_date_idx
    ON rental_trades (district, contract_date);
