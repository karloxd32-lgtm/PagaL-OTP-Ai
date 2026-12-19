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


def rich_ready() -> bool:
    if STATE["ok"] is False and time.time() >= STATE["off_until"]:
        STATE["ok"] = None
    return STATE["ok"] is not False


def rich_unsupported(msg: str) -> bool:
    """True only for *permanent* errors -- a missing method, not a hiccup."""
    m = (msg or "").lower()
    return any(k in m for k in (
        "unknown method", "method not found", "no such method",
        "not implemented", "unsupported", "404 not found",
    ))


def _note_fail(msg: str) -> None:
    if rich_unsupported(msg):
        STATE["ok"] = False
        return
    STATE["fails"] += 1
    if STATE["fails"] >= _FAIL_LIMIT:
        STATE["off_until"] = time.time() + _OFF_SECONDS
        STATE["fails"] = 0


def _note_ok() -> None:
    STATE["ok"] = True
    STATE["fails"] = 0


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


def esc(x) -> str:
    return _html.escape(str(x if x is not None else ""), quote=False)


def em(name: str, fb: str = "") -> str:
    """Premium emoji via the bot's own map (falls back to a plain glyph)."""
    fn = CTX.get("pe")
    if fn:
        try:
            return fn(name, fb or "\u2b50")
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
    out = "<h1>" + em(icon, _FIRE) + " " + title + "</h1>"
    if tag:
        out += "<p><mark><b>" + tag + "</b></mark></p>"
    if subtitle:
        out += "<blockquote>" + subtitle + "</blockquote>"
    return out


def sec(title, icon="star") -> str:
    return "<h3>" + em(icon, _STAR) + " " + title + "</h3>"


def subsec(title, icon="star") -> str:
    return "<h4>" + em(icon, _STAR) + " " + title + "</h4>"


def divider() -> str:
    return "<hr/>"


def kv_table(rows, head=None) -> str:
    out = ["<table bordered striped compact>"]
    if head:
        out.append("<tr><th>" + str(head[0]) + "</th><th>" + str(head[1]) + "</th></tr>")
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
            + " <b>" + summary + "</b></summary>" + body + "</details>")


def note(text, icon="info") -> str:
    return "<blockquote>" + em(icon, _INFO) + " " + text + "</blockquote>"


def bullet(text, icon="check") -> str:
    return "<p>" + em(icon, _CHECK) + " " + text + "</p>"


def statline(items) -> str:
    parts = []
    for it in items:
        icon, label, val = (list(it) + ["", "", ""])[:3]
        parts.append(em(icon, _STAR) + " <b>" + str(val) + "</b> <i>" + str(label) + "</i>")
    return "<p>" + "  \u2502  ".join(parts) + "</p>"


def pbar(pct, width=12) -> str:
    try:
        pct = max(0, min(100, int(float(pct or 0))))
    except Exception:
        pct = 0
    fill = int(round(width * pct / 100.0))
    return _BLOCK * fill + _SHADE * (width - fill)


def image_tag(url=None) -> str:
    """Top-of-message banner picture (`<img src>` -> native photo block)."""
    url = url if url is not None else CTX.get("banner_url")
    if not url:
        return ""
    return '<img src="' + esc(url) + '"/>'


# kept for older callers -- the banner is a picture now, not a video
video_tag = image_tag


# --------------------------------------------------------------------------- #
#  Legacy newline HTML  ->  rich HTML
# --------------------------------------------------------------------------- #
_BLOCK_OPEN = re.compile(r"^\s*<(blockquote|pre|details|table|video)\b", re.I)
_BLOCK_CLOSE = re.compile(r"</(blockquote|pre|details|table|video)>\s*$", re.I)
_RICH_ATOM = re.compile(r"^\s*<(h[1-5]|hr|table|details|video|footer|mark)\b", re.I)


