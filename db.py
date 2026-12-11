import pathlib

import asyncpg

from .config import DATABASE_URL

pool: asyncpg.Pool = None  # type: ignore


async def init():
    global pool
    pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=8)
    await migrate()


async def migrate():
    """Применяет migrations/*.sql по порядку имён, один раз каждую."""
    d = pathlib.Path(__file__).resolve().parent.parent / "migrations"
    async with pool.acquire() as c:
        await c.execute("SELECT pg_advisory_lock(7241)")
        try:
            await c.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
            done = {r["version"] for r in await c.fetch("SELECT version FROM schema_migrations")}
            for f in sorted(d.glob("*.sql")):
                if f.name in done:
                    continue
                async with c.transaction():
                    await c.execute(f.read_text(encoding="utf-8"))
                    await c.execute("INSERT INTO schema_migrations(version) VALUES($1)", f.name)
        finally:
            await c.execute("SELECT pg_advisory_unlock(7241)")
