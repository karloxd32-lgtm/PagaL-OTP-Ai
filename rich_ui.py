"""
rich_ui.py -- native Telegram *rich message* layer for PagaLxOTP Ai.

Ported from the FreeVPS reference bot (`sendRichMessage` + `<table>` /
`<h1>`-`<h5>` / `<details>` / `<blockquote>` / `<mark>` / `<footer>` /
`<hr>` / `<video src>`).  Every tag below was probe-tested live against the
Bot API before it was written down:

    sendRichMessage   -> rich_message: {html, media}   (+ reply_markup)
    editMessageText   -> rich_message: {html}          (+ reply_markup)
    <p> per line      -> one paragraph block per line  (raw \n collapses!)
    <video src=URL>   -> a real `video` block (banner, native player)
    <tg-emoji id>     -> needs a VALID premium emoji id (the bot's own map)

Branding:
    Name    : PagaLxOTP Ai
    Bot     : @PagaLOtpAi
    Owner   : 𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼  (@TheErenEra)

The module is dependency-free: the bot injects its own `tg()`, `pe()`,
`KB()` and `BANNER_URL` through `bind()`, so the rich layer reuses the
*same* premium emoji the rest of the bot already renders.

Nothing here touches inline keyboards -- the caller passes the finished
`KB(rows)` dict straight through, so the 12 home buttons stay identical.
"""

import html as _html
import re
import time

# --------------------------------------------------------------------------- #
#  Rich-API health
# --------------------------------------------------------------------------- #
STATE = {"ok": None, "fails": 0, "off_until": 0.0, "level": 0}
_OFF_SECONDS = 600
_FAIL_LIMIT = 6

# method-level failures only: the API genuinely has no such method
_PERMANENT = (
    "unknown method", "method not found", "no such method",
    "not implemented", "404 not found",
)


def rich_ready() -> bool:
    now = time.time()
    if now < STATE["off_until"]:
        return False
    if STATE["ok"] is False:
        # cooldown over -> allow exactly one re-probe; if it fails again
        # _note_fail() pushes off_until forward, so we never hammer it
        STATE["ok"] = None
    return STATE["ok"] is not False


def rich_unsupported(msg: str) -> bool:
    """True only for *permanent* errors -- a missing method, not a hiccup."""
    m = (msg or "").lower()
    if any(k in m for k in _PERMANENT):
        return True
    # a bare "unsupported" is also how entity / media errors word themselves
    # ("unsupported start tag", "unsupported media type") -- those are not a
    # missing method and must not switch the transport off for good.
    return ("rich" in m) and ("unsupported" in m or "not supported" in m)


def _note_fail(msg: str) -> None:
    if rich_unsupported(msg):
        STATE["ok"] = False
        STATE["off_until"] = time.time() + _OFF_SECONDS
        STATE["fails"] = 0
        return
    STATE["fails"] += 1
    if STATE["fails"] >= _FAIL_LIMIT:
        STATE["off_until"] = time.time() + _OFF_SECONDS
        STATE["fails"] = 0


def _note_ok() -> None:
    STATE["ok"] = True
    STATE["fails"] = 0
    STATE["off_until"] = 0.0


# --------------------------------------------------------------------------- #
#  Context injected by the bot
# --------------------------------------------------------------------------- #
CTX = {
    "tg": None,
    "pe": None,
    "kb": None,
    "rule": "\u2501" * 15,
    "banner_url": "",
    "log": None,
}


def bind(**kw) -> None:
    CTX.update({k: v for k, v in kw.items() if v is not None})


def _log(msg: str) -> None:
    fn = CTX.get("log")
    if fn:
        try:
            fn(msg)
        except Exception:
            pass


def esc(x, quote: bool = False) -> str:
    return _html.escape(str(x if x is not None else ""), quote=quote)


def em(name: str, fb: str = "") -> str:
    """Premium emoji via the bot's own map (falls back to a plain glyph)."""
    fn = CTX.get("pe")
    if fn:
        try:
            got = fn(name, fb or "\u2b50")
            if got:
                return got
        except Exception:
            pass
    return fb or "\u2b50"


# --------------------------------------------------------------------------- #
#  Rich HTML building blocks  (all tags probe-verified)
# --------------------------------------------------------------------------- #
_FIRE = "\U0001F525"
_STAR = "\u2B50"
_INFO = "\u2139\uFE0F"
_CHECK = "\u2705"
_BLOCK = "\u25B0"
_SHADE = "\u25B1"


