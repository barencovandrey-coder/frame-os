import statistics
from datetime import datetime, timedelta, timezone

from . import db

WINDOW = 30  # метрики считаются по последним 30 публикациям

NOTES = [
    "Просмотры это счётчик просмотров поста из Telegram, а не охват и не уникальные пользователи: такие данные доступны только администраторам через статистику канала.",
    "История подписчиков строится из собственных замеров backend и начинается с момента добавления канала.",
    "ERR = (ср. реакции + ср. пересылки) / ср. просмотры × 100%. Комментарии в ERR не входят.",
]


async def growth(cid, subs, delta):
    start = datetime.now(timezone.utc) - delta
    q = "SELECT subs, taken_at FROM telegram_subscriber_snapshots WHERE channel_id=$1 "
    row, partial = await db.pool.fetchrow(q + "AND taken_at<=$2 ORDER BY taken_at DESC LIMIT 1", cid, start), False
    if not row:  # истории за весь период ещё нет: считаем от самого раннего замера
        row, partial = await db.pool.fetchrow(q + "ORDER BY taken_at ASC LIMIT 1", cid), True
    if not row:
        return None
    base = row["subs"]
    return {"abs": subs - base, "pct": round((subs - base) / base * 100, 2) if base else None,
            "partial": partial, "since": row["taken_at"].isoformat()}


async def compute(ch):
    cid, subs = ch["id"], ch["subs"] or 0
    posts = await db.pool.fetch(
        "SELECT views, forwards, reactions, replies FROM telegram_posts WHERE channel_id=$1 ORDER BY posted_at DESC LIMIT $2", cid, WINDOW)
    n = len(posts)
    avg = lambda k: sum(p[k] or 0 for p in posts) / n if n else 0
    v, r, f = avg("views"), avg("reactions"), avg("forwards")
    replies = [p["replies"] for p in posts if p["replies"] is not None]
    w = await db.pool.fetchrow("SELECT count(*) c, min(posted_at) m FROM telegram_posts WHERE channel_id=$1 AND posted_at>now()-interval '28 days'", cid)
    span = 28
    if w["m"]:
        span = min(28, max(7, (datetime.now(timezone.utc) - w["m"]).total_seconds() / 86400))
    return {
        "audience": {"subs": subs, "growth": {k: await growth(cid, subs, d) for k, d in
                                               (("24h", timedelta(hours=24)), ("7d", timedelta(days=7)), ("30d", timedelta(days=30)))}},
        "posts": {"count": n, "avg_views": round(v, 1), "median_views": statistics.median([p["views"] for p in posts]) if n else 0,
                  "avg_reactions": round(r, 2), "avg_forwards": round(f, 2),
                  "avg_replies": round(sum(replies) / len(replies), 2) if replies else None,
                  "posts_per_week": round(w["c"] / span * 7, 2)},
        "rates": {"err": round((r + f) / v * 100, 2) if v else None, "view_rate": round(v / subs * 100, 2) if subs else None},
        "notes": NOTES,
    }


async def history(cid, days):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    subs = await db.pool.fetch("SELECT taken_at, subs FROM telegram_subscriber_snapshots WHERE channel_id=$1 AND taken_at>=$2 ORDER BY taken_at", cid, since)
    daily = await db.pool.fetch(
        """SELECT date_trunc('day', posted_at) d, count(*) c, avg(views) v, avg(reactions) r, avg(forwards) f
           FROM telegram_posts WHERE channel_id=$1 AND posted_at>=$2 GROUP BY 1 ORDER BY 1""", cid, since)
    return {"subscribers": [{"t": s["taken_at"].isoformat(), "subs": s["subs"]} for s in subs],
            "daily": [{"day": d["d"].date().isoformat(), "posts": d["c"], "avg_views": round(float(d["v"]), 1),
                       "avg_reactions": round(float(d["r"]), 2), "avg_forwards": round(float(d["f"]), 2),
                       "err": round(float(d["r"] + d["f"]) / float(d["v"]) * 100, 2) if d["v"] else None} for d in daily]}
