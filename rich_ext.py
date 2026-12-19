"""rich_ext -- Python Rich Message Tutorial, rendered inside the bot.

PagaLxOTP Ai · @PagaLOtpAi
Owner: 𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼 (@TheErenEra)

Every section is stored exactly as the owner wrote it (Raw HTML mode) and is
converted to the subset of HTML the Telegram Bot API actually accepts, then
sent as a banner photo caption so the picture rides along with every message.

Nothing here touches the existing keyboards: the tour lives behind /rich and
its own `rich:` callbacks.
"""

import asyncio
import html as htmllib
import json
import os
import re

# ---------------------------------------------------------------- constants
BANNER_FILE = "banner.jpg"
CAPTION_MAX = 1024
STORE = "rich.json"

DEFAULT_DELAY = 0.25      # block-to-block pace (fast, still one-by-one)
FAST_DELAY = 0.05
LINE_DELAY = 0.12

# ------------------------------------------------------------------ markup
# The eight sections, verbatim from the owner's tutorial (Raw HTML mode).
BLOCKS = [
    ("1. Heading \u2728", """<h1>Main Title</h1>
<h2>Subtitle</h2>
<h3>Heading 3</h3>
<h4>Heading 4</h4>
<h5>Heading 5</h5>"""),

    ("2. Paragraph \U0001f4dd", """<p>This is a standard paragraph of text. It wraps automatically and is used for the main body of your message.</p>"""),

    ("3. Bold &amp; Italic \U0001f171\ufe0f", """<p>This is <b>bold text</b>.</p>
<p>This is <i>italic text</i>.</p>
<p>This is <b><i>bold and italic text</i></b>.</p>"""),

    ("4. Code \U0001f4bb", """<p>Use <code>inline code</code> for short snippets.</p>"""),

    ("5. Table \U0001f4ca", """<table bordered striped>
    <tr>
        <th>Field</th>
        <th>Value</th>
    </tr>
    <tr>
        <td>1</td>
        <td>data</td>
    </tr>
    <tr>
        <td>2</td>
        <td>data</td>
    </tr>
    <tr>
        <td>3</td>
        <td>data</td>
    </tr>
    <tr>
        <td>4</td>
        <td>data</td>
    </tr>
</table>"""),

    ("6. Details &amp; Summary \U0001f4c2", """<details>
    <summary>Tap to expand</summary>
    <p>This is hidden content that only shows when you tap!</p>
</details>"""),

    ("7. Premium Emoji \u2728", """<p>Here is a premium emoji: <tg-emoji emoji-id="6217739736837000786">\u2705</tg-emoji></p>"""),

    ("8. Advanced Buttons \U0001f518", """<tg-button-row align="center">
    <tg-button width="50%" type="url" url="https://t.me/I_love_capri_sunn" style="primary">\U0001f680 Open URL</tg-button>
    <tg-button width="50%" type="callback_data" data="d" style="danger">\u274c Danger</tg-button>
</tg-button-row>

<tg-button-row align="center">
    <tg-button width="100%" type="url" url="https://t.me/I_love_capri_sunn" style="primary">\U0001f525 Full Width Button</tg-button>
</tg-button-row>

<tg-button-row align="center">
    <tg-button width="100%" type="callback_data" data="s" style="success">\u2705 Success</tg-button>
</tg-button-row>"""),
]

# tags the Bot API accepts inside parse_mode=HTML
_ALLOWED = {
    "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
    "code", "pre", "a", "blockquote", "tg-emoji", "tg-spoiler", "span",
}

