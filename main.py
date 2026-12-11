import asyncio
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import asyncpg
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import analytics, db, sync, tg
from .config import BOOTSTRAP_TOKEN, CORS_ORIGINS, DEFAULTS, SCHEDULER, TG_API_ID
from .refs import UserError, parse_ref
from .security import current_user, hash_token


@asynccontextmanager
async def lifespan(app):
    await db.init()
    if BOOTSTRAP_TOKEN:
        await db.pool.execute("INSERT INTO users(name,token_hash) VALUES('owner',$1) ON CONFLICT(name) DO UPDATE SET token_hash=$1", hash_token(BOOTSTRAP_TOKEN))
    task = asyncio.create_task(sync.scheduler()) if SCHEDULER else None  # сбор стартует сам после деплоя
    yield
    if task:
        task.cancel()
    await db.pool.close()


app = FastAPI(title="Frame OS · Telegram MTProto", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])


@app.exception_handler(UserError)
async def _user_error(request, e):
    return JSONResponse({"detail": str(e)}, 400)


@app.exception_handler(tg.Flood)
async def _flood(request, e):
    return JSONResponse({"detail": f"Telegram просит подождать {e.sec} с (FloodWait)", "retry_after": e.sec}, 429)


@app.get("/health")
async def health():
    await db.pool.fetchval("SELECT 1")
    return {"ok": True, "scheduler": SCHEDULER}


r = APIRouter(prefix="/api/telegram")
PUB = ("id", "tg_id", "username", "title", "about", "is_private", "subs", "last_sync_at", "created_at")
pub = lambda ch: {k: ch[k] for k in PUB}


def iso_flood(uid):
    t = tg.flood_until.get(uid, 0)
    return datetime.fromtimestamp(t, timezone.utc).isoformat() if t > datetime.now().timestamp() else None


async def own(uid, cid):  # все запросы к каналам фильтруются по user_id
    row = await db.pool.fetchrow("SELECT * FROM telegram_channels WHERE id=$1 AND user_id=$2", cid, uid)
    if not row:
        raise HTTPException(404, "Канал не найден")
    return dict(row)


class Phone(BaseModel):
    phone: str


class Code(BaseModel):
    code: str


class Pw(BaseModel):
    password: str


@r.get("/auth/status")
async def auth_status(u=Depends(current_user)):
    a = await db.pool.fetchrow("SELECT phone, status FROM telegram_accounts WHERE user_id=$1", u["id"])
    ph = a["phone"] if a and a["phone"] else None
    return {"configured": bool(TG_API_ID), "connected": bool(a and a["status"] == "connected"), "status": a["status"] if a else "none",
            "phone": f"{ph[:3]}•••{ph[-2:]}" if ph else None, "code_pending": u["id"] in tg.pending, "flood_until": iso_flood(u["id"])}


@r.post("/auth/send-code")
async def send_code(b: Phone, u=Depends(current_user)):
    if not re.fullmatch(r"\+\d{7,15}", b.phone.strip()):
        raise UserError("Номер в международном формате, например +79990000000")
    await tg.send_code(u["id"], b.phone.strip())
    return {"status": "code_sent"}


@r.post("/auth/verify-code")
async def verify_code(b: Code, u=Depends(current_user)):
    res = await tg.verify_code(u["id"], b.code.strip())
    return {"status": "2fa" if res == "2fa" else "connected"}


@r.post("/auth/verify-2fa")
async def verify_2fa(b: Pw, u=Depends(current_user)):
    await tg.verify_2fa(u["id"], b.password)
    return {"status": "connected"}


@r.post("/auth/logout")
async def logout(u=Depends(current_user)):
    await tg.logout(u["id"])
    return {"status": "logged_out"}


@r.get("/channels")
async def channels(u=Depends(current_user)):
    rows = await db.pool.fetch("SELECT * FROM telegram_channels WHERE user_id=$1 ORDER BY created_at", u["id"])
    return {"items": [{**pub(dict(x)), "stats": await analytics.compute(dict(x))} for x in rows]}


class Ref(BaseModel):
    ref: str


