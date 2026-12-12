# Установка Frame OS — Advanced Analytics & CRM

## Перед обновлением
1. В Railway откройте PostgreSQL → Backups и создайте резервную копию.
2. Сохраните текущие значения `DATABASE_URL`, `TG_API_ID`, `TG_API_HASH`, `SESSION_ENCRYPTION_KEY`, `FRAME_API_TOKEN`, `CORS_ORIGINS`.
3. Не меняйте `SESSION_ENCRYPTION_KEY` и не удаляйте базу данных.

## Railway
1. Откройте backend service → Settings.
2. Убедитесь, что Root Directory — корень репозитория.
3. Подключите обновлённый репозиторий или замените файлы в GitHub.
4. Запустите Redeploy. Dockerfile соберёт FastAPI-приложение.
5. При старте backend автоматически применит `003_advanced_analytics_crm.sql`.
6. Откройте `https://ВАШ-RAILWAY-ДОМЕН/health`; ожидаемый ответ содержит `ok: true`.

Переменные окружения: `DATABASE_URL`, `TG_API_ID`, `TG_API_HASH`, `SESSION_ENCRYPTION_KEY`, `FRAME_API_TOKEN`, `CORS_ORIGINS`. Значение `CORS_ORIGINS` должно включать полный адрес Netlify.

## Netlify
1. Site configuration → Build & deploy.
2. Base directory: пусто (корень).
3. Build command: пусто.
4. Publish directory: `.`.
5. Deploys → Trigger deploy → Deploy site.

## Проверка
1. Откройте сайт Netlify → Media → API; введите Railway URL и `FRAME_API_TOKEN`.
2. Откройте Telegram-канал: проверьте папки, поиск и сохранение заметки.
3. В деталях публикации отметьте рекламный пост.
4. Нажмите «Финансы», создайте тестовый доход или расход.
5. В CRM откройте «Интерфейс»: проверьте тему, акцентный цвет и плотность. Эти настройки хранятся отдельно в каждом проекте браузера.

## Важно
CRM-записи, пользовательские поля и сохранённые представления исходного приложения продолжают храниться в localStorage этого браузера. Новые заметки к Telegram-каналам и финансовые записи хранятся в PostgreSQL. Обновление не переносит CRM localStorage на сервер и не синхронизирует CRM между устройствами.
