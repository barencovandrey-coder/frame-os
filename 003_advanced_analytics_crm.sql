ALTER TABLE telegram_posts
  ADD COLUMN IF NOT EXISTS is_ad boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS ad_cost numeric(14,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS ad_revenue numeric(14,2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS ad_note text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS telegram_channel_notes(
  id bigserial PRIMARY KEY,
  user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  channel_id int NOT NULL REFERENCES telegram_channels(id) ON DELETE CASCADE,
  note text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(user_id, channel_id)
);
CREATE TABLE IF NOT EXISTS finance_entries(
  id bigserial PRIMARY KEY,
  user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  channel_id int REFERENCES telegram_channels(id) ON DELETE SET NULL,
  post_id bigint REFERENCES telegram_posts(id) ON DELETE SET NULL,
  kind text NOT NULL CHECK(kind IN ('income','expense')),
  amount numeric(14,2) NOT NULL CHECK(amount > 0),
  currency char(3) NOT NULL DEFAULT 'RUB',
  category text NOT NULL DEFAULT 'Реклама',
  note text NOT NULL DEFAULT '',
  occurred_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_finance_user_date ON finance_entries(user_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_finance_channel ON finance_entries(user_id, channel_id);
