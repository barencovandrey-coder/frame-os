import re


class UserError(Exception):
    """Ошибка, понятная пользователю (HTTP 400)."""


def parse_ref(raw: str):
    """@username, t.me/username, t.me/c/ID/..., числовой ID -> str (username) или int (ID канала)."""
    s = (raw or "").strip()
    m = re.match(r"^(?:https?://)?(?:t|telegram)\.me/(.+)$", s, re.I)
    if m:
        p = m.group(1).split("?")[0].strip("/").split("/")
        if p[0].startswith("+") or p[0] == "joinchat":
            raise UserError("Это invite-ссылка приватного канала. Вступите в канал этим аккаунтом и добавьте его по ID.")
        if p[0] == "c" and len(p) > 1 and p[1].isdigit():
            return chan_id(int(p[1]))
        if p[0] == "s" and len(p) > 1:
            p = p[1:]
        s = p[0]
    s = s.lstrip("@")
    if re.fullmatch(r"-?\d+", s):
        return chan_id(int(s))
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", s):
        return s
    raise UserError("Не удалось распознать канал. Укажите @username, ссылку t.me или ID.")


def chan_id(n: int) -> int:
    s = str(abs(n))
    return int(s[3:]) if s.startswith("100") and len(s) > 10 else abs(n)