_TAG_RE = re.compile(r"<[^>]+>")
_TAGNAME_RE = re.compile(r"<(/?)([a-zA-Z0-9-]+)([^>]*)>")
_HEAD_RE = re.compile(r"<h([1-5])[^>]*>(.*?)</h\1>", re.S | re.I)
_P_RE = re.compile(r"<p[^>]*>(.*?)</p>", re.S | re.I)
_TABLE_RE = re.compile(r"<table[^>]*>(.*?)</table>", re.S | re.I)
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t([hd])[^>]*>(.*?)</t\1>", re.S | re.I)
_DETAILS_RE = re.compile(r"<details[^>]*>(.*?)</details>", re.S | re.I)
_SUMMARY_RE = re.compile(r"<summary[^>]*>(.*?)</summary>", re.S | re.I)
_BTNROW_RE = re.compile(r"<tg-button-row[^>]*>(.*?)</tg-button-row>", re.S | re.I)
_BTN_RE = re.compile(r"<tg-button([^>]*)>(.*?)</tg-button>", re.S | re.I)
_ATTR_RE = re.compile(r'([a-zA-Z_-]+)\s*=\s*"([^"]*)"')


def _attr(blob, name, default=""):
    for k, v in _ATTR_RE.findall(blob or ""):
        if k.lower() == name:
            return v
    return default


def _clean(fragment):
    """Strip tags that are not in the Bot API allow-list."""
    def keep(m):
        return m.group(0) if m.group(2).lower() in _ALLOWED else ""
    return _TAGNAME_RE.sub(keep, fragment)


def _table_to_pre(body):
    """Render <table> as an aligned <pre> grid (Telegram has no tables)."""
    rows = []
    for tr in _ROW_RE.findall(body):
        cells = [re.sub(r"\s+", " ", _TAG_RE.sub("", c)).strip()
                 for _, c in _CELL_RE.findall(tr)]
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    cols = max(len(r) for r in rows)
    widths = [0] * cols
    for r in rows:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], len(c))
    lines = []
    for r in rows:
        pad = [c.ljust(widths[i]) for i, c in enumerate(r)]
        lines.append("  ".join(pad).rstrip())
    return "<pre>" + htmllib.escape("\n".join(lines)) + "</pre>"


def _details_to_block(body):
    """<details> has no Telegram equivalent -- summary becomes a bold lead-in
    and the body becomes a collapsible-looking blockquote."""
    summary = ""
    m = _SUMMARY_RE.search(body)
    if m:
        summary = _TAG_RE.sub("", m.group(1)).strip()
        body = body[:m.start()] + body[m.end():]
    inner = re.sub(r"\s+", " ", _TAG_RE.sub(" ", body)).strip()
    out = ""
    if summary:
        out += "<b>%s</b>" % htmllib.escape(summary)
    if inner:
        out += ("\n" if out else "") + "<blockquote>%s</blockquote>" % htmllib.escape(inner)
    return out


def normalize(raw):
    """Raw tutorial HTML -> Bot-API-safe HTML."""
    out = raw

    # button rows become a real InlineKeyboardMarkup -- never caption text
    out = _BTNROW_RE.sub("", out)
    # tables first (they swallow their own <tr>/<td>)
    out = _TABLE_RE.sub(lambda m: _table_to_pre(m.group(1)), out)
    # details / summary
    out = _DETAILS_RE.sub(lambda m: _details_to_block(m.group(1)), out)
    # headings: h1/h2 bold, h3 bold-italic, h4/h5 italic
    def _head(m):
        lvl = int(m.group(1))
        txt = m.group(2).strip()
        if lvl <= 2:
            return "<b>%s</b>" % txt
        if lvl == 3:
            return "<b><i>%s</i></b>" % txt
        return "<i>%s</i>" % txt
    out = _HEAD_RE.sub(_head, out)
    # paragraphs -> their own line
    out = _P_RE.sub(lambda m: m.group(1).strip() + "\n", out)
    # line breaks / divs / lists
    out = re.sub(r"<br\s*/?>", "\n", out, flags=re.I)
    out = re.sub(r"</?(div|span|section|article|ul|ol|li)[^>]*>", "", out, flags=re.I)
    # anything left that Telegram would choke on
    out = _clean(out)
    # tidy blank lines
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def extract_buttons(raw, B):
    """<tg-button-row>/<tg-button> -> list-of-lists of inline buttons."""
    rows = []
    for row_html in _BTNROW_RE.findall(raw):
        row = []
        for attrs, label in _BTN_RE.findall(row_html):
            text = re.sub(r"\s+", " ", _TAG_RE.sub("", label)).strip()
            kind = _attr(attrs, "type").lower()
            tone = _attr(attrs, "style").lower() or None
            url = _attr(attrs, "url")
            data = _attr(attrs, "data")
            if kind == "url" and url:
                row.append(B(text, url=url, tone=tone))
            elif data:
                # keep the tutorial's own ids but namespace them so the
                # tour can answer them without touching real routes
                cb = data if data.startswith("rich:") else "rich:demo:" + data
                row.append(B(text, cb, tone=tone))
            else:
                row.append(B(text, "rich:all", tone=tone))
        if row:
            rows.append(row)
    return rows