def hero(title, subtitle=None, icon="fire", tag=None) -> str:
    out = "<h1>" + em(icon, _FIRE) + " " + str(title or "") + "</h1>"
    if tag:
        out += "<p><mark><b>" + str(tag) + "</b></mark></p>"
    if subtitle:
        out += "<blockquote>" + str(subtitle) + "</blockquote>"
    return out


def sec(title, icon="star") -> str:
    return "<h3>" + em(icon, _STAR) + " " + str(title or "") + "</h3>"


def subsec(title, icon="star") -> str:
    return "<h4>" + em(icon, _STAR) + " " + str(title or "") + "</h4>"


def divider() -> str:
    return "<hr/>"


def kv_table(rows, head=None) -> str:
    if isinstance(rows, dict):
        rows = list(rows.items())
    out = ["<table bordered striped compact>"]
    if head:
        out.append("<tr><th>" + str(head[0]) + "</th><th>" + str(head[1])
                   + "</th></tr>")
    for k, v in rows:
        out.append("<tr><td>" + str(k) + "</td><td>" + str(v) + "</td></tr>")
    out.append("</table>")
    return "".join(out)


def grid_table(headers, rows) -> str:
    out = ["<table bordered striped compact><tr>"]
    out += ["<th><b>" + str(h) + "</b></th>" for h in headers]
    out.append("</tr>")
    for r in rows:
        out.append("<tr>" + "".join("<td>" + str(c) + "</td>" for c in r) + "</tr>")
    out.append("</table>")
    return "".join(out)


def fold(summary, body, icon="info", open_=False) -> str:
    op = " open" if open_ else ""
    return ("<details" + op + "><summary>" + em(icon, _INFO)
            + " <b>" + str(summary or "") + "</b></summary>"
            + str(body or "") + "</details>")


def note(text, icon="info") -> str:
    return "<blockquote>" + em(icon, _INFO) + " " + str(text or "") + "</blockquote>"


def bullet(text, icon="check") -> str:
    return "<p>" + em(icon, _CHECK) + " " + str(text or "") + "</p>"


def statline(items) -> str:
    parts = []
    for it in items:
        if isinstance(it, dict):
            icon = it.get("icon", "star")
            label = it.get("label", "")
            val = it.get("value", "")
        else:
            icon, label, val = (list(it) + ["", "", ""])[:3]
        parts.append(em(icon, _STAR) + " <b>" + str(val) + "</b> <i>"
                     + str(label) + "</i>")
    return "<p>" + "  \u2502  ".join(parts) + "</p>"


def pbar(pct, width=12) -> str:
    try:
        digits = re.sub(r"[^0-9.\-]", "", str(pct if pct is not None else 0))
        pct = max(0, min(100, int(float(digits or 0))))
    except Exception:
        pct = 0
    fill = int(round(width * pct / 100.0))
    return _BLOCK * fill + _SHADE * (width - fill)


