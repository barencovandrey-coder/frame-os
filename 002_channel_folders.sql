CREATE TABLE telegram_folders(
  id serial PRIMARY KEY,
  user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name text NOT NULL,
  is_default boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(user_id, name)
);
CREATE UNIQUE INDEX ux_telegram_folders_default ON telegram_folders(user_id) WHERE is_default;
ALTER TABLE telegram_channels ADD COLUMN folder_id int REFERENCES telegram_folders(id) ON DELETE SET NULL;
INSERT INTO telegram_folders(user_id, name, is_default)
SELECT id, 'Мои каналы', true FROM users
ON CONFLICT DO NOTHING;
UPDATE telegram_channels c SET folder_id=f.id
FROM telegram_folders f
WHERE f.user_id=c.user_id AND f.is_default AND c.folder_id IS NULL;
CREATE INDEX ix_channels_folder ON telegram_channels(user_id, folder_id);
