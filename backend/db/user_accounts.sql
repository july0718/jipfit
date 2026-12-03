CREATE TABLE IF NOT EXISTS app_users (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username text NOT NULL UNIQUE,
    email text NOT NULL,
    salt bytea NOT NULL,
    password_hash bytea NOT NULL,
    failed_attempts integer NOT NULL DEFAULT 0,
    last_failure timestamptz
);
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'app_users' AND column_name = 'email'
    ) THEN
        RAISE EXCEPTION 'app_users has no email column: this is a pre-email dump. Migrate the accounts by hand (operations/backup.md) before starting api or updater.';
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS app_users_email_lower_idx ON app_users (lower(email));
CREATE TABLE IF NOT EXISTS account_email_codes (
    email text NOT NULL,
    purpose text NOT NULL CHECK (purpose IN ('register', 'reset_password')),
    salt bytea NOT NULL,
    code_hash bytea NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    sent_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (email, purpose)
);
CREATE TABLE IF NOT EXISTS app_sessions (
    token_hash bytea PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
    user_id bigint NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    complex_id text NOT NULL,
    area_group integer NOT NULL,
    PRIMARY KEY (user_id, complex_id, area_group),
    FOREIGN KEY (complex_id, area_group) REFERENCES area_groups(complex_id, area_group)
);

CREATE TABLE IF NOT EXISTS saved_comparisons (
    user_id bigint REFERENCES app_users ON DELETE CASCADE,
    left_id text NOT NULL, left_area integer NOT NULL,
    right_id text NOT NULL, right_area integer NOT NULL,
    months integer NOT NULL CHECK (months IN (3,6,12,24,36,48,60)),
    note text NOT NULL DEFAULT '',
    PRIMARY KEY (user_id,left_id,left_area,right_id,right_area,months),
    CHECK (left_id <> right_id),
    FOREIGN KEY (left_id,left_area) REFERENCES area_groups,
    FOREIGN KEY (right_id,right_area) REFERENCES area_groups
);
CREATE TABLE IF NOT EXISTS complex_notes (
    user_id bigint REFERENCES app_users ON DELETE CASCADE,
    complex_id text REFERENCES complexes,
    note text NOT NULL,
    PRIMARY KEY (user_id,complex_id)
);
ALTER TABLE favorites ADD COLUMN IF NOT EXISTS seen_trade bigint;
ALTER TABLE favorites ADD COLUMN IF NOT EXISTS seen_month text;
CREATE INDEX IF NOT EXISTS trades_group_id_idx ON trades(complex_id,area_group,trade_id DESC);
UPDATE favorites f SET
    seen_trade=COALESCE((SELECT max(trade_id) FROM trades t WHERE NOT t.is_cancelled AND
        (t.complex_id,t.area_group)=(f.complex_id,f.area_group)),0),
    seen_month=COALESCE((SELECT max(month) FROM model_inputs m WHERE
        (m.complex_id,m.area_group)=(f.complex_id,f.area_group)),'')
WHERE seen_trade IS NULL;

-- Optional search preferences and named sets preserve the original two-home comparisons.
CREATE TABLE IF NOT EXISTS user_preferences (
    user_id bigint PRIMARY KEY REFERENCES app_users(id) ON DELETE CASCADE,
    preferences jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS saved_comparison_lists (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id bigint NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    items jsonb NOT NULL CHECK (jsonb_array_length(items) BETWEEN 2 AND 4),
    months integer NOT NULL CHECK (months IN (3,6,12,24,36,48,60)),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS saved_comparison_lists_user_idx ON saved_comparison_lists(user_id);

-- Outgoing account mail: shared hourly/daily limits and a per-address cooldown. Only a hash of the address is kept.
CREATE TABLE IF NOT EXISTS account_mail_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recipient_hash bytea NOT NULL,
    purpose text NOT NULL,
    sent_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS account_mail_log_sent_idx ON account_mail_log(sent_at);
CREATE INDEX IF NOT EXISTS account_mail_log_recipient_idx ON account_mail_log(recipient_hash, purpose, sent_at);
