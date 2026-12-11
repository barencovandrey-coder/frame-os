# Frame OS · Telegram MTProto

```
frontend/  статический сайт (Netlify), раздел Media → Telegram работает только через API
backend/   FastAPI + Telethon (MTProto) + PostgreSQL (Railway)
```

## Как это устроено
- Telegram-сессия создаётся входом по номеру, коду и 2FA через API. Хранится в PostgreSQL в зашифрованном виде (Fernet) и в ответах API не отдаётся.
- `api_id` / `api_hash` лежат только в переменных окружения backend.
- Доступ к API по токену (`Authorization: Bearer`). В БД хранится только sha256 токена. Все запросы фильтруются по `user_id`, чужие каналы недоступны (404).
- Сбор идёт внутри backend (asyncio-планировщик), после деплоя стартует сам. Интервалы по умолчанию: подписчики 6 ч, статистика постов 3 ч, новые посты 15 мин, меняются в «Настройки». Время последнего запуска берётся из `telegram_sync_logs`, поэтому после перезапуска график не сбивается.
- FloodWait: запросы аккаунта останавливаются до конца ожидания, повторов в цикле нет. Сбойный запуск повторяется только в следующем интервале.
- Миграции: `backend/migrations/*.sql` применяются при старте один раз каждая.

## Деплой backend (Railway)
1. New Project → Deploy from GitHub repo, **Root Directory = `backend`** (используется Dockerfile и `railway.toml`).
2. Add → Database → PostgreSQL. В Variables сервиса backend добавьте `DATABASE_URL` = `${{Postgres.DATABASE_URL}}`.
3. Остальные переменные (см. `.env.example`): `TG_API_ID`, `TG_API_HASH` (my.telegram.org → API development tools), `SESSION_ENCRYPTION_KEY`, `FRAME_API_TOKEN`, `CORS_ORIGINS`.
   - ключ шифрования: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`
   - токен: любая длинная случайная строка, например `python -c "import secrets;print(secrets.token_urlsafe(32))"`
4. Settings → Networking → Generate Domain. Проверка: `https://<домен>/health`.
5. Держите **одну реплику**: ожидающий код входа и планировщик живут в памяти процесса. Потерянный `SESSION_ENCRYPTION_KEY` делает сохранённые сессии нечитаемыми, потребуется новый вход.

Дополнительные пользователи: `python -m app.cli create-user имя` (из Railway shell), токен показывается один раз.

## Деплой frontend (Netlify)
1. Add new site → Import from Git. Base directory пусто, Publish directory = `frontend` (уже в `netlify.toml`), build command пусто.
2. Верните в `CORS_ORIGINS` на Railway адрес сайта (`https://имя.netlify.app`).
3. Откройте сайт → Media → «API»: адрес Railway и `FRAME_API_TOKEN`. Они хранятся в localStorage браузера. Статистика там не хранится.

## Первый запуск
Media → «Подключить Telegram» (номер → код → 2FA при необходимости) → «+ Канал» (`@username`, `t.me/username`, `t.me/c/ID/…` или ID). Первичный сбор стартует сразу.

## Ограничения Telegram
- Просмотры это счётчик просмотров поста, а не охват и не уникальные пользователи. Охват и приходы/уходы подписчиков отдаёт только статистика канала администратору, в систему они не включены.
- История подписчиков начинается с момента добавления канала. Если за период замеров ещё нет, прирост считается от первого замера и помечается `partial`.
- Приватные каналы доступны, только если подключённый аккаунт в них состоит. Invite-ссылки автоматически не принимаются.
- Комментарии приходят, только если у канала включено обсуждение. Иначе `null`, а не 0.

## Формулы
ERR = (ср. реакции + ср. пересылки) / ср. просмотры × 100%; View Rate = ср. просмотры / подписчики × 100%; Growth = текущие − на начало периода; Growth Rate = Growth / на начало × 100%. Средние и медиана считаются по последним 30 публикациям.

## API
`GET/POST /api/telegram/channels`, `DELETE|GET /api/telegram/channels/{id}`, `…/{id}/stats|posts|history`, `POST /api/telegram/auth/send-code|verify-code|verify-2fa|logout`, `GET /api/telegram/auth/status`, `POST /api/telegram/sync`, `GET /api/telegram/sync/status`, `PUT /api/telegram/settings`, `GET /health`.