def _is_rule(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    rule = CTX.get("rule") or ("\u2501" * 15)
    if s == rule:
        return True
    return bool(re.fullmatch(r"[\u2500\u2501\u2550\u2014\u2015\-]{6,}", s))


def to_rich(text: str) -> str:
    """Convert the bot's newline-separated HTML into rich-message HTML."""
    if not text:
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    buf = []
    depth_tag = None

    for raw in lines:
        line = raw.rstrip()
        if depth_tag:
            buf.append(line)
            if _BLOCK_CLOSE.search(line) or ("</" + depth_tag in line.lower()):
                out.append("\n".join(buf))
                buf, depth_tag = [], None
            continue

        if not line.strip():
            continue

        m = _BLOCK_OPEN.match(line)
        if m:
            tag = m.group(1).lower()
            if _BLOCK_CLOSE.search(line) and line.lower().count("</" + tag) >= 1:
                out.append(line)
            else:
                depth_tag = tag
                buf = [line]
            continue

        if _is_rule(line):
            out.append("<hr/>")
            continue

        if _RICH_ATOM.match(line):
            out.append(line)
            continue

        # already a single-line paragraph (from statline/bullet/note helpers)
        if line.lstrip().startswith("<p") and line.rstrip().endswith("</p>"):
            out.append(line.strip())
            continue

        out.append("<p>" + line.strip() + "</p>")

    if buf:
        out.append("\n".join(buf))
    return "".join(out)


# --------------------------------------------------------------------------- #
#  Rich HTML  ->  plain HTML  (fallback tier 2)
# --------------------------------------------------------------------------- #
_VID_RE = re.compile(r"<(?:video|img|audio|tg-collage|tg-slideshow|tg-map)\b[^>]*>", re.I)
_VID_CLOSE_RE = re.compile(r"</(?:video|img|audio|tg-collage|tg-slideshow|tg-map)>", re.I)
_TGEMOJI_RE = re.compile(r'<tg-emoji\b[^>]*>(.*?)</tg-emoji>', re.S)


def strip_tg_emoji(text: str) -> str:
    return _TGEMOJI_RE.sub(r"\1", text or "")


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


# --------------------------------------------------------------------------- #
#  Send / edit
# --------------------------------------------------------------------------- #
async def send_rich(chat_id, html, rows=None, *, media_url=None,
                    banner=True, edit_id=None, disable_preview=True,
                    reply_to=None):
    """Send (or edit) a native rich message, degrading gracefully.

    Tier 1  sendRichMessage  with the <video> banner + real inline buttons
    Tier 2  sendMessage      HTML, tables flattened to bullets
    Tier 3  sendMessage      plain text, no premium emoji

    `rows` is the bot's own row list -- handed to KB() untouched, so every
    button keeps its label, order, colour and icon.
    """
    tg = CTX["tg"]
    kb = CTX["kb"]
    markup = kb(rows) if (rows and kb) else None

    rich_html = to_rich(html)
    if banner:
        v = video_tag(media_url)
        if v:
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
        if edit_id and any(k in low for k in (
                "there is no text", "can't be edited", "message can't be edited",
                "message to edit not found", "no text", "document_invalid")):
            edit_id = None

    # ---------------- tier 2: legacy HTML ----------------
    plain = rich_to_plain(rich_html)
    payload = {"chat_id": chat_id, "text": plain, "parse_mode": "HTML",
               "disable_web_page_preview": disable_preview}
    if markup:
        payload["reply_markup"] = markup
    if edit_id:
        payload["message_id"] = edit_id
        res = await tg("editMessageText", **payload)
        if res.get("ok"):
            return res
        if "not modified" in str(res.get("description") or "").lower():
            return res
        payload.pop("message_id", None)
    res = await tg("sendMessage", **payload)
    if res.get("ok"):
        return res

    # ---------------- tier 3: plain text, no premium ----------------
    payload = {"chat_id": chat_id, "text": strip_tg_emoji(plain)}
    if markup:
        payload["reply_markup"] = markup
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