@r.post("/channels")
async def add_channel(b: Ref, u=Depends(current_user)):
    uid, ref = u["id"], parse_ref(b.ref)
    async with tg.lock(uid):
        c = await tg.client_for(uid)
        if not c:
            raise UserError("Сначала подключите Telegram")
        ent = await tg.resolve(c, ref)
        info = await tg.full_info(c, ent)
    acc = await db.pool.fetchval("SELECT id FROM telegram_accounts WHERE user_id=$1", uid)
    try:
        cid = await db.pool.fetchval(
            """INSERT INTO telegram_channels(user_id,account_id,tg_id,access_hash,username,title,about,is_private,subs,last_sync_at)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,now()) RETURNING id""",
            uid, acc, ent.id, ent.access_hash, ent.username, ent.title, info["about"], ent.username is None, info["subs"])
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "Канал уже добавлен")
    await db.pool.execute("INSERT INTO telegram_subscriber_snapshots(channel_id,subs) VALUES($1,$2)", cid, info["subs"])
    sync.spawn(sync.full(uid, cid))  # первоначальный сбор
    return pub(await own(uid, cid))


@r.delete("/channels/{cid}")
async def delete_channel(cid: int, u=Depends(current_user)):
    await own(u["id"], cid)
    await db.pool.execute("DELETE FROM telegram_channels WHERE id=$1", cid)
    return {"deleted": cid}


@r.get("/channels/{cid}")
async def channel(cid: int, u=Depends(current_user)):
    return pub(await own(u["id"], cid))


@r.get("/channels/{cid}/stats")
async def stats(cid: int, u=Depends(current_user)):
    ch = await own(u["id"], cid)
    return {"channel": pub(ch), **await analytics.compute(ch)}


@r.get("/channels/{cid}/posts")
async def posts(cid: int, limit: int = Query(30, ge=1, le=200), offset: int = Query(0, ge=0),
                sort: str = Query("posted_at", pattern="^(posted_at|views|reactions|forwards)$"), u=Depends(current_user)):
    await own(u["id"], cid)
    rows = await db.pool.fetch(
        f"""SELECT msg_id, posted_at, text, media_type, link, views, forwards, reactions, replies
            FROM telegram_posts WHERE channel_id=$1 ORDER BY {sort} DESC LIMIT $2 OFFSET $3""", cid, limit, offset)
    total = await db.pool.fetchval("SELECT count(*) FROM telegram_posts WHERE channel_id=$1", cid)
    return {"items": [dict(x) for x in rows], "total": total}


@r.get("/channels/{cid}/history")
async def history(cid: int, days: int = Query(30, ge=1, le=365), u=Depends(current_user)):
    await own(u["id"], cid)
    return await analytics.history(cid, days)


class SyncIn(BaseModel):
    channel_id: int | None = None


@r.post("/sync")
async def sync_now(b: SyncIn, u=Depends(current_user)):
    if b.channel_id:
        await own(u["id"], b.channel_id)
    if u["id"] in sync.running:
        return {"started": False, "detail": "Синхронизация уже идёт"}
    sync.spawn(sync.full(u["id"], b.channel_id))
    return {"started": True}


@r.get("/sync/status")
async def sync_status(u=Depends(current_user)):
    uid = u["id"]
    logs = await db.pool.fetch("SELECT kind, channel_id, status, message, started_at, finished_at FROM telegram_sync_logs WHERE user_id=$1 ORDER BY id DESC LIMIT 15", uid)
    return {"enabled": SCHEDULER, "running": uid in sync.running, "flood_until": iso_flood(uid),
            "settings": await sync.settings(uid), "logs": [dict(x) for x in logs]}


class SettingsIn(BaseModel):
    subs_minutes: int | None = Field(None, ge=5, le=10080)
    stats_minutes: int | None = Field(None, ge=5, le=10080)
    posts_minutes: int | None = Field(None, ge=5, le=10080)


@r.put("/settings")
async def put_settings(b: SettingsIn, u=Depends(current_user)):
    for k, v in b.model_dump(exclude_none=True).items():
        if k in DEFAULTS:
            await db.pool.execute("INSERT INTO app_settings(user_id,key,value) VALUES($1,$2,$3) ON CONFLICT(user_id,key) DO UPDATE SET value=$3", u["id"], k, str(v))
    return await sync.settings(u["id"])


app.include_router(r)