def image_tag(url=None) -> str:
    """Top-of-message banner picture (`<img src>` -> native photo block)."""
    url = url if url is not None else CTX.get("banner_url")
    url = str(url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return ""
    return '<img src="' + esc(url, True) + '"/>'


# kept for older callers -- the banner is a picture now, not a video
video_tag = image_tag


# --------------------------------------------------------------------------- #
#  Legacy newline HTML  ->  rich HTML
# --------------------------------------------------------------------------- #
_BLOCK_TAGS = r"blockquote|pre|details|table|video"
_BLOCK_OPEN = re.compile(r"^\s*<(" + _BLOCK_TAGS + r")\b", re.I)
_BLOCK_CLOSE = re.compile(r"</(" + _BLOCK_TAGS + r")\s*>", re.I)
_RICH_ATOM = re.compile(
    r"^\s*<(h[1-5]|hr|table|details|summary|footer|mark|img|video|audio"
    r"|tg-collage|tg-slideshow|tg-map)\b", re.I)


def _is_rule(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    rule = CTX.get("rule") or ("\u2501" * 15)
    if s == rule:
        return True
    return bool(re.fullmatch(r"[\u2500\u2501\u2550\u2014\u2015\-]{6,}", s))


def _reflow(body: str) -> str:
    """Raw newlines collapse inside a rich block -- paragraph them instead."""
    out = []
    for ln in body.split("\n"):
        s = ln.strip()
        if not s:
            continue
        out.append(s if s.startswith("<") else "<p>" + s + "</p>")
    return "".join(out)


def _close_block(buf, tag: str) -> str:
    body = "\n".join(buf)
    if tag != "pre":
        body = _reflow(body)
    if not re.search(r"</" + tag + r"\s*>\s*$", body, re.I):
        body = body.rstrip() + "</" + tag + ">"
    return body


def to_rich(text: str) -> str:
    """Convert the bot's newline-separated HTML into rich-message HTML."""
    if not text:
        return ""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    buf = []
    tag = None

    for raw in lines:
        line = raw.rstrip()

        if tag:
            buf.append(line)
            if re.search(r"</" + tag + r"\s*>", line, re.I):
                out.append(_close_block(buf, tag))
                buf, tag = [], None
            continue

        if not line.strip():
            continue

        # a caller that lost its opening tag -- drop the stray closer,
        # an unbalanced tag makes Telegram reject the whole rich message
        if line.lstrip().startswith("</"):
            continue

        m = _BLOCK_OPEN.match(line)
        if m:
            t = m.group(1).lower()
            if re.search(r"</" + t + r"\s*>", line, re.I):
                out.append(line.strip())
            else:
                tag, buf = t, [line]
            continue

        if _is_rule(line):
            out.append("<hr/>")
            continue

        if _RICH_ATOM.match(line) or line.lstrip().startswith("<p"):
            out.append(line.strip())
            continue

        out.append("<p>" + line.strip() + "</p>")

    if tag:
        out.append(_close_block(buf, tag))
    elif buf:
        out.append("\n".join(buf))
    return "".join(out)


# --------------------------------------------------------------------------- #
#  Rich HTML  ->  plain HTML  (fallback tier 2)
# --------------------------------------------------------------------------- #
_VID_RE = re.compile(r"<(?:video|img|audio|tg-collage|tg-slideshow|tg-map)\b[^>]*>", re.I)
_VID_CLOSE_RE = re.compile(r"</(?:video|img|audio|tg-collage|tg-slideshow|tg-map)>", re.I)
_TGEMOJI_RE = re.compile(r'<tg-emoji\b[^>]*>(.*?)</tg-emoji>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_LIMIT = 4000


def strip_tg_emoji(text: str) -> str:
    return _TGEMOJI_RE.sub(r"\1", text or "")


def _cut(s: str, limit: int = _LIMIT) -> str:
    if len(s) <= limit:
        return s
    return s[:limit - 1].rstrip() + "\u2026"


def rich_to_plain(text: str) -> str:
    """Turn rich HTML into plain HTML that `parse_mode=HTML` accepts."""
    if not text:
        return ""
    s = text
    s = _VID_RE.sub("", s)
    s = _VID_CLOSE_RE.sub("", s)

    def _table(m):
        body = m.group(0)
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S | re.I)
        lines = []
        for r in rows:
            cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S | re.I)
            cells = [c.strip() for c in cells if c.strip()]
            if not cells:
                continue
            if len(cells) == 2:
                lines.append("\u2022 " + cells[0] + ": " + cells[1])
            else:
                lines.append("\u2022 " + " \u2502 ".join(cells))
        return "\n".join(lines)

    s = re.sub(r"<table[^>]*>.*?</table>", _table, s, flags=re.S | re.I)

    def _details(m):
        return "\n<b>" + (m.group(1) or "") + "</b>\n" + (m.group(2) or "")

    s = re.sub(r"<details[^>]*>\s*<summary>(.*?)</summary>(.*?)</details>",
               _details, s, flags=re.S | re.I)
    # a <details> that never got its </details> would still swallow the text
    s = re.sub(r"<details[^>]*>\s*<summary>(.*?)</summary>(.*)$",
               _details, s, flags=re.S | re.I)
    s = re.sub(r"</?details[^>]*>", "", s, flags=re.I)
    s = re.sub(r"</?summary[^>]*>", "", s, flags=re.I)
    s = re.sub(r"<h([1-5])[^>]*>(.*?)</h\1>", lambda m: "\n<b>" + m.group(2) + "</b>\n",
               s, flags=re.S | re.I)
    s = re.sub(r"<hr\s*/?>", "\n" + (CTX.get("rule") or ("\u2501" * 15)) + "\n", s, flags=re.I)
    s = re.sub(r"<footer[^>]*>(.*?)</footer>", lambda m: "\n" + m.group(1), s, flags=re.S | re.I)
    s = re.sub(r"<blockquote[^>]*>(.*?)</blockquote>",
               lambda m: "\n<i>" + m.group(1) + "</i>\n", s, flags=re.S | re.I)
    s = re.sub(r"</p>\s*<p[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<p[^>]*>", "", s, flags=re.I)
    s = re.sub(r"</p>", "\n", s, flags=re.I)
    s = re.sub(r"<mark[^>]*>(.*?)</mark>", r"\1", s, flags=re.S | re.I)
    s = strip_tg_emoji(s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def to_plain_text(text: str) -> str:
    """Tier-3 body: no markup at all (no parse_mode is sent with it)."""
    s = _TAG_RE.sub("", text or "")
    s = _html.unescape(s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# --------------------------------------------------------------------------- #
#  Send / edit
# --------------------------------------------------------------------------- #
# the edit target is gone / not editable -> a fresh message is the only way
_EDIT_GONE = (
    "there is no text", "can't be edited", "cant be edited",
    "message can't be edited", "message to edit not found",
    "no text", "document_invalid",
)


async def send_rich(chat_id, html, rows=None, *, media_url=None,
                    banner=True, edit_id=None, disable_preview=True,
                    reply_to=None):
    """Send (or edit) a native rich message, degrading gracefully.

    Tier 1  sendRichMessage  with the <video> banner + real inline buttons
    Tier 2  sendMessage      HTML, tables flattened to bullets
    Tier 3  sendMessage      plain text, no premium emoji, no markup

    `rows` is the bot's own row list -- handed to KB() untouched, so every
    button keeps its label, order, colour and icon.
    """
    tg = CTX.get("tg")
    kb = CTX.get("kb")
    if not callable(tg):
        return {"ok": False, "description": "rich_ui: tg() not bound"}
    markup = kb(rows) if (rows and callable(kb)) else None

    rich_html = to_rich(html)
    if banner:
        v = video_tag(media_url)
        if v and not rich_html.lstrip().startswith("<img"):
            rich_html = v + rich_html

    # ---------------- tier 1: rich ----------------
    if rich_ready():
        payload = {"chat_id": chat_id, "rich_message": {"html": rich_html}}
        if markup:
            payload["reply_markup"] = markup
        if edit_id:
            payload["message_id"] = edit_id
            method = "editMessageText"
        else:
            method = "sendRichMessage"
            if reply_to:
                payload["reply_to_message_id"] = reply_to
        res = await tg(method, **payload)
        if res.get("ok"):
            _note_ok()
            return res
        desc = str(res.get("description") or "")
        low = desc.lower()
        if edit_id and "not modified" in low:
            _note_ok()
            return res
        _note_fail(desc)
        _log("rich %s failed: %s" % (method, desc[:160]))
        if edit_id and any(k in low for k in _EDIT_GONE):
            edit_id = None

    # ---------------- tier 2: legacy HTML ----------------
    plain = _cut(rich_to_plain(rich_html))
    payload = {"chat_id": chat_id, "text": plain, "parse_mode": "HTML",
               "disable_web_page_preview": disable_preview}
    if markup:
        payload["reply_markup"] = markup
    if edit_id:
        e = dict(payload)
        e["message_id"] = edit_id
        res = await tg("editMessageText", **e)
        if res.get("ok"):
            return res
        low = str(res.get("description") or "").lower()
        if "not modified" in low:
            return res
        if not any(k in low for k in _EDIT_GONE):
            # flood wait / timeout / network -- posting a second copy here is
            # what used to leave two live panels with two sets of buttons
            _log("rich edit fallback failed: %s" % low[:140])
            return res

    res = await tg("sendMessage", **payload)
    if res.get("ok"):
        return res

    # ---------------- tier 3: plain text, no premium ----------------
    payload = {"chat_id": chat_id, "text": _cut(to_plain_text(plain))}
    if markup:
        payload["reply_markup"] = markup
    if reply_to and not edit_id:
        payload["reply_to_message_id"] = reply_to
    return await tg("sendMessage", **payload)


async def edit_rich(chat_id, message_id, html, rows=None, *, media_url=None,
                    banner=False):
    return await send_rich(chat_id, html, rows, media_url=media_url,
                           banner=banner, edit_id=message_id)


# --------------------------------------------------------------------------- #
#  Diagnostics
# --------------------------------------------------------------------------- #
def status() -> dict:
    return dict(STATE)


def reset() -> None:
    STATE.update({"ok": None, "fails": 0, "off_until": 0.0, "level": 0})
