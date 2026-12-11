CREATE TABLE users(
  id serial PRIMARY KEY,
  name text NOT NULL UNIQUE,
  token_hash text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE telegram_accounts(
  id serial PRIMARY KEY,
  user_id int NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
  phone text,
  tg_user_id bigint,
  session_enc text NOT NULL DEFAULT '',          -- Fernet-шифрованная StringSession
  status text NOT NULL DEFAULT 'connected',      -- connected | revoked | logged_out
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE telegram_channels(
  id serial PRIMARY KEY,
  user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  account_id int NOT NULL REFERENCES telegram_accounts(id) ON DELETE CASCADE,
  tg_id bigint NOT NULL,
  access_hash bigint NOT NULL,
  username text,
  title text NOT NULL,
  about text NOT NULL DEFAULT '',
  is_private boolean NOT NULL DEFAULT false,
  subs int NOT NULL DEFAULT 0,
  last_post_id bigint NOT NULL DEFAULT 0,
  last_sync_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(user_id, tg_id)
);
CREATE TABLE telegram_subscriber_snapshots(
  id bigserial PRIMARY KEY,
  channel_id int NOT NULL REFERENCES telegram_channels(id) ON DELETE CASCADE,
  subs int NOT NULL,
  taken_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_subs_snap ON telegram_subscriber_snapshots(channel_id, taken_at DESC);
CREATE TABLE telegram_posts(
  id bigserial PRIMARY KEY,
  channel_id int NOT NULL REFERENCES telegram_channels(id) ON DELETE CASCADE,
  msg_id bigint NOT NULL,
  posted_at timestamptz NOT NULL,
  text text NOT NULL DEFAULT '',
  media_type text NOT NULL DEFAULT 'text',
  link text,
  views int NOT NULL DEFAULT 0,
  forwards int NOT NULL DEFAULT 0,
  reactions int NOT NULL DEFAULT 0,
  replies int,                                   -- NULL, если комментарии недоступны
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(channel_id, msg_id)                     -- защита от дублей
);
CREATE INDEX ix_posts_time ON telegram_posts(channel_id, posted_at DESC);
CREATE TABLE telegram_post_snapshots(
  id bigserial PRIMARY KEY,
  post_id bigint NOT NULL REFERENCES telegram_posts(id) ON DELETE CASCADE,
  views int NOT NULL, forwards int NOT NULL, reactions int NOT NULL, replies int,
  taken_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_post_snap ON telegram_post_snapshots(post_id, taken_at DESC);
CREATE TABLE telegram_sync_logs(
  id bigserial PRIMARY KEY,
  user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  channel_id int REFERENCES telegram_channels(id) ON DELETE CASCADE,  -- NULL = плановый запуск по всем каналам
  kind text NOT NULL,                            -- subs | posts | stats
  status text NOT NULL,                          -- ok | error | flood
  message text NOT NULL DEFAULT '',
  started_at timestamptz NOT NULL,
  finished_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_logs ON telegram_sync_logs(user_id, kind, finished_at DESC);
CREATE TABLE app_settings(
  user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  key text NOT NULL, value text NOT NULL,
  PRIMARY KEY(user_id, key)
);
