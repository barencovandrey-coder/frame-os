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
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=r"^https://([a-z0-9-]+--)?frame-os\.netlify\.app$",
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=False,
    max_age=600,
)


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
PUB = ("id", "tg_id", "username", "title", "about", "is_private", "subs", "last_sync_at", "created_at", "folder_id")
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


@r.get("/folders")
async def folders(u=Depends(current_user)):
    uid = u["id"]
    await db.pool.execute("INSERT INTO telegram_folders(user_id,name,is_default) VALUES($1,'Мои каналы',true) ON CONFLICT DO NOTHING", uid)
    rows = await db.pool.fetch("""SELECT f.id,f.name,f.is_default,count(c.id)::int AS channel_count
        FROM telegram_folders f LEFT JOIN telegram_channels c ON c.folder_id=f.id AND c.user_id=f.user_id
        WHERE f.user_id=$1 GROUP BY f.id ORDER BY f.is_default DESC,f.created_at,f.id""", uid)
    return {"items": [dict(x) for x in rows]}


class FolderIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=48)


@r.post("/folders")
async def create_folder(b: FolderIn, u=Depends(current_user)):
    name = b.name.strip()
    if not name:
        raise UserError("Введите название папки")
    try:
        row = await db.pool.fetchrow("INSERT INTO telegram_folders(user_id,name) VALUES($1,$2) RETURNING id,name,is_default", u["id"], name)
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "Папка с таким названием уже существует")
    return {**dict(row), "channel_count": 0}


@r.patch("/folders/{fid}")
async def rename_folder(fid: int, b: FolderIn, u=Depends(current_user)):
    name = b.name.strip()
    if not name:
        raise UserError("Введите название папки")
    try:
        row = await db.pool.fetchrow("UPDATE telegram_folders SET name=$3 WHERE id=$1 AND user_id=$2 RETURNING id,name,is_default", fid, u["id"], name)
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "Папка с таким названием уже существует")
    if not row:
        raise HTTPException(404, "Папка не найдена")
    count = await db.pool.fetchval("SELECT count(*) FROM telegram_channels WHERE folder_id=$1", fid)
    return {**dict(row), "channel_count": count}


@r.delete("/folders/{fid}")
async def delete_folder(fid: int, u=Depends(current_user)):
    uid = u["id"]
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            target = await conn.fetchrow("SELECT is_default FROM telegram_folders WHERE id=$1 AND user_id=$2 FOR UPDATE", fid, uid)
            if not target:
                raise HTTPException(404, "Папка не найдена")
            if target["is_default"]:
                raise HTTPException(400, "Папку «Мои каналы» удалить нельзя")
            default_id = await conn.fetchval("SELECT id FROM telegram_folders WHERE user_id=$1 AND is_default", uid)
            await conn.execute("UPDATE telegram_channels SET folder_id=$2 WHERE user_id=$1 AND folder_id=$3", uid, default_id, fid)
            await conn.execute("DELETE FROM telegram_folders WHERE id=$1", fid)
    return {"deleted": fid, "moved_to": default_id}


class MoveChannel(BaseModel):
    folder_id: int


@r.patch("/channels/{cid}/folder")
async def move_channel(cid: int, b: MoveChannel, u=Depends(current_user)):
    uid = u["id"]
    folder = await db.pool.fetchval("SELECT id FROM telegram_folders WHERE id=$1 AND user_id=$2", b.folder_id, uid)
    if not folder:
        raise HTTPException(404, "Папка не найдена")
    row = await db.pool.fetchrow("UPDATE telegram_channels SET folder_id=$3 WHERE id=$1 AND user_id=$2 RETURNING *", cid, uid, folder)
    if not row:
        raise HTTPException(404, "Канал не найден")
    return pub(dict(row))


