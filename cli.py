"""python -m app.cli create-user <имя>  -> печатает токен (показывается один раз)."""
import asyncio
import secrets
import sys

from . import db
from .security import hash_token


async def main(name):
    await db.init()
    token = secrets.token_urlsafe(32)
    await db.pool.execute("INSERT INTO users(name,token_hash) VALUES($1,$2)", name, hash_token(token))
    print(f"Пользователь {name}, токен: {token}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "create-user":
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[2]))
