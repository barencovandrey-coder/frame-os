import asyncio
import time
from datetime import datetime, timezone

from telethon import errors
from telethon.tl.types import InputPeerChannel, Message

from . import db, tg
from .config import DEFAULTS

running: set = set()
_bg: set = set()


def spawn(coro):
    t = asyncio.create_task(coro)
    _bg.add(t)
    t.add_done_callback(_bg.discard)


async def settings(uid):
    s = dict(DEFAULTS)
    for r in await db.pool.fetch("SELECT key, value FROM app_settings WHERE user_id=$1", uid):
        if r["key"] in DEFAULTS:
            s[r["key"]] = int(r["value"])
    return s


def peer(ch):
    # access_hash хранится в БД, поэтому после перезапуска не нужен повторный резолв
    return InputPeerChannel(ch["tg_id"], ch["access_hash"])


async def save_posts(cid, rows):
    async with db.pool.acquire() as c, c.transaction():
        for r in rows:
            pid = await c.fetchval(
                """INSERT INTO telegram_posts(channel_id,msg_id,posted_at,text,media_type,link,views,forwards,reactions,replies)
                   VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
                   ON CONFLICT(channel_id,msg_id) DO UPDATE SET views=$7,forwards=$8,reactions=$9,replies=$10,text=$4,media_type=$5,updated_at=now()
                   RETURNING id""",
                cid, r["msg_id"], r["posted_at"], r["text"], r["media"], r["link"], r["views"], r["forwards"], r["reactions"], r["replies"])
            await c.execute("INSERT INTO telegram_post_snapshots(post_id,views,forwards,reactions,replies) VALUES($1,$2,$3,$4,$5)",
                            pid, r["views"], r["forwards"], r["reactions"], r["replies"])


async def j_subs(c, ch):
    info = await tg.full_info(c, peer(ch))
    await db.pool.execute("INSERT INTO telegram_subscriber_snapshots(channel_id,subs) VALUES($1,$2)", ch["id"], info["subs"])
    await db.pool.execute("UPDATE telegram_channels SET subs=$2, about=$3, last_sync_at=now() WHERE id=$1", ch["id"], info["subs"], info["about"])


async def j_posts(c, ch):
    first = not ch["last_post_id"]
    rows = [tg.msg_row(m, ch["username"], ch["tg_id"])
            async for m in c.iter_messages(peer(ch), min_id=ch["last_post_id"], limit=100 if first else 200)
            if isinstance(m, Message) and m.views is not None]
    if rows:
        await save_posts(ch["id"], rows)
        await db.pool.execute("UPDATE telegram_channels SET last_post_id=GREATEST(last_post_id,$2) WHERE id=$1",
                              ch["id"], max(r["msg_id"] for r in rows))


async def j_stats(c, ch):
    """Обновляет счётчики постов за последние 30 дней и пишет снимок для динамики."""
    ids = [r["msg_id"] for r in await db.pool.fetch(
        "SELECT msg_id FROM telegram_posts WHERE channel_id=$1 AND posted_at>now()-interval '30 days' ORDER BY posted_at DESC LIMIT 300", ch["id"])]
    for i in range(0, len(ids), 100):
        ms = await c.get_messages(peer(ch), ids=ids[i:i + 100])
        rows = [tg.msg_row(m, ch["username"], ch["tg_id"]) for m in ms if isinstance(m, Message) and m.views is not None]
        if rows:
            await save_posts(ch["id"], rows)
        await asyncio.sleep(1)  # не давим на лимиты API


JOBS = {"subs": j_subs, "posts": j_posts, "stats": j_stats}


async def log(uid, cid, kind, status, msg, t0):
    await db.pool.execute("INSERT INTO telegram_sync_logs(user_id,channel_id,kind,status,message,started_at) VALUES($1,$2,$3,$4,$5,$6)",
                          uid, cid, kind, status, msg[:500], t0)


async def run_job(uid, kind, cid=None):
    if tg.flood_until.get(uid, 0) > time.time():
        return  # ждём окончания FloodWait, запросов не делаем
    t0, status, msg = datetime.now(timezone.utc), "ok", ""
    async with tg.lock(uid):
        try:
            c = await tg.client_for(uid)
        except Exception as e:
            await log(uid, cid, kind, "error", f"connect: {e}", t0)
            return
        if not c:
            return
        q = "SELECT * FROM telegram_channels WHERE user_id=$1" + (" AND id=$2" if cid else "")
        for ch in await db.pool.fetch(q, *([uid, cid] if cid else [uid])):
            try:
                await JOBS[kind](c, dict(ch))
            except (tg.Flood, errors.FloodWaitError) as e:
                sec = getattr(e, "sec", None) or e.seconds
                tg.flood_until[uid] = time.time() + sec
                status, msg = "flood", f"FloodWait {sec}s"
                break
            except Exception as e:  # ошибка одного канала не валит остальные
                status, msg = "error", f"{ch['title']}: {type(e).__name__}: {e}"
    await log(uid, cid, kind, status, msg, t0)


async def full(uid, cid=None):
    if uid in running:
        return
    running.add(uid)
    try:
        for kind in ("subs", "posts", "stats"):
            await run_job(uid, kind, cid)
    finally:
        running.discard(uid)


async def scheduler():
    """Каждые 30 с проверяет, чьи интервалы истекли. Сбой или FloodWait ждут полный интервал, повторов в цикле нет."""
    await asyncio.sleep(10)
    keys = (("posts", "posts_minutes"), ("stats", "stats_minutes"), ("subs", "subs_minutes"))
    while True:
        try:
            for r in await db.pool.fetch("SELECT user_id FROM telegram_accounts WHERE status='connected'"):
                uid = r["user_id"]
                if uid in running:
                    continue
                st = await settings(uid)
                for kind, key in keys:
                    last = await db.pool.fetchval(
                        "SELECT max(finished_at) FROM telegram_sync_logs WHERE user_id=$1 AND kind=$2 AND channel_id IS NULL", uid, kind)
                    if last is None or (datetime.now(timezone.utc) - last).total_seconds() >= st[key] * 60:
                        running.add(uid)
                        try:
                            await run_job(uid, kind)
                        finally:
                            running.discard(uid)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print("scheduler error:", repr(e), flush=True)
        await asyncio.sleep(30)