def ctx_from(g):
    """Bridge the live app.py globals into the tour."""
    return {
        "BASE_DIR": g.get("BASE_DIR") or os.getcwd(),
        "DATA_DIR": g.get("DATA_DIR") or os.path.join(g.get("BASE_DIR") or os.getcwd(), "data"),
        "tg": g.get("tg"),
        "http": g.get("http"),
        "outbound_proxy": g.get("outbound_proxy") or (lambda: None),
        "B": g.get("B"),
        "KB": g.get("KB"),
        "tone_rows": g.get("tone_rows"),
        "pe": g.get("pe"),
        "plain": g.get("plain"),
        "PREMIUM": g.get("PREMIUM") or {},
        "RULE": g.get("RULE") or "",
        "API_BASE": g.get("API_BASE") or "",
        "log": g.get("log") or (lambda m: None),
    }


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _write(path, payload):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1)
    except Exception:
        pass


class Tour:
    def __init__(self, bot, ctx):
        self.bot = bot
        self.c = ctx
        self.delay = DEFAULT_DELAY
        self.split_lines = True   # owner: everything arrives line by line
        self.lock = {}
        self.store_path = os.path.join(self.c["DATA_DIR"], STORE)
        self.store = _read(self.store_path, {})

    # ------------------------------------------------------------- banner
    def _banner_path(self):
        for rel in (os.path.join("assets", BANNER_FILE), BANNER_FILE):
            p = os.path.join(self.c["BASE_DIR"], rel)
            if os.path.isfile(p):
                return p
        return None

    async def _upload(self, chat_id, caption, markup):
        import aiohttp
        path = self._banner_path()
        if not path:
            return {"ok": False, "description": "banner image not found"}
        sess = await self.c["http"]()
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        if caption:
            form.add_field("caption", caption[:CAPTION_MAX])
            form.add_field("parse_mode", "HTML")
        if markup:
            form.add_field("reply_markup", json.dumps(markup))
        fh = open(path, "rb")
        try:
            form.add_field("photo", fh, filename=os.path.basename(path),
                           content_type="image/jpeg")
            async with sess.post(self.c["API_BASE"] + "sendPhoto", data=form,
                                 proxy=self.c["outbound_proxy"](),
                                 timeout=aiohttp.ClientTimeout(total=180)) as resp:
                res = await resp.json(content_type=None)
        finally:
            fh.close()
        if res.get("ok"):
            sizes = (res.get("result") or {}).get("photo") or []
            fid = sizes[-1].get("file_id") if sizes else None
            if fid:
                self.store["photo_id"] = fid
                _write(self.store_path, self.store)
                self.c["log"]("rich banner cached: %s" % fid[:24])
        return res

    async def banner(self, chat_id, caption="", rows=None):
        """Send the banner picture carrying `caption` -- every tour message
        goes through here so the picture is always attached."""
        markup = self.c["KB"](rows) if rows else None
        if len(caption) > CAPTION_MAX:
            caption = caption[:CAPTION_MAX - 1] + "\u2026"
        fid = self.store.get("photo_id")
        if fid:
            res = await self.c["tg"](
                "sendPhoto", chat_id=chat_id, photo=fid, caption=caption,
                parse_mode="HTML",
                **({"reply_markup": markup} if markup else {}))
            if res.get("ok"):
                return res
            if "file" in str(res.get("description", "")).lower():
                self.store.pop("photo_id", None)
                _write(self.store_path, self.store)
                fid = None
        res = await self._upload(chat_id, caption, markup)
        if not res.get("ok") and self.c.get("plain"):
            desc = str(res.get("description", "")).lower()
            if any(k in desc for k in ("custom_emoji", "entity", "can't parse",
                                       "unsupported", "caption")):
                res = await self._upload(chat_id, self.c["plain"](caption), markup)
        # a Bot API build without `style` would reject the whole keyboard
        if not res.get("ok") and rows and "style" in json.dumps(markup or {}):
            flat = [[{k: v for k, v in b.items() if k != "style"} for b in r]
                    for r in rows]
            res = await self.c["tg"](
                "sendPhoto", chat_id=chat_id,
                photo=self.store.get("photo_id") or "",
                caption=caption, parse_mode="HTML",
                reply_markup=self.c["KB"](flat))
        return res

    # ------------------------------------------------------------- render
    def render(self, idx):
        title, raw = BLOCKS[idx]
        rows = extract_buttons(raw, self.c["B"])
        body = normalize(raw)
        return title, body, rows

    async def send_block(self, chat_id, idx, tail=None):
        title, body, rows = self.render(idx)
        if tail:
            rows = rows + tail
        if not rows:
            rows = [[self.c["B"]("Home", "home", icon="king")]]

        atomic = ("<pre>" in body) or ("<blockquote>" in body)
        if self.split_lines and body and not atomic:
            lines = [ln for ln in body.split("\n") if ln.strip()]
            if len(lines) > 1:
                res = None
                for i, ln in enumerate(lines):
                    cap = ("<b>%s</b>\n\n%s" % (title, ln)) if i == 0 else ln
                    last = (i == len(lines) - 1)
                    res = await self.banner(chat_id, cap, rows if last else None)
                    await asyncio.sleep(LINE_DELAY)
                return res

        caption = "<b>%s</b>\n\n%s" % (title, body) if body else "<b>%s</b>" % title
        if len(caption) > CAPTION_MAX:
            await self.banner(chat_id, "<b>%s</b>" % title)
            return await self.bot.send(chat_id, body, rows)
        return await self.banner(chat_id, caption, rows)

    async def run(self, chat_id, only=None):
        if self.lock.get(chat_id):
            return
        self.lock[chat_id] = True
        try:
            if only is not None:
                return await self.send_block(chat_id, only)
            for i in range(len(BLOCKS)):
                try:
                    await self.send_block(chat_id, i)
                except Exception as exc:
                    self.c["log"]("rich block %d: %s" % (i + 1, exc))
                await asyncio.sleep(self.delay)
        finally:
            self.lock.pop(chat_id, None)

    # --------------------------------------------------------------- menu
    def menu_rows(self):
        B = self.c["B"]
        return [
            [B("All 8 Sections", "rich:all", tone="success"),
             B("Fast Mode", "rich:fast", tone="primary")],
            [B("Line by Line", "rich:mode", tone="primary")],
            [B("1 Heading", "rich:b:1"), B("2 Paragraph", "rich:b:2")],
            [B("3 Bold/Italic", "rich:b:3"), B("4 Code", "rich:b:4")],
            [B("5 Table", "rich:b:5"), B("6 Details", "rich:b:6")],
            [B("7 Premium Emoji", "rich:b:7"), B("8 Buttons", "rich:b:8")],
            [B("Home", "home", icon="king")],
        ]

    async def intro(self, chat_id):
        text = (
            "%s <b>PagaLxOTP Ai \u2014 PYTHON RICH MESSAGE TUTORIAL</b>\n"
            "%s\n"
            "<blockquote>Mode: <b>Raw HTML</b>\n"
            "8 sections \u00b7 headings, paragraph, bold/italic, code, "
            "table, details, premium emoji, advanced buttons.\n\n"
            "Every message arrives with the banner video attached, one "
            "block at a time \u2014 never all at once.</blockquote>"
        ) % (self.c["pe"]("gem", "\U0001f48e"), self.c["RULE"])
        return await self.banner(chat_id, text, self.menu_rows())

    # ------------------------------------------------------------ command
    async def command(self, chat_id, uid, text):
        arg = text[5:].strip().lower()
        if arg in ("fast",):
            self.delay = FAST_DELAY
            return await self.banner(
                chat_id, "<b>Pace</b> \u00bb <b>%dms</b> between blocks"
                % int(self.delay * 1000), self.menu_rows())
        if arg in ("line", "lines"):
            self.split_lines = not self.split_lines
            return await self.banner(
                chat_id, "<b>Line mode</b> \u00bb <b>%s</b>"
                % ("ON" if self.split_lines else "OFF"), self.menu_rows())
        if arg in ("slow",):
            self.delay = 0.6
            return await self.banner(
                chat_id, "<b>Pace</b> \u00bb <b>%dms</b>"
                % int(self.delay * 1000), self.menu_rows())
        if arg in ("test",):
            return await self.dry(chat_id)
        if arg.isdigit():
            n = int(arg)
            if 1 <= n <= len(BLOCKS):
                return await self.run(chat_id, only=n - 1)
        if arg in ("all", "run"):
            return await self.run(chat_id)
        return await self.intro(chat_id)

    # ----------------------------------------------------------- dispatch
    async def dispatch(self, data, chat_id, uid, mid, cb_id):
        if data == "rich:all":
            return await self.run(chat_id)
        if data == "rich:menu":
            return await self.intro(chat_id)
        if data == "rich:fast":
            self.delay = FAST_DELAY
            return await self.banner(
                chat_id, "<b>Fast mode on</b> \u00bb <b>%dms</b>"
                % int(self.delay * 1000), self.menu_rows())
        if data == "rich:mode":
            self.split_lines = not self.split_lines
            return await self.banner(
                chat_id, "<b>Line mode</b> \u00bb <b>%s</b>"
                % ("ON" if self.split_lines else "OFF"), self.menu_rows())
        if data.startswith("rich:b:"):
            try:
                n = int(data[7:])
            except ValueError:
                return await self.intro(chat_id)
            if 1 <= n <= len(BLOCKS):
                return await self.run(chat_id, only=n - 1)
            return await self.intro(chat_id)
        if data.startswith("rich:demo:"):
            tag = data[10:]
            label = {"d": "Danger", "s": "Success"}.get(tag, tag)
            return await self.bot.answer(cb_id, "%s button works \u2713" % label)
        return await self.intro(chat_id)

    # ---------------------------------------------------------------- dry
    async def dry(self, chat_id):
        """Offline report: what each block will look like on the wire."""
        out = []
        for i, (title, _raw) in enumerate(BLOCKS):
            t, body, rows = self.render(i)
            cap = "<b>%s</b>\n\n%s" % (t, body) if body else "<b>%s</b>" % t
            bad = sorted({m.group(2).lower()
                          for m in _TAGNAME_RE.finditer(cap)
                          if m.group(2).lower() not in _ALLOWED})
            out.append("%d. %s\n   caption %d chars \u00b7 %d button row(s)%s"
                       % (i + 1, t, len(cap), len(rows),
                          ("  \u26a0 " + ",".join(bad)) if bad else ""))
        return await self.bot.send(
            chat_id,
            "<b>PAGALXOTP \u00b7 RICH TOUR \u00b7 DRY RUN</b>\n<pre>%s</pre>"
            % htmllib.escape("\n".join(out)),
            [[self.c["B"]("All 8 Sections", "rich:all", tone="success")]])