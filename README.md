# Frame OS — Advanced Analytics & CRM

Frame OS — одностраничное приложение CRM + Telegram Media Analytics.

## Структура репозитория

Репозиторий плоский: `index.html` — frontend, Python-модули в корне — FastAPI backend. `Dockerfile` собирает backend и копирует SQL-миграции в `/srv/migrations`.

- Frontend: статический `index.html`, Netlify.
- Backend: FastAPI + Telethon, Railway.
- Database: PostgreSQL.
- Авторизация API: `Authorization: Bearer ...`; в БД хранится SHA-256 токена.
- Telegram StringSession шифруется Fernet-ключом `SESSION_ENCRYPTION_KEY`.
- Все Telegram- и финансовые записи ограничены `user_id`.

## Новые возможности Advanced Analytics & CRM

### Media
- Папки каналов сохранены; отдельная плитка «Все каналы» убрана.
- Фильтр списка каналов по названию и username.
- Заметки к каналам хранятся в PostgreSQL.
- Маркировка рекламных публикаций (флаг на публикации).
- Финансовый журнал: доходы, расходы, категории, комментарии, привязка к каналу, сводные суммы.
- API позволяет хранить рекламные затраты и доходы непосредственно на посте (`ad_cost`, `ad_revenue`).

### CRM
- Пользовательские поля, типы свойств, таблица, доска и календарь — в существующем CRM.
- Фильтры и сохранённые представления — в существующем CRM.
- Настройка темы, акцентного цвета и плотности интерфейса сохраняется отдельно для каждого проекта в локальном хранилище браузера.
- Данные CRM текущей версии остаются в localStorage браузера; они не синхронизируются между устройствами.

## Деплой Railway (backend)

1. Создайте/откройте Railway Project и подключите этот GitHub-репозиторий.
2. У сервиса оставьте **Root Directory = /** (корень репозитория). Railway использует `Dockerfile` и `railway.toml`.
3. Добавьте PostgreSQL в проект Railway.
4. В Variables backend-сервиса задайте:
   - `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` (выберите фактическое имя PostgreSQL-сервиса в Railway).
   - `TG_API_ID` — API ID из https://my.telegram.org.
   - `TG_API_HASH` — API Hash оттуда же.
   - `SESSION_ENCRYPTION_KEY` — Fernet key.
   - `FRAME_API_TOKEN` — длинный секретный API-токен.
   - `CORS_ORIGINS` — полный URL Netlify сайта, например `https://имя-сайта.netlify.app`.
   - `SCHEDULER_ENABLED` — `1` (по умолчанию).
5. Генерировать ключи можно локально:
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
6. Сгенерируйте публичный домен в Settings → Networking. Проверьте `https://ВАШ-ДОМЕН/health`.
7. Оставьте одну реплику: планировщик и ожидание Telegram-кода находятся в памяти одного процесса.

При старте backend автоматически применяет новые SQL-файлы из `migrations/` по порядку, один раз каждый. Миграция `003_advanced_analytics_crm.sql` добавляет флаги рекламных постов, заметки каналов и финансовый журнал. Перед обновлением сделайте backup PostgreSQL.

## Деплой Netlify (frontend)

1. Подключите тот же репозиторий к Netlify.
2. **Base directory** — пусто / корень репозитория.
3. **Build command** — пусто.
4. **Publish directory** — `.` (это уже задано в `netlify.toml`).
5. После публикации убедитесь, что URL сайта включён в `CORS_ORIGINS` на Railway.
6. Откройте Frame OS → Media → API и укажите Railway URL и `FRAME_API_TOKEN`.

API URL и токен сохраняются в localStorage браузера. Не передавайте токен третьим лицам.

## Обновление существующей установки

1. Сделайте резервную копию PostgreSQL в Railway (Database → Backups).
2. Скачайте архив новой версии и распакуйте его.
3. Обновите исходники в GitHub либо загрузите файлы в существующий репозиторий. Не удаляйте переменные Railway.
4. Railway выполнит новый Docker build и применит миграцию `003_advanced_analytics_crm.sql` автоматически.
5. Опубликуйте обновлённый `index.html` на Netlify (Deploys → Trigger deploy).
6. Проверьте `/health`, откройте Media, проверьте заметку канала и тестовую финансовую запись.

Не удаляйте PostgreSQL и не меняйте `SESSION_ENCRYPTION_KEY`: потеря этого ключа сделает существующие Telegram-сессии нечитаемыми.

## Первый запуск Telegram

Media → API: введите Railway URL и токен. Затем подключите Telegram (номер → код → пароль 2FA при необходимости) и добавьте канал через `@username` или `t.me/username`.

## API additions

- `GET/PUT /api/telegram/channels/{id}/notes`
- `PATCH /api/telegram/channels/{id}/posts/{msg_id}/ad`
- `GET/POST /api/telegram/finance`
- `DELETE /api/telegram/finance/{entry_id}`

## Проверки и ограничения

- `GET /health` проверяет доступность PostgreSQL.
- Просмотры постов — счётчики Telegram, не уникальный охват.
- История подписчиков накапливается с момента добавления канала.
- Приватные каналы доступны, только если Telegram-аккаунт состоит в них.
- CRM-проекты и их записи хранятся в localStorage конкретного браузера. Для полноценной синхронизации CRM между устройствами потребуется отдельный backend API для CRM-данных.
