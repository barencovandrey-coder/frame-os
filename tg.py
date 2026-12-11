import asyncio
import time

from telethon import TelegramClient, errors
from telethon.sessions import StringSession
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.types import Channel, PeerChannel

from . import db
from .config import TG_API_HASH, TG_API_ID
from .refs import UserError
from .security import dec, enc


class Flood(Exception):
    def __init__(self, sec):
        self.sec = int(sec)


clients: dict = {}      # user_id -> TelegramClient
locks: dict = {}        # user_id -> asyncio.Lock (запросы одного аккаунта идут по очереди)
pending: dict = {}      # user_id -> (client, phone, phone_code_hash), только в памяти
flood_until: dict = {}  # user_id -> unix time


def lock(uid):
    return locks.setdefault(uid, asyncio.Lock())


def mk(session=""):
    if not (TG_API_ID and TG_API_HASH):
        raise UserError("На сервере не заданы TG_API_ID и TG_API_HASH")
    # flood_sleep_threshold=0: FloodWait не засыпает внутри Telethon, его обрабатывает планировщик
    return TelegramClient(StringSession(session), TG_API_ID, TG_API_HASH, flood_sleep_threshold=0,
                          connection_retries=3, request_retries=2)


async def client_for(uid):
    c = clients.get(uid)
    if c and c.is_connected():
        return c
    row = await db.pool.fetchrow("SELECT session_enc FROM telegram_accounts WHERE user_id=$1 AND status='connected'", uid)
    if not row:
        return None
    c = mk(dec(row["session_enc"]))
    await c.connect()
    if not await c.is_user_authorized():
        await db.pool.execute("UPDATE telegram_accounts SET status='revoked', updated_at=now() WHERE user_id=$1", uid)
        await c.disconnect()
        return None
    clients[uid] = c
    return c


async def send_code(uid, phone):
    old = pending.pop(uid, None)
    if old:
        await old[0].disconnect()
    c = mk()
    await c.connect()
    try:
        sent = await c.send_code_request(phone)
    except errors.FloodWaitError as e:
        await c.disconnect()
        raise Flood(e.seconds)
    except errors.PhoneNumberInvalidError:
        await c.disconnect()
        raise UserError("Неверный номер телефона")
    pending[uid] = (c, phone, sent.phone_code_hash)


async def _finish(uid, c, phone):
    me = await c.get_me()
    await db.pool.execute(
        """INSERT INTO telegram_accounts(user_id,phone,tg_user_id,session_enc,status) VALUES($1,$2,$3,$4,'connected')
           ON CONFLICT(user_id) DO UPDATE SET phone=$2,tg_user_id=$3,session_enc=$4,status='connected',updated_at=now()""",
        uid, phone, me.id, enc(c.session.save()))
    pending.pop(uid, None)
    clients[uid] = c


async def verify_code(uid, code):
    p = pending.get(uid)
    if not p:
        raise UserError("Сначала запросите код")
    c, phone, h = p
    try:
        await c.sign_in(phone, code, phone_code_hash=h)
    except errors.SessionPasswordNeededError:
        return "2fa"
    except (errors.PhoneCodeInvalidError, errors.PhoneCodeExpiredError):
        raise UserError("Неверный или просроченный код")
    except errors.FloodWaitError as e:
        raise Flood(e.seconds)
    await _finish(uid, c, phone)
    return "ok"


async def verify_2fa(uid, password):
    p = pending.get(uid)
    if not p:
        raise UserError("Сначала запросите код")
    c, phone, _ = p
    try:
        await c.sign_in(password=password)
    except errors.PasswordHashInvalidError:
        raise UserError("Неверный пароль 2FA")
    except errors.FloodWaitError as e:
        raise Flood(e.seconds)
    await _finish(uid, c, phone)


async def logout(uid):
    async with lock(uid):
        c = await client_for(uid)
        if c:
            try:
                await c.log_out()
            except Exception:
                pass
        clients.pop(uid, None)
        await db.pool.execute("UPDATE telegram_accounts SET status='logged_out', session_enc='', updated_at=now() WHERE user_id=$1", uid)


async def resolve(c, ref):
    """ref: str username или int ID канала. Приватные каналы доступны только если аккаунт в них состоит."""
    try:
        if isinstance(ref, int):
            await c.get_dialogs(limit=None)  # наполняет кэш сущностей, иначе ID не разрешится
            ent = await c.get_entity(PeerChannel(ref))
        else:
            ent = await c.get_entity(ref)
    except errors.FloodWaitError as e:
        raise Flood(e.seconds)
    except (errors.ChannelPrivateError, errors.ChannelInvalidError):
        raise UserError("Канал приватный: аккаунт не является его участником")
    except (ValueError, errors.UsernameNotOccupiedError, errors.UsernameInvalidError):
        raise UserError("Канал не найден или у аккаунта нет к нему доступа")
    if not isinstance(ent, Channel) or not ent.broadcast:
        raise UserError("Это не канал (группы и чаты не поддерживаются)")
    return ent


async def full_info(c, peer):
    try:
        f = await c(GetFullChannelRequest(peer))
    except errors.FloodWaitError as e:
        raise Flood(e.seconds)
    fc = f.full_chat
    return {"subs": fc.participants_count or 0, "about": fc.about or ""}


def media_type(m):
    for name in ("photo", "video", "voice", "audio", "gif", "document", "poll", "web_preview"):
        if getattr(m, name, None):
            return "link" if name == "web_preview" else name
    return "text"


def msg_row(m, username, tg_id):
    reactions = sum(r.count for r in m.reactions.results) if m.reactions else 0
    link = f"https://t.me/{username}/{m.id}" if username else f"https://t.me/c/{tg_id}/{m.id}"
    return dict(msg_id=m.id, posted_at=m.date, text=(m.message or "")[:4000], media=media_type(m), link=link,
                views=m.views or 0, forwards=m.forwards or 0, reactions=reactions,
                replies=m.replies.replies if m.replies else None)