@r.get("/channels")
async def channels(u=Depends(current_user)):
    uid = u["id"]
    default_id = await db.pool.fetchval("SELECT id FROM telegram_folders WHERE user_id=$1 AND is_default", uid)
    if not default_id:
        default_id = await db.pool.fetchval("INSERT INTO telegram_folders(user_id,name,is_default) VALUES($1,'Мои каналы',true) RETURNING id", uid)
    await db.pool.execute("UPDATE telegram_channels SET folder_id=$2 WHERE user_id=$1 AND folder_id IS NULL", uid, default_id)
    rows = await db.pool.fetch("SELECT * FROM telegram_channels WHERE user_id=$1 ORDER BY created_at", uid)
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
    folder_id = await db.pool.fetchval("INSERT INTO telegram_folders(user_id,name,is_default) VALUES($1,'Мои каналы',true) ON CONFLICT DO NOTHING RETURNING id", uid)
    if folder_id is None:
        folder_id = await db.pool.fetchval("SELECT id FROM telegram_folders WHERE user_id=$1 AND is_default", uid)
    try:
        cid = await db.pool.fetchval(
            """INSERT INTO telegram_channels(user_id,account_id,folder_id,tg_id,access_hash,username,title,about,is_private,subs,last_sync_at)
               VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,now()) RETURNING id""",
            uid, acc, folder_id, ent.id, ent.access_hash, ent.username, ent.title, info["about"], ent.username is None, info["subs"])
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
        f"""SELECT id, msg_id, posted_at, text, media_type, link, views, forwards, reactions, replies, is_ad, ad_cost, ad_revenue, ad_note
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



# Advanced Analytics & CRM: channel notes, ad tagging and finance ledger.
class ChannelNoteIn(BaseModel):
    note: str = Field("", max_length=20000)


class AdMarkIn(BaseModel):
    is_ad: bool
    cost: float = Field(0, ge=0)
    revenue: float = Field(0, ge=0)
    note: str = Field("", max_length=2000)


class FinanceIn(BaseModel):
    channel_id: int | None = None
    post_id: int | None = None
    kind: str = Field(..., pattern="^(income|expense)$")
    amount: float = Field(..., gt=0, le=1000000000)
    currency: str = Field("USD", min_length=3, max_length=3)
    category: str = Field("Реклама", max_length=80)
    note: str = Field("", max_length=2000)
    occurred_at: datetime | None = None


@r.get("/channels/{cid}/notes")
async def get_channel_notes(cid: int, u=Depends(current_user)):
    await own(u["id"], cid)
    row = await db.pool.fetchrow(
        "SELECT note, updated_at FROM telegram_channel_notes WHERE user_id=$1 AND channel_id=$2",
        u["id"], cid)
    return dict(row) if row else {"note": "", "updated_at": None}


@r.put("/channels/{cid}/notes")
async def put_channel_notes(cid: int, b: ChannelNoteIn, u=Depends(current_user)):
    await own(u["id"], cid)
    row = await db.pool.fetchrow(
        """INSERT INTO telegram_channel_notes(user_id,channel_id,note)
           VALUES($1,$2,$3)
           ON CONFLICT(user_id,channel_id) DO UPDATE SET note=EXCLUDED.note,updated_at=now()
           RETURNING note,updated_at""", u["id"], cid, b.note)
    return dict(row)


@r.patch("/channels/{cid}/posts/{msg_id}/ad")
async def mark_ad(cid: int, msg_id: int, b: AdMarkIn, u=Depends(current_user)):
    await own(u["id"], cid)
    row = await db.pool.fetchrow(
        """UPDATE telegram_posts p SET is_ad=$3,ad_cost=$4,ad_revenue=$5,ad_note=$6,updated_at=now()
           FROM telegram_channels c
           WHERE p.channel_id=c.id AND c.user_id=$1 AND c.id=$2 AND p.msg_id=$7
           RETURNING p.msg_id,p.is_ad,p.ad_cost,p.ad_revenue,p.ad_note""",
        u["id"], cid, b.is_ad, b.cost, b.revenue, b.note, msg_id)
    if not row:
        raise HTTPException(404, "Публикация не найдена")
    return dict(row)


@r.get("/finance")
async def finance_list(u=Depends(current_user), limit: int = Query(100, ge=1, le=500), channel_id: int | None = None):
    # Finance is scoped to a single channel when channel_id is supplied.
    if channel_id is not None:
        await own(u["id"], channel_id)
        rows = await db.pool.fetch(
            """SELECT id,channel_id,post_id,kind,amount,currency,category,note,occurred_at,created_at
               FROM finance_entries WHERE user_id=$1 AND channel_id=$2
               ORDER BY occurred_at DESC,id DESC LIMIT $3""", u["id"], channel_id, limit)
        totals = await db.pool.fetchrow(
            """SELECT COALESCE(sum(amount) FILTER(WHERE kind='income' AND currency='USD'),0)::float AS income,
                      COALESCE(sum(amount) FILTER(WHERE kind='expense' AND currency='USD'),0)::float AS expense
               FROM finance_entries WHERE user_id=$1 AND channel_id=$2""", u["id"], channel_id)
    else:
        rows = await db.pool.fetch(
            """SELECT id,channel_id,post_id,kind,amount,currency,category,note,occurred_at,created_at
               FROM finance_entries WHERE user_id=$1 ORDER BY occurred_at DESC,id DESC LIMIT $2""", u["id"], limit)
        totals = await db.pool.fetchrow(
            """SELECT COALESCE(sum(amount) FILTER(WHERE kind='income'),0)::float AS income,
                      COALESCE(sum(amount) FILTER(WHERE kind='expense'),0)::float AS expense
               FROM finance_entries WHERE user_id=$1""", u["id"])
    return {"items": [dict(x) for x in rows], "totals": dict(totals)}


@r.post("/finance")
async def finance_add(b: FinanceIn, u=Depends(current_user)):
    if b.channel_id is not None:
        await own(u["id"], b.channel_id)
    if b.post_id is not None:
        ok = await db.pool.fetchval(
            """SELECT 1 FROM telegram_posts p JOIN telegram_channels c ON c.id=p.channel_id
               WHERE p.id=$1 AND c.user_id=$2""", b.post_id, u["id"])
        if not ok:
            raise HTTPException(404, "Публикация не найдена")
    row = await db.pool.fetchrow(
        """INSERT INTO finance_entries(user_id,channel_id,post_id,kind,amount,currency,category,note,occurred_at)
           VALUES($1,$2,$3,$4,$5,$6,$7,$8,COALESCE($9,now()))
           RETURNING id,channel_id,post_id,kind,amount,currency,category,note,occurred_at,created_at""",
        u["id"], b.channel_id, b.post_id, b.kind, b.amount, b.currency.upper(), b.category, b.note, b.occurred_at)
    return dict(row)


@r.delete("/finance/{entry_id}")
async def finance_delete(entry_id: int, u=Depends(current_user)):
    result = await db.pool.execute("DELETE FROM finance_entries WHERE id=$1 AND user_id=$2", entry_id, u["id"])
    if result.endswith(" 0"):
        raise HTTPException(404, "Запись не найдена")
    return {"deleted": entry_id}


app.include_router(r)
