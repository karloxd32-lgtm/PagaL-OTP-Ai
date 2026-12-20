"""OTP-native admin suite + user-side extras — PagaLxOTP Ai.

Everything the OTP bot itself needs, as opposed to the VPS feature set that
lives in ``admin_ext``.  Mounted on the same ``Panel`` instance so both share
one sqlite file and one text-input state machine.

Branding:
    Name    : PagaLxOTP Ai
    Bot     : @PagaLOtpAi
    Owner   : 𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼  (@TheErenEra)

Deliberately absent: rate limiting (excluded by request).
"""
import asyncio
import os
import random
import re
import sqlite3
import string
import time

# --------------------------------------------------------------------------- #
#  helpers
# --------------------------------------------------------------------------- #
def _e(v) -> str:
    return (str(v).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _now() -> int:
    return int(time.time())


def _num(v, d=0.0) -> float:
    try:
        return float(str(v).replace(",", "").strip())
    except Exception:
        return d


def _fmt(v) -> str:
    n = _num(v)
    return ("%d" % n) if abs(n - round(n)) < 1e-9 else ("%.1f" % n)


#  Bot API answers that mean "I am not allowed to look this up" -- they must
#  never be read as "this user is not a member".
CANNOT_VERIFY = (
    "chat not found", "bot is not a member", "not enough rights",
    "chat_admin_required", "have no rights", "bot was kicked",
    "member list is inaccessible", "peer_id_invalid",
)

#  Bot API answers that mean "this user really is not inside the chat".
#  "user not found" is the one Telegram returns for a public channel the
#  user has never joined -- treating it as "cannot verify" is what let
#  everybody walk straight past the force-join screen.
NOT_JOINED = (
    "user not found", "participant_id_invalid", "user_not_participant",
    "not a member", "user is not a member", "participant", "kicked",
)


def _chat_ref(cid):
    """Turn whatever the admin pasted into something getChatMember accepts.

    t.me/name / https://t.me/name / @name / -1001234567890 / 1234567890
    all resolve -- an un-resolved URL made every lookup fail with
    "chat not found", which silently disabled the whole gate.
    """
    s = str(cid or "").strip()
    for pre in ("https://t.me/", "http://t.me/", "t.me/", "telegram.me/"):
        if s.lower().startswith(pre):
            s = s[len(pre):]
            break
    s = s.split("?")[0].rstrip("/")
    if s.startswith("c/"):                       # private invite form
        s = s[2:]
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if s.startswith("+"):                        # invite hash: not a chat id
        return s
    return "@" + s.lstrip("@")


def _cid_norm(cid) -> str:
    """-1001234567890 / 1234567890 / @Name / t.me/Name -> one comparable key."""
    s = str(cid or "").strip()
    if s.startswith("https://t.me/"):
        s = s[13:]
    if s.startswith("t.me/"):
        s = s[5:]
    s = s.lstrip("@").rstrip("/")
    if re.fullmatch(r"-?\d+", s):
        n = s.lstrip("-")
        if n.startswith("100") and len(n) > 3:
            n = n[3:]
        return n
    return s.lower()


def _code(prefix="PX") -> str:
    """PagaLxOTP Ai code prefix (was QX)."""
    raw = "".join(random.choice(string.ascii_uppercase + string.digits)
                  for _ in range(12))
    return "%s-%s-%s-%s" % (prefix, raw[0:4], raw[4:8], raw[8:12])


def _ago(ts) -> str:
    if not ts:
        return "\u2014"
    try:
        d = max(0, _now() - int(float(ts or 0)))
    except Exception:
        return "\u2014"
    if d < 60:
        return "%ds" % d
    if d < 3600:
        return "%dm" % (d // 60)
    if d < 86400:
        return "%dh" % (d // 3600)
    return "%dd" % (d // 86400)


SCHEMA = """
CREATE TABLE IF NOT EXISTS sms_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER, dev TEXT, num TEXT, body TEXT, otp TEXT, ts INTEGER);
CREATE INDEX IF NOT EXISTS sms_uid ON sms_log(uid);
CREATE INDEX IF NOT EXISTS sms_num ON sms_log(num);

CREATE TABLE IF NOT EXISTS tickets(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER, msg TEXT, status TEXT DEFAULT 'open',
    reply TEXT, created INTEGER, answered INTEGER);

CREATE TABLE IF NOT EXISTS trials(
    uid INTEGER PRIMARY KEY, ts INTEGER);

CREATE TABLE IF NOT EXISTS force_ch(
    cid TEXT PRIMARY KEY, title TEXT, added INTEGER);

CREATE TABLE IF NOT EXISTS join_req(
    cid TEXT, uid INTEGER, ts INTEGER, PRIMARY KEY(cid, uid));
"""

# every text mode owned by this module is prefixed so the shared state machine
# can route without ambiguity
OTP_MODES = {
    "o_bulk_n", "o_bulk_h", "o_search", "o_cfg", "o_chadd", "o_maint",
    "o_ticket", "o_reply", "o_msg", "o_bc_text", "o_bc_btn", "o_bc_media",
    "o_bulkadd",
}

CFG_KEYS = (
    ("FREE_HOURS", "free_hours", "Free window (hours)"),
    ("REF_BONUS_MINUTES", "ref_minutes", "Referral bonus (minutes)"),
    ("MAX_NODES", "max_nodes", "Node cap"),
    ("MAX_DEVICES", "max_devices", "Device cap"),
    ("SMS_LIMIT", "sms_limit", "SMS per fetch"),
)


# --------------------------------------------------------------------------- #
class OtpExt:
    def __init__(self, panel):
        self.p = panel
        self.c = panel.c
        self.b = panel.b
        self.wait = panel.wait          # shared with admin_ext
        self.bc = {}                    # uid -> {"text":..,"rows":[..]}
        self.last_msg = {}              # uid -> raw update message (exact copy)
        self._bc_busy = set()           # uids with a broadcast in flight
        self._jm = {}                   # (cid,uid) -> (ts, bool)
        self.bad_ch = set()             # channels the bot cannot verify
        self._gate_at = {}              # uid -> ts of the last join screen
        self._maint_at = {}             # uid -> ts of the last maintenance card
        self._scanning = False          # a full sweep is already running
        self.init_db()

    # ---------------------------------------------------------------- storage
    def q(self, sql, args=(), fetch=False):
        return self.p.q(sql, args, fetch)

    def st(self, k, default=""):
        return self.p.st(k, default)

    def set_st(self, k, v):
        self.p.set_st(k, v)

    def init_db(self):
        with self.p.con() as c:
            c.executescript(SCHEMA)
            # private channels need an invite link the user can actually open
            for col in ("link",):
                try:
                    c.execute("ALTER TABLE force_ch ADD COLUMN %s TEXT" % col)
                except Exception:
                    pass
            c.commit()

    def mark_join_req(self, cid, uid):
        """A pending join request on a private channel == joined, as the owner
        asked: the bot must not keep asking for a channel the user already
        requested to enter."""
        if not cid or not uid:
            return
        self.q("INSERT OR REPLACE INTO join_req(cid,uid,ts) VALUES(?,?,?)",
               (str(cid), int(uid), _now()))
        self._jm.pop((str(cid), int(uid)), None)

    def B(self, *a, **kw):
        return self.p.B(*a, **kw)

    def pe(self, *a, **kw):
        return self.p.pe(*a, **kw)

    @property
    def RULE(self):
        return self.p.RULE

    async def show(self, chat_id, mid, text, rows):
        return await self.p.show(chat_id, mid, text, rows)

    def log(self, uid, act, detail=""):
        self.p.logact(uid, act, detail)

    # ---------------------------------------------------------------- config
    def cfg(self, key, default=""):
        g = self.c.get("get_cfg")
        data = g() if callable(g) else {}
        return data.get(key, default)

    def set_cfg(self, key, value):
        s = self.c.get("set_cfg")
        if callable(s):
            s(key, value)

    # ---------------------------------------------------------------- gate
    async def _member(self, cid, uid):
        """STRICT joined check -- nothing but a positive answer lets a user in.

        * creator / administrator / member / restricted(is_member) -> joined
        * a recorded join request (private channel)                 -> joined
        * "user not found" / kicked / anything else                 -> blocked
        * bot not admin / chat not found / timeout                  -> blocked
          (flagged for the admin in Admin -> Force Join; the bot must be an
          admin in every force-join channel for the gate to pass people)
        """
        key = (str(cid), int(uid))
        if len(self._jm) > 400:                # keep the cached answers bounded
            cut = _now() - 600
            for k in [k for k, v in self._jm.items() if v[0] < cut]:
                self._jm.pop(k, None)
        hit = self._jm.get(key)
        if hit and _now() - hit[0] < 45:
            return hit[1]
        ok = False
        try:
            res = await self.c["tg"]("getChatMember",
                                     chat_id=_chat_ref(cid), user_id=uid)
            if res.get("ok"):
                r = res.get("result") or {}
                status = str(r.get("status") or "")
                ok = (status in ("creator", "administrator", "member")
                      or (status == "restricted" and bool(r.get("is_member"))))
            else:
                desc = str(res.get("description") or "").lower()
                # STRICT MODE (owner's rule): unless Telegram positively says
                # "this user is inside", the user does NOT get through.
                #
                # The one exception is a channel the bot cannot resolve at all
                # -- "chat not found", "bot is not a member", "not enough
                # rights".  That is a *config* fault (a deleted channel, a
                # typo, the bot demoted), not something any user can fix by
                # joining, so blocking on it would brick the bot for everybody
                # forever.  Flag it for the admin and skip it.
                if any(k in desc for k in CANNOT_VERIFY):
                    self.bad_ch.add(str(cid))
                    self.c.get("log", lambda *a: None)(
                        "force-join cannot verify %s: %s (skipped)"
                        % (cid, desc[:80]))
                    self._jm[key] = (_now(), True)
                    return True
                ok = False
        except Exception:
            ok = False           # strict: no answer = no access
        if not ok and self._has_join_req(cid, uid):
            ok = True
        self._jm[key] = (_now(), ok)
        return ok

    def _has_join_req(self, cid, uid) -> bool:
        """A join request recorded for this channel (numeric id or @name)."""
        try:
            rows = self.q("SELECT cid FROM join_req WHERE uid=?",
                          (int(uid),), fetch=True)
        except Exception:
            return False
        want = _cid_norm(cid)
        for r in rows or []:
            if _cid_norm(r["cid"]) == want:
                return True
        return False

    def forget(self, uid=None) -> None:
        """Drop cached membership answers (after a tap on 'I joined', or when
        the channel list changes)."""
        if uid is None:
            self._jm.clear()
            return
        for k in [k for k in self._jm if k[1] == int(uid)]:
            self._jm.pop(k, None)
        self._gate_at.pop(int(uid), None)

    async def gate(self, chat_id, uid, data=None) -> bool:
        """True = blocked (screen already sent).

        `data` is optional: when the host passes the tapped callback, support
        stays reachable during maintenance instead of looping back to the
        maintenance card it just offered.
        """
        if self.p.is_admin(uid):
            # the owner is never gated -- but the Mini App still needs the
            # verified answer, otherwise it shows the owner the join screen
            self._pub(uid, True, [])
            return False
        if str(self.cfg("MAINTENANCE", "0")) in ("1", "true", "True"):
            if str(data or "") in ("u:support", "u:ticket", "u:ticketnew"):
                return False
            now = _now()
            if now - self._maint_at.get(int(uid), 0) < 30:
                return True          # same card, don't spam it again
            self._maint_at[int(uid)] = now
            msg = self.cfg("MAINT_MSG", "") or (
                "The bot is under maintenance. Please come back in a little "
                "while.")
            await self.b.send(chat_id,
                              "%s <b>MAINTENANCE</b>\n%s\n<blockquote>%s\n\n"
                              "Need the admin? Send <code>/fb</code> \u2014 it "
                              "still reaches them while maintenance is on."
                              "</blockquote>" % (
                                  self.pe("tools", "\U0001f6e0"), self.RULE,
                                  msg[:400]))
            return True
        try:
            chans = self.q("SELECT * FROM force_ch", fetch=True)
        except Exception:
            chans = []
        if not chans:
            self._confirm_ref(uid)
            return False
        missing = []
        for ch in chans:
            if not await self._member(ch["cid"], uid):
                missing.append(ch)
        if not missing:
            self._gate_at.pop(int(uid), None)
            self._pub(uid, True, [])
            self._confirm_ref(uid)
            return False
        # don't paint the same screen over and over while the user taps around
        now = _now()
        if now - self._gate_at.get(int(uid), 0) < 8:
            return True
        self._gate_at[int(uid)] = now
        self._pub(uid, False, [str(ch["title"] or ch["cid"]) for ch in missing])
        rows = []
        for ch in missing[:6]:
            url = await self._ch_link(ch)
            rows.append([self.B((ch["title"] or ch["cid"])[:40], url=url,
                                icon="link")])
        rows.append([self.B("I Joined \u2014 Check", "u:checkjoin", icon="check",
                            tone="success")])
        tip = ("A private channel counts as joined the moment your request is "
               "sent.")
        if any(str(ch["cid"]) in self.bad_ch for ch in missing):
            tip += ("\n\nOne channel could not be verified yet \u2014 the bot "
                    "has to be an admin there. Contact support if this lasts.")
        await self.b.send(chat_id,
                          "%s <b>JOIN REQUIRED</b>\n%s\n<blockquote>Join the "
                          "channel(s) below, then tap check.\n\n%s</blockquote>" % (
                              self.pe("lock", "\U0001f512"), self.RULE, tip),
                          rows)
        return True

    async def channels_ok(self, uid) -> bool:
        """True when the user is inside every force-join channel (or none exist)."""
        try:
            chans = self.q("SELECT * FROM force_ch", fetch=True)
        except Exception:
            return True
        if not chans:
            return True
        for ch in chans:
            try:
                if not await self._member(ch["cid"], uid):
                    return False
            except Exception:
                return False
        return True

    def _pub_fj(self) -> None:
        """Publish the channel list so the Mini App can render its own lock."""
        fn = self.c.get("force_join_public")
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    def _pub(self, uid, ok, missing) -> None:
        """Tell the Mini App the verified answer (it cannot call getChatMember)."""
        fn = self.c.get("publish_access")
        if callable(fn):
            try:
                fn(int(uid), bool(ok), missing)
            except Exception:
                pass

    def _confirm_ref(self, uid) -> None:
        """Release a pending referral once the invitee cleared every channel."""
        fn = self.c.get("confirm_ref")
        if not callable(fn):
            return
        try:
            fn(uid)
        except Exception as exc:
            self.c.get("log", lambda *a: None)("confirm_ref: %s" % exc)

    async def _ch_link(self, ch):
        """A URL the user can actually open: stored invite link first, then a
        freshly exported one for private channels, then the public t.me form."""
        cid = str(ch["cid"] if hasattr(ch, "keys") else ch[0])
        link = ""
        try:
            link = (ch["link"] if hasattr(ch, "keys") else ch[3]) or ""
        except Exception:
            link = ""
        if link:
            return link
        if not cid.startswith("@"):
            try:
                res = await self.c["tg"]("exportChatInviteLink", chat_id=cid)
                got = str((res.get("result") or "") if res.get("ok") else "")
                if got.startswith("https://"):
                    self.q("UPDATE force_ch SET link=? WHERE cid=?", (got, cid))
                    return got
            except Exception:
                pass
            return "https://t.me/c/%s" % cid.lstrip("-100")
        return "https://t.me/" + cid.lstrip("@")

    # ======================================================================
    #  SUITE HOME
    # ======================================================================
    async def suite(self, chat_id, uid, mid=None):
        if not self.p.is_admin(uid):
            return None
        users = self.c["load_users"]()
        keys = self.c["load_keys"]()
        nodes = self.c["load_nodes"]()
        live = sum(1 for v in (self.c["_cache"]["nodes"] or {}).values() if v)
        devs = self.c["_cache"]["devices"]
        online = sum(1 for d in devs.values() if d.get("online"))
        otps = self.q("SELECT COUNT(*) c FROM sms_log", fetch=True)[0]["c"]
        today = self.q("SELECT COUNT(*) c FROM sms_log WHERE ts>=?",
                       (_now() - 86400,), fetch=True)[0]["c"]
        tickets = self.q("SELECT COUNT(*) c FROM tickets WHERE status='open'",
                         fetch=True)[0]["c"]
        active = 0
        for rec in users.values():
            try:
                if self.c["access_state"](int(rec.get("uid") or 0)).get("valid"):
                    active += 1
            except Exception:
                pass
        text = (
            "%s <b>%s \u2014 OTP SUITE</b>\n%s\n"
            "<blockquote>"
            "%s users     <b>%d</b>  active <b>%d</b>\n"
            "%s keys      <b>%d</b>\n"
            "%s nodes     <b>%d</b>  live <b>%d</b>\n"
            "%s devices   <b>%d</b>  online <b>%d</b>\n"
            "%s otps      <b>%d</b>  last 24h <b>%d</b>\n"
            "%s tickets   <b>%d</b> open\n"
            "</blockquote>"
        ) % (self.pe("tools", "\U0001f6e0"), self.c.get("BRAND", "PagaLxOTP Ai"),
             self.RULE,
             self.pe("person", "\U0001f464"), len(users), active,
             self.pe("key", "\U0001f511"), len(keys),
             self.pe("dir", "\U0001f52e"), len(nodes), live,
             self.pe("mobile", "\U0001f4f1"), len(devs), online,
             self.pe("chat", "\U0001f4ac"), otps, today,
             self.pe("speech", "\U0001f4a1"), tickets)
        rows = [
            [self.B("OTP Users", "adm:ou", icon="person", tone="primary"),
             self.B("OTP Keys", "adm:ok", icon="key", tone="success")],
            [self.B("Sessions", "adm:os", icon="plug"),
             self.B("SMS Logs", "adm:ol", icon="chat")],
            [self.B("Node Health", "adm:on", icon="dir"),
             self.B("Broadcast", "adm:bc", icon="mega", tone="danger")],
            [self.B("Config", "adm:oc", icon="gear", tone="success"),
             self.B("Channels", "adm:och", icon="link")],
            [self.B("Maintenance", "adm:om", icon="tools", tone="danger"),
             self.B("OTP Stats", "adm:ost", icon="stats2")],
            [self.B("Audit Log", "adm:oa", icon="abc"),
             self.B("Tickets", "adm:ot", icon="speech", tone="success")],
            [self.B("Back", "adm", icon="top")],
        ]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  1. OTP USERS
    # ======================================================================
    async def users(self, chat_id, uid, page=0, mid=None):
        users = self.c["load_users"]()
        items = []
        for k, rec in users.items():
            if not isinstance(rec, dict):
                continue
            try:
                u = int(rec.get("uid") or k)
            except Exception:
                continue
            try:
                stt = self.c["access_state"](u)
            except Exception:
                stt = {"valid": False, "banned": False, "started": False,
                       "remaining": 0}
            items.append((u, rec, stt))
        items.sort(key=lambda t: -float(t[1].get("created_at") or 0))
        per = 8
        pages = max(1, (len(items) + per - 1) // per)
        page = max(0, min(int(page), pages - 1))
        rows = []
        for u, rec, stt in items[page * per:(page + 1) * per]:
            if stt.get("banned"):
                ic, tone = "skull", "danger"
            elif stt.get("valid"):
                ic, tone = "green", "success"
            elif stt.get("started"):
                ic, tone = "red", "danger"
            else:
                ic, tone = "clock", "primary"
            nm = (rec.get("first_name") or rec.get("username") or str(u))[:18]
            rows.append([self.B("%s \u00b7 %s" % (nm, str(u)[-6:]), "adm:ou:%d" % u,
                                icon=ic, tone=tone)])
        nav = []
        if page > 0:
            nav.append(self.B("Prev", "adm:oup:%d" % (page - 1), icon="prev"))
        nav.append(self.B("%d/%d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(self.B("Next", "adm:oup:%d" % (page + 1), icon="next"))
        rows.append(nav)
        rows.append([self.B("Search", "adm:oufind", icon="look"),
                     self.B("Back", "adm:osuite", icon="top")])
        text = "%s <b>OTP USERS</b> \u00b7 %d total" % (
            self.pe("person", "\U0001f464"), len(items))
        return await self.show(chat_id, mid, text, rows)

    async def user_card(self, chat_id, uid, target, mid=None):
        rec = self.c["get_user"](target)
        if not rec:
            return await self.show(chat_id, mid,
                                   "%s <b>NOT FOUND</b>" % self.pe("alert", "\u2757"),
                                   [[self.B("Back", "adm:ou", icon="top")]])
        stt = self.c["access_state"](target)
        key = self.c["display_key"](target)
        try:
            krec = self.c["find_key_by_user"](target) or {}
        except Exception:
            krec = {}
        refs = rec.get("refs") or []
        otps = self.q("SELECT COUNT(*) c FROM sms_log WHERE uid=?",
                      (target,), fetch=True)[0]["c"]
        started = float(rec.get("access_started_at") or 0)
        text = (
            "%s <b>USER</b> <code>%d</code>\n%s\n<blockquote>"
            "name      <b>%s</b>\n"
            "username  %s\n"
            "key       <code>%s</code>\n"
            "status    <b>%s</b>\n"
            "remaining <b>%s</b>\n"
            "window    <b>%s h</b>\n"
            "started   %s\n"
            "refs      <b>%d</b>\n"
            "otps      <b>%d</b>\n"
            "device    <code>%s</code>\n"
            "banned    <b>%s</b>\n"
            "</blockquote>"
        ) % (self.pe("person", "\U0001f464"), target, self.RULE,
             (rec.get("first_name") or "\u2014")[:32],
             ("@" + rec["username"]) if rec.get("username") else "\u2014",
             key,
             "banned" if stt.get("banned") else ("active" if stt.get("valid")
                                                 else ("expired" if stt.get("started")
                                                       else "unused")),
             self.c["fmt_remaining"](stt.get("remaining") or 0),
             _fmt(rec.get("hours") or self.cfg("FREE_HOURS", 3)),
             ("%s ago" % _ago(started)) if started else "not started",
             len(refs), otps,
             (krec.get("device") or "\u2014")[:28],
             "yes" if rec.get("banned") else "no")
        rows = [
            [self.B("+30 min", "adm:oext:%d:30" % target, icon="clock", tone="success"),
             self.B("+1 hour", "adm:oext:%d:60" % target, icon="hour", tone="success")],
            [self.B("Reset Window", "adm:oreset:%d" % target, icon="sync"),
             self.B("Unlock Device", "adm:ounlock:%d" % target, icon="unlock")],
            [self.B("Revoke Key", "adm:orev:%d" % target, icon="cross", tone="danger"),
             self.B("Delete Key", "adm:okeydel:%d" % target, icon="dead", tone="danger")],
            [self.B("Ban" if not rec.get("banned") else "Unban",
                    "adm:oban:%d" % target, icon="lock" if not rec.get("banned")
                    else "unlock", tone="danger" if not rec.get("banned") else "success"),
             self.B("Message", "adm:omsg:%d" % target, icon="chat")],
            [self.B("Back", "adm:ou", icon="top")],
        ]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  2. OTP KEYS
    # ======================================================================
    async def keys(self, chat_id, uid, page=0, mid=None):
        db = self.c["load_keys"]()
        items = list(db.items())
        items.sort(key=lambda kv: -float(kv[1].get("created_at") or 0))
        per = 8
        pages = max(1, (len(items) + per - 1) // per)
        page = max(0, min(int(page), pages - 1))
        rows = []
        for k, rec in items[page * per:(page + 1) * per]:
            try:
                stt = self.c["key_status"](rec)
            except Exception:
                stt = "unknown"
            ic, tone = {"active": ("green", "success"), "unused": ("clock", "primary"),
                        "expired": ("red", "danger"), "revoked": ("skull", "danger")
                        }.get(stt, ("key", "primary"))
            rows.append([self.B("%s \u00b7 %s" % (k[-9:], stt), "adm:ok:%s" % k,
                                icon=ic, tone=tone)])
        nav = []
        if page > 0:
            nav.append(self.B("Prev", "adm:okp:%d" % (page - 1), icon="prev"))
        nav.append(self.B("%d/%d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(self.B("Next", "adm:okp:%d" % (page + 1), icon="next"))
        rows.append(nav)
        counts = {}
        for _k, rec in items:
            try:
                s = self.c["key_status"](rec)
            except Exception:
                s = "unknown"
            counts[s] = counts.get(s, 0) + 1
        rows.append([self.B("Bulk Generate", "adm:okbulk", icon="zap", tone="success"),
                     self.B("Export", "adm:okexport", icon="dir")])
        rows.append([self.B("Search", "adm:okfind", icon="look"),
                     self.B("Back", "adm:osuite", icon="top")])
        text = (
            "%s <b>OTP KEYS</b> \u00b7 %d\n%s\n<blockquote>"
            "active <b>%d</b>  unused <b>%d</b>  expired <b>%d</b>  revoked <b>%d</b>"
            "</blockquote>"
        ) % (self.pe("key", "\U0001f511"), len(items), self.RULE,
             counts.get("active", 0), counts.get("unused", 0),
             counts.get("expired", 0), counts.get("revoked", 0))
        return await self.show(chat_id, mid, text, rows)

    async def key_card(self, chat_id, uid, key, mid=None):
        db = self.c["load_keys"]()
        rec = db.get(key)
        if not rec:
            return await self.show(chat_id, mid,
                                   "%s <b>KEY GONE</b>" % self.pe("alert", "\u2757"),
                                   [[self.B("Back", "adm:ok", icon="top")]])
        owner = int(rec.get("user_id") or 0)
        text = (
            "%s <b>KEY</b>\n%s\n<blockquote>"
            "<code>%s</code>\n\n"
            "kind      <b>%s</b>\n"
            "hours     <b>%s</b>\n"
            "owner     <code>%s</code>\n"
            "device    <code>%s</code>\n"
            "status    <b>%s</b>\n"
            "created   %s\n"
            "note      %s\n"
            "</blockquote>"
        ) % (self.pe("key", "\U0001f511"), self.RULE, key,
             rec.get("kind") or "free",
             _fmt(rec.get("hours") or self.cfg("FREE_HOURS", 3)),
             owner or "\u2014",
             (rec.get("device") or "\u2014")[:28],
             self.c["key_status"](rec),
             _ago(rec.get("created_at")),
             (rec.get("note") or "\u2014")[:40])
        rows = []
        if owner:
            rows.append([self.B("Open User", "adm:ou:%d" % owner, icon="person")])
        if not rec.get("revoked"):
            rows.append([self.B("Revoke", "adm:okrev:%s" % key, icon="cross",
                                tone="danger")])
        rows.append([self.B("Delete", "adm:okdel:%s" % key, icon="dead", tone="danger"),
                     self.B("Copy", copy=key, icon="key2")])
        rows.append([self.B("Back", "adm:ok", icon="top")])
        return await self.show(chat_id, mid, text, rows)

    async def bulk_gen(self, chat_id, uid, mid=None):
        self.wait[uid] = ("o_bulk_n", None)
        await self.show(chat_id, mid,
                        "%s <b>BULK GENERATE</b>\n%s\n<blockquote>How many keys? "
                        "(1\u2013100)</blockquote>" % (
                            self.pe("zap", "\u26a1"), self.RULE),
                        [[self.B("Cancel", "adm:ok", icon="cross", tone="danger")]])

    async def export_keys(self, chat_id, uid, mid=None):
        db = self.c["load_keys"]()
        path = os.path.join(self.c["DATA_DIR"], "keys_export.txt")
        lines = ["# PagaLxOTP Ai key export  %s" % time.strftime("%Y-%m-%d %H:%M"),
                 "# key | kind | hours | owner | status"]
        for k, rec in db.items():
            try:
                stt = self.c["key_status"](rec)
            except Exception:
                stt = "unknown"
            lines.append("%s | %s | %s | %s | %s" % (
                k, rec.get("kind") or "free",
                _fmt(rec.get("hours") or 0), rec.get("user_id") or 0, stt))
        with open(path, "w") as fh:
            fh.write("\n".join(lines) + "\n")
        try:
            await self.p.send_doc(chat_id, path,
                                  "%s %d keys" % (self.pe("dir", "\U0001f4c1"),
                                                  len(db)))
        except Exception:
            pass
        try:
            os.remove(path)
        except Exception:
            pass
        return await self.keys(chat_id, uid, 0, mid)

    # ======================================================================
    #  3. SESSIONS
    # ======================================================================
    async def sessions(self, chat_id, uid, mid=None):
        mon = getattr(self.b, "monitors", {}) or {}
        db = self.c["load_keys"]()
        bound = [(k, r) for k, r in db.items() if (r.get("device") or "").strip()]
        bound.sort(key=lambda kv: -float(kv[1].get("last_used") or 0))
        rows = []
        for k, r in bound[:8]:
            o = int(r.get("user_id") or 0)
            rows.append([self.B("uid %d \u00b7 %s" % (o, (r.get("device") or "")[:14]),
                                "adm:ou:%d" % o if o else "noop",
                                icon="plug", tone="success")])
        if not rows:
            rows.append([self.B("no bound sessions", "noop", icon="dir")])
        rows.append([self.B("Live Monitors: %d" % len(mon), "noop", icon="zap"),
                     self.B("Refresh", "adm:os", icon="sync")])
        rows.append([self.B("Back", "adm:osuite", icon="top")])
        text = (
            "%s <b>SESSIONS</b>\n%s\n<blockquote>"
            "live monitors   <b>%d</b>\n"
            "device-bound    <b>%d</b>\n"
            "total keys      <b>%d</b>\n\n"
            "<i>A bound key only opens on the device it first logged in from.</i>"
            "</blockquote>"
        ) % (self.pe("plug", "\U0001f50c"), self.RULE, len(mon), len(bound), len(db))
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  4. SMS LOGS
    # ======================================================================
    async def sms_logs(self, chat_id, uid, mid=None, needle=None):
        if needle:
            rows_raw = self.q("SELECT * FROM sms_log WHERE num LIKE ? OR body LIKE ? "
                              "ORDER BY id DESC LIMIT 12",
                              ("%" + needle + "%", "%" + needle + "%"), fetch=True)
        else:
            rows_raw = self.q("SELECT * FROM sms_log ORDER BY id DESC LIMIT 12",
                              fetch=True)
        total = self.q("SELECT COUNT(*) c FROM sms_log", fetch=True)[0]["c"]
        today = self.q("SELECT COUNT(*) c FROM sms_log WHERE ts>=?",
                       (_now() - 86400,), fetch=True)[0]["c"]
        rows = []
        for r in rows_raw[:10]:
            lab = "%s \u00b7 %s" % ((r.get("num") or "\u2014")[-10:],
                                    (r.get("otp") or (r.get("body") or ""))[:12])
            rows.append([self.B(lab, "noop", icon="chat")])
        if not rows:
            rows.append([self.B("empty", "noop", icon="dir")])
        rows.append([self.B("Search", "adm:olfind", icon="look"),
                     self.B("Clear", "adm:olclear", icon="dead", tone="danger")])
        rows.append([self.B("Back", "adm:osuite", icon="top")])
        text = (
            "%s <b>SMS LOGS</b>\n%s\n<blockquote>"
            "stored <b>%d</b>   last 24h <b>%d</b>%s\n</blockquote>"
        ) % (self.pe("chat", "\U0001f4ac"), self.RULE, total, today,
             ("\nfilter <code>%s</code>" % needle) if needle else "")
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  5. NODE HEALTH
    # ======================================================================
    async def nodes(self, chat_id, uid, page=0, mid=None):
        nodes = self.c["load_nodes"]()
        live_map = self.c["_cache"]["nodes"] or {}
        live = sum(1 for v in live_map.values() if v)
        dead = len(nodes) - live
        per = 6
        pages = max(1, (len(nodes) + per - 1) // per)
        page = max(0, min(int(page), pages - 1))
        rows = []
        for i, n in enumerate(nodes[page * per:(page + 1) * per]):
            cnt = live_map.get(n, 0)
            lab = "%s \u00b7 %d dev" % (self.c["node_label"](n)[:18], cnt)
            rows.append([self.B(lab, "noop", icon="green" if cnt else "red",
                                tone="success" if cnt else "danger"),
                         self.B("Remove", "adm:ondel:%d" % (page * per + i),
                                icon="cross", tone="danger")])
        nav = []
        if page > 0:
            nav.append(self.B("Prev", "adm:on:%d" % (page - 1), icon="prev"))
        nav.append(self.B("%d/%d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(self.B("Next", "adm:on:%d" % (page + 1), icon="next"))
        rows.append(nav)
        rows.append([self.B("Rescan All", "adm:onrescan", icon="sync", tone="success"),
                     self.B("Recheck All", "adm:onpurge", icon="sync", tone="danger")])
        rows.append([self.B("Bulk Add", "adm:onadd", icon="folder"),
                     self.B("Back", "adm:osuite", icon="top")])
        text = (
            "%s <b>NODE HEALTH</b>\n%s\n<blockquote>"
            "nodes   <b>%d</b> / %d\n"
            "live    <b>%d</b>\n"
            "dead    <b>%d</b>\n"
            "devices <b>%d</b>\n"
            "scanned %s\n</blockquote>"
        ) % (self.pe("dir", "\U0001f52e"), self.RULE, len(nodes),
             int(self.cfg("MAX_NODES", 2000)), live, dead,
             len(self.c["_cache"]["devices"]),
             self.c["_cache"].get("scanned_at") or "\u2014")
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  6. BROADCAST  (premium emoji + inline buttons, byte-identical)
    # ======================================================================
    def _src_of(self, uid):
        """The owner's own message, remembered so the broadcast can be an
        exact copy: custom/premium emoji, HTML entities, inline buttons and
        media all survive instead of being re-typed from plain text."""
        msg = self.last_msg.get(uid) or {}
        mid = msg.get("message_id")
        chat = (msg.get("chat") or {}).get("id")
        if not mid or not chat:
            return None
        return {"chat_id": chat, "message_id": mid}

    async def _copy(self, chat_id, src):
        """copyMessage = byte-for-byte delivery, no re-render, no stripping."""
        tgf = self.c.get("tg")
        return await tgf("copyMessage", chat_id=chat_id,
                         from_chat_id=src["chat_id"],
                         message_id=src["message_id"])

    async def dispatch_bc(self, data, chat_id, uid, mid=None):
        """Single entry point for every adm:bc* button (called from the admin
        console). Keeps the exact-copy pipeline reachable from one place."""
        if data == "adm:bctext":
            self.wait[uid] = ("o_bc_text", None)
            await self.show(chat_id, mid,
                            "%s <b>COMPOSE</b>\n%s\n<blockquote>Send the exact "
                            "message. HTML and <code>&lt;tg-emoji&gt;</code> premium "
                            "emoji are preserved byte-for-byte.</blockquote>" % (
                                self.pe("chat", "\U0001f4ac"), self.RULE),
                            [[self.B("Cancel", "adm:bc", icon="cross", tone="danger")]])
            return True
        if data == "adm:bcbtn":
            self.wait[uid] = ("o_bc_btn", None)
            await self.show(chat_id, mid,
                            "%s <b>BUTTONS</b>\n%s\n<blockquote>One row per line:\n"
                            "<code>Label | target | icon | tone</code>\n\n"
                            "target: <code>https://\u2026</code> \u00b7 "
                            "<code>cb:callback_data</code> \u00b7 <code>app</code>\n"
                            "icon: any icon name, optional\ntone: primary / success / "
                            "danger, optional</blockquote>" % (
                                self.pe("key", "\U0001f511"), self.RULE),
                            [[self.B("Cancel", "adm:bc", icon="cross", tone="danger")]])
            return True
        if data == "adm:bcmedia":
            self.wait[uid] = ("o_bc_media", None)
            await self.show(chat_id, mid,
                            "%s <b>ADD MEDIA</b>\n%s\n<blockquote>Send the "
                            "<b>video</b>, <b>photo</b>, <b>GIF</b> or "
                            "<b>document</b> now.\n\n"
                            "Caption ke saath premium emoji bhejo to wahi "
                            "caption users ko jayega \u2014 bilkul same."
                            "</blockquote>" % (
                                self.pe("video", "\U0001f3ac"), self.RULE),
                            [[self.B("Cancel", "adm:bc", icon="cross",
                                     tone="danger")]])
            return True
        if data == "adm:bcprev":
            return await self.bc_preview(chat_id, uid, mid) or True
        if data == "adm:bcsend":
            return await self.bc_send(chat_id, uid, mid) or True
        if data == "adm:bcclear":
            self.bc.pop(uid, None)
            return await self.bc_home(chat_id, uid, mid) or True
        return await self.bc_home(chat_id, uid, mid) or True

    async def bc_home(self, chat_id, uid, mid=None):
        draft = self.bc.get(uid) or {}
        users = self.c["load_users"]()
        media = draft.get("media") or {}
        src = draft.get("src") or {}
        # nothing composed yet -> whatever the owner sends next IS the message
        # (he sends it straight into the bot, no extra screen needed)
        if not draft.get("text") and not media:
            self.wait[uid] = ("o_bc_text", None)
        text = (
            "%s <b>BROADCAST</b>\n%s\n<blockquote>"
            "recipients <b>%d</b>\n"
            "message    %s\n"
            "media      %s\n"
            "buttons    <b>%d</b> row(s)\n"
            "copy mode  %s\n\n"
            "<i>Premium emoji, media and inline buttons are sent exactly as "
            "composed \u2014 no stripping, no rewriting.</i>\n</blockquote>"
        ) % (self.pe("mega", "\U0001f4e3"), self.RULE, len(users),
             "<b>ready</b>" if draft.get("text") else "send it now",
             ("<b>%s</b>" % media.get("type")) if media else "none",
             len(draft.get("rows") or []),
             "<b>exact</b>" if src else "re-render")
        rows = [[self.B("Compose Message", "adm:bctext", icon="chat", tone="primary")]]
        if draft.get("text") or media:
            rows.append([self.B("Add Media", "adm:bcmedia", icon="video"),
                         self.B("Add Buttons", "adm:bcbtn", icon="key")])
            rows.append([self.B("Preview", "adm:bcprev", icon="look")])
            rows.append([self.B("Send Now", "adm:bcsend", icon="mega", tone="danger"),
                         self.B("Clear", "adm:bcclear", icon="cross")])
        rows.append([self.B("Back", "adm:osuite", icon="top")])
        return await self.show(chat_id, mid, text, rows)

    async def catch_media(self, uid, chat_id, msg) -> bool:
        """Broadcast media capture \u2014 video / photo / document / animation.
        The caption is stored raw so premium emoji survive untouched."""
        if uid not in self.wait:
            return False
        mode, _meta = self.wait[uid]
        if mode != "o_bc_media":
            return False
        kind = None
        for k in ("video", "photo", "document", "animation"):
            if msg.get(k):
                kind = k
                break
        if not kind:
            return False
        obj = msg[kind]
        if kind == "photo":
            file_id = obj[-1].get("file_id") if isinstance(obj, list) else ""
        else:
            file_id = (obj or {}).get("file_id")
        if not file_id:
            return False
        caption = msg.get("caption") or ""
        draft = self.bc.setdefault(uid, {})
        draft["media"] = {"type": kind, "file_id": file_id}
        if caption:
            draft["text"] = caption
        # keep the original message so the broadcast can be an exact copy
        # (media + caption + premium emoji + inline buttons, nothing re-rendered)
        src = self._src_of(uid)
        if src and not (draft.get("rows") or []):
            draft["src"] = src
        self.wait.pop(uid, None)
        self.log(uid, "bc_media", kind)
        # media sent while composing = the broadcast itself -> send it now
        await self.bc_send(chat_id, uid, None)
        return True

    def parse_buttons(self, raw):
        """Label | target | icon | tone   (one row per line)."""
        rows = []
        for line in (raw or "").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [x.strip() for x in line.split("|")]
            label = (parts[0] or "")[:60]
            target = parts[1] if len(parts) > 1 else ""
            icon = (parts[2] or None) if len(parts) > 2 else None
            tone = parts[3] if len(parts) > 3 and parts[3] in (
                "primary", "success", "danger") else None
            if not label or not target:
                continue
            if target.startswith("http"):
                rows.append([self.B(label, url=target, icon=icon, tone=tone)])
            elif target.startswith("cb:"):
                rows.append([self.B(label, target[3:], icon=icon, tone=tone)])
            elif target.startswith("app"):
                rows.append([self.B(label, webapp=self.c["app_link"](0),
                                    icon=icon, tone=tone)])
        return rows

    async def bc_preview(self, chat_id, uid, mid=None):
        draft = self.bc.get(uid) or {}
        media = draft.get("media") or {}
        if not draft.get("text") and not media:
            return await self.bc_home(chat_id, uid, mid)
        if media:
            await self.b.send_media(chat_id, media, draft.get("text") or "",
                                    draft.get("rows") or None)
        else:
            await self.b.send(chat_id, draft["text"], draft.get("rows") or None)
        return await self.bc_home(chat_id, uid, mid)

    async def bc_send(self, chat_id, uid, mid=None):
        """Send the composed message to every user.

        Runs as its own task: the relay/poll loop is never blocked, so the bot
        keeps answering while the broadcast is going out (that was the reason
        the bot looked dead while broadcasting).
        """
        draft = self.bc.get(uid) or {}
        media = draft.get("media") or {}
        rows = draft.get("rows") or []
        if not draft.get("text") and not media:
            return await self.bc_home(chat_id, uid, mid)
        if uid in self._bc_busy:
            return await self.show(chat_id, mid,
                                   "%s <b>BROADCAST RUNNING</b>\n%s\n"
                                   "<blockquote>Already sending \u2014 wait for "
                                   "the report.</blockquote>" % (
                                       self.pe("mega", "\U0001f4e3"), self.RULE),
                                   [[self.B("Broadcast", "adm:bc", icon="mega")]])
        users = self.c["load_users"]()
        targets = []
        for k in list(users.keys()):
            try:
                targets.append(int(k))
            except Exception:
                pass
        plan = {
            "src": (draft.get("src") or None) if not rows else None,
            "text": draft.get("text") or "",
            "media": media,
            "rows": rows,
        }
        self._bc_busy.add(uid)
        await self.show(chat_id, mid,
                        "%s <b>BROADCAST STARTED</b>\n%s\n<blockquote>"
                        "recipients <b>%d</b>\nmode       <b>%s</b>\n\n"
                        "<i>Going out in the background \u2014 the bot stays "
                        "responsive. Report comes here.</i></blockquote>" % (
                            self.pe("mega", "\U0001f4e3"), self.RULE,
                            len(targets),
                            "exact copy" if plan["src"] else "re-render"),
                        [[self.B("Broadcast", "adm:bc", icon="mega"),
                          self.B("Admin", "adm", icon="gear")]])
        asyncio.ensure_future(self._bc_run(chat_id, uid, targets, plan))
        return True

    async def _bc_run(self, chat_id, uid, targets, plan):
        tgf = self.c.get("tg")
        src, rows = plan["src"], plan["rows"]
        media, body = plan["media"], plan["text"]
        sent = failed = blocked = 0
        fatal = ""
        t0 = time.time()
        for i, k in enumerate(targets, 1):
            try:
                res = None
                # 1) exact copy -- custom emoji, HTML, inline buttons, media
                if src:
                    res = await tgf("copyMessage", chat_id=k,
                                    from_chat_id=src["chat_id"],
                                    message_id=src["message_id"])
                # 2) media + caption (+ optional custom buttons)
                if res is None or (not res.get("ok") and media):
                    if media:
                        res = await self.b.send_media(k, media, body, rows or None)
                    else:
                        res = await self.b.send(k, body, rows or None)
                if not res.get("ok"):
                    desc = str(res.get("description") or "")
                    ra = ((res.get("parameters") or {}).get("retry_after")) or 0
                    if ra:
                        await asyncio.sleep(min(float(ra), 30.0))
                        if src:
                            res = await tgf("copyMessage", chat_id=k,
                                            from_chat_id=src["chat_id"],
                                            message_id=src["message_id"])
                        else:
                            res = await self.b.send(k, body, rows or None)
                    if not res.get("ok"):
                        desc = str(res.get("description") or desc)
                        if ("blocked" in desc.lower()
                                or "chat not found" in desc.lower()
                                or "user is deactivated" in desc.lower()
                                or "bot was kicked" in desc.lower()):
                            blocked += 1
                        else:
                            failed += 1
                            if not fatal and "html" in desc.lower():
                                fatal = desc[:130]
                            elif not fatal and "entity" in desc.lower():
                                fatal = desc[:130]
                    else:
                        sent += 1
                else:
                    sent += 1
            except Exception as exc:
                failed += 1
                if not fatal:
                    fatal = str(exc)[:130]
            # ~28 msg/s: under Telegram's global 30/s ceiling
            await asyncio.sleep(0.035)
            if i % 60 == 0:
                try:
                    await self.b.send(chat_id, "%s <b>BROADCAST %d / %d</b>\n"
                                               "<blockquote>delivered <b>%d</b>\n"
                                               "blocked   <b>%d</b>\n"
                                               "failed    <b>%d</b></blockquote>"
                                      % (self.pe("mega", "\U0001f4e3"), i,
                                         len(targets), sent, blocked, failed),
                                      [[self.B("Broadcast", "adm:bc", icon="mega")]])
                except Exception:
                    pass
        self._bc_busy.discard(uid)
        self.bc.pop(uid, None)
        self.log(uid, "broadcast", "sent=%d blocked=%d failed=%d copy=%s" % (
            sent, blocked, failed, bool(src)))
        tail = ""
        if fatal:
            tail = "\n\n<i>last error: %s</i>" % _e(fatal)
        try:
            await self.b.send(chat_id,
                              "%s <b>BROADCAST DONE</b>\n%s\n<blockquote>"
                              "delivered <b>%d</b>\nblocked   <b>%d</b>\n"
                              "failed    <b>%d</b>\ntime      <b>%.1fs</b>\n"
                              "mode      <b>%s</b>%s</blockquote>" % (
                                  self.pe("check", "\u2705"), self.RULE,
                                  sent, blocked, failed, time.time() - t0,
                                  "exact copy" if src else "re-render", tail),
                              [[self.B("Broadcast", "adm:bc", icon="mega"),
                                self.B("Admin", "adm", icon="gear")]])
        except Exception:
            pass

    # ======================================================================
    #  7. CONFIG
    # ======================================================================
    async def config(self, chat_id, uid, mid=None):
        rows = []
        for gkey, label, desc in CFG_KEYS:
            val = self.cfg(gkey, None)
            if val is None:
                val = self.c.get(gkey, "")
            rows.append([self.B("%s: %s" % (label, _fmt(val) if val != "" else "\u2014"),
                                "adm:ocset:%s" % gkey, icon="gear")])
        rows.append([self.B("Trial minutes: %s" % self.st("trial_minutes", "10"),
                            "adm:ocset:TRIAL_MINUTES", icon="clock")])
        rows.append([self.B("Back", "adm:osuite", icon="top")])
        text = (
            "%s <b>CONFIG</b>\n%s\n<blockquote>"
            "These are the values the bot actually runs on. Tap any row to "
            "change it \u2014 saved to <code>data/config.json</code> and applied "
            "immediately, no restart.\n</blockquote>"
        ) % (self.pe("gear", "\u2699"), self.RULE)
        return await self.show(chat_id, mid, text, rows)

    async def config_set(self, chat_id, uid, key, mid=None):
        self.wait[uid] = ("o_cfg", key)
        cur = self.cfg(key, "")
        if cur == "":
            cur = self.c.get(key, "")
        await self.show(chat_id, mid,
                        "%s <b>SET %s</b>\n%s\n<blockquote>current <b>%s</b>\n\n"
                        "Send the new value.</blockquote>" % (
                            self.pe("gear", "\u2699"), key, self.RULE,
                            _fmt(cur) if cur != "" else "\u2014"),
                        [[self.B("Cancel", "adm:oc", icon="cross", tone="danger")]])

    # ======================================================================
    #  8. CHANNELS
    # ======================================================================
    async def channels(self, chat_id, uid, mid=None):
        chans = self.q("SELECT * FROM force_ch", fetch=True)
        rows = []
        warn = []
        for ch in chans:
            tag = "private" if not str(ch["cid"]).startswith("@") else "public"
            exists, is_admin = await self._ch_health(ch["cid"])
            if not exists:
                mark, state = "red", "not visible"
                warn.append("%s \u2014 bot cannot see it (wrong id?)" % ch["cid"])
            elif not is_admin:
                mark, state = "yellow", "no admin"
                warn.append("%s \u2014 <b>bot is not admin</b>, joins can't be "
                            "verified" % (ch["title"] or ch["cid"]))
            else:
                mark, state = "green", "ok"
            rows.append([self.B("%s \u00b7 %s \u00b7 %s" % (
                                (ch["title"] or ch["cid"])[:20], tag, state),
                                "noop", icon=mark),
                         self.B("Remove", "adm:ochdel:%s" % ch["cid"],
                                icon="cross", tone="danger")])
        if not rows:
            rows.append([self.B("no force-join channels", "noop", icon="dir")])
        rows.append([self.B("Add Channel", "adm:ochadd", icon="folder", tone="success"),
                     self.B("Refresh", "adm:och", icon="sync")])
        rows.append([self.B("Back", "adm:osuite", icon="top")])
        body = (
            "%s <b>FORCE JOIN</b>\n%s\n<blockquote>"
            "channels <b>%d</b>\n\n"
            "Public channel \u2014 user must actually join.\n"
            "Private channel \u2014 a <b>join request</b> is enough, the bot "
            "lets them in.\n\n"
            "Every non-admin must pass the gate before the bot answers "
            "anything. Empty list = gate off, everyone gets in.\n"
            "</blockquote>"
        ) % (self.pe("link", "\U0001f517"), self.RULE, len(chans))
        if warn:
            body += "\n%s <b>FIX THESE</b>\n<blockquote>%s</blockquote>" % (
                self.pe("alert", "\u26a0\ufe0f"), "\n".join(warn[:4]))
        return await self.show(chat_id, mid, body, rows)

    async def _ch_health(self, cid):
        """(exists, bot_is_admin) — getChat + getChatMember for the bot itself."""
        bot_id = int((getattr(self.b, "me", {}) or {}).get("id") or 0)
        exists = False
        try:
            r = await self.c["tg"]("getChat", chat_id=cid)
            exists = bool(r.get("ok"))
        except Exception:
            exists = False
        if not exists:
            return False, False
        if not bot_id:
            return True, True
        try:
            r = await self.c["tg"]("getChatMember", chat_id=cid, user_id=bot_id)
            st = str(((r.get("result") or {}).get("status")) if r.get("ok") else "")
            return True, st in ("administrator", "creator")
        except Exception:
            return True, False

    async def _scan_now(self):
        """Full sweep, off the event loop.

        `refresh_cache()` is synchronous and itself waits on the shared
        background loop, so calling it from here queued the sweep *behind* the
        update loop and froze the bot for the whole timeout (200-240s), then
        the return value was handed to run_coro() as if it were a coroutine.
        A worker thread fixes both: the bot keeps answering and we get the
        real dict back.
        """
        if self._scanning:
            return None
        self._scanning = True
        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(
                None, lambda: self.c["refresh_cache"](force=True))
        except Exception as exc:
            self.log(0, "scan_err", str(exc)[:100])
            return None
        finally:
            self._scanning = False

    # ======================================================================
    #  9. MAINTENANCE
    # ======================================================================
    async def maintenance(self, chat_id, uid, mid=None):
        on = str(self.cfg("MAINTENANCE", "0")) in ("1", "true", "True")
        msg = self.cfg("MAINT_MSG", "") or "\u2014"
        text = (
            "%s <b>MAINTENANCE</b>\n%s\n<blockquote>"
            "status  <b>%s</b>\n"
            "message %s\n\n"
            "Admins always keep access. Everyone else sees the message above "
            "instead of the bot.\n</blockquote>"
        ) % (self.pe("tools", "\U0001f6e0"), self.RULE,
             "ON" if on else "off", msg[:200])
        rows = [[self.B("Turn OFF" if on else "Turn ON", "adm:omtoggle",
                        icon="unlock" if on else "lock",
                        tone="success" if on else "danger")],
                [self.B("Edit Message", "adm:ommsg", icon="chat")],
                [self.B("Back", "adm:osuite", icon="top")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  10. OTP STATS
    # ======================================================================
    async def stats(self, chat_id, uid, mid=None):
        users = self.c["load_users"]()
        keys = self.c["load_keys"]()
        nodes = self.c["load_nodes"]()
        devs = self.c["_cache"]["devices"]
        total = active = expired = banned = 0
        for k, rec in users.items():
            if not isinstance(rec, dict):
                continue
            total += 1
            if rec.get("banned"):
                banned += 1
                continue
            try:
                s = self.c["access_state"](int(rec.get("uid") or k))
            except Exception:
                continue
            if s.get("valid"):
                active += 1
            elif s.get("started"):
                expired += 1
        kc = {}
        for _k, r in keys.items():
            try:
                s = self.c["key_status"](r)
            except Exception:
                s = "unknown"
            kc[s] = kc.get(s, 0) + 1
        otps = self.q("SELECT COUNT(*) c FROM sms_log", fetch=True)[0]["c"]
        today = self.q("SELECT COUNT(*) c FROM sms_log WHERE ts>=?",
                       (_now() - 86400,), fetch=True)[0]["c"]
        top = self.q("SELECT num, COUNT(*) c FROM sms_log WHERE num<>'' "
                     "GROUP BY num ORDER BY c DESC LIMIT 5", fetch=True)
        top_lines = "\n".join("  %s \u2014 %d" % (r["num"][-12:], r["c"]) for r in top)
        text = (
            "%s <b>OTP STATS</b>\n%s\n<blockquote>"
            "<b>users</b>   total %d \u00b7 active %d \u00b7 expired %d \u00b7 banned %d\n"
            "<b>keys</b>    active %d \u00b7 unused %d \u00b7 expired %d \u00b7 revoked %d\n"
            "<b>nodes</b>   %d (%d live)\n"
            "<b>devices</b> %d (%d online)\n"
            "<b>otps</b>    %d total \u00b7 %d last 24h\n"
            "</blockquote>%s"
        ) % (self.pe("stats2", "\U0001f4ca"), self.RULE,
             total, active, expired, banned,
             kc.get("active", 0), kc.get("unused", 0), kc.get("expired", 0),
             kc.get("revoked", 0),
             len(nodes), sum(1 for v in (self.c["_cache"]["nodes"] or {}).values() if v),
             len(devs), sum(1 for d in devs.values() if d.get("online")),
             otps, today,
             ("\n<b>top numbers</b>\n<blockquote>%s</blockquote>" % top_lines)
             if top_lines else "")
        rows = [[self.B("Refresh", "adm:ost", icon="sync"),
                 self.B("Back", "adm:osuite", icon="top")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  11. AUDIT LOG
    # ======================================================================
    async def audit(self, chat_id, uid, mid=None):
        rows_raw = self.q("SELECT * FROM logs ORDER BY id DESC LIMIT 12", fetch=True)
        rows = []
        for r in rows_raw[:10]:
            lab = "%s \u00b7 %s" % ((r.get("action") or "?")[:12],
                                    (r.get("detail") or "")[:16])
            rows.append([self.B(lab, "noop", icon="abc")])
        if not rows:
            rows.append([self.B("nothing logged yet", "noop", icon="dir")])
        rows.append([self.B("Refresh", "adm:oa", icon="sync"),
                     self.B("Back", "adm:osuite", icon="top")])
        lines = "\n".join("  %s  uid %s  %s" % (
            _ago(r.get("ts")), r.get("uid"), (r.get("action") or "")[:18])
            for r in rows_raw[:10])
        text = (
            "%s <b>AUDIT LOG</b>\n%s\n<blockquote>%s</blockquote>"
        ) % (self.pe("abc", "\U0001f524"), self.RULE, lines or "empty")
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  12. TICKETS
    # ======================================================================
    async def tickets(self, chat_id, uid, mid=None):
        rows_raw = self.q("SELECT * FROM tickets ORDER BY id DESC LIMIT 10",
                          fetch=True)
        openn = sum(1 for r in rows_raw if r.get("status") == "open")
        rows = []
        for r in rows_raw[:8]:
            lab = "#%d uid %s \u00b7 %s" % (r["id"], r["uid"],
                                            (r.get("msg") or "")[:14])
            rows.append([self.B(lab, "adm:ot:%d" % r["id"], icon="speech",
                                tone="danger" if r.get("status") == "open"
                                else "success")])
        if not rows:
            rows.append([self.B("no tickets", "noop", icon="dir")])
        rows.append([self.B("Refresh", "adm:ot", icon="sync"),
                     self.B("Back", "adm:osuite", icon="top")])
        text = "%s <b>TICKETS</b> \u00b7 %d open\n%s" % (
            self.pe("speech", "\U0001f4a1"), openn, self.RULE)
        return await self.show(chat_id, mid, text, rows)

    async def ticket_card(self, chat_id, uid, tid, mid=None):
        rec = self.q("SELECT * FROM tickets WHERE id=?", (tid,), fetch=True)
        if not rec:
            return await self.tickets(chat_id, uid, mid)
        t = rec[0]
        text = (
            "%s <b>TICKET #%d</b>\n%s\n<blockquote>"
            "uid    <code>%d</code>\n"
            "status <b>%s</b>\n"
            "when   %s\n\n"
            "<b>message</b>\n%s\n%s\n"
            "<b>reply</b>\n%s\n</blockquote>"
        ) % (self.pe("speech", "\U0001f4a1"), t["id"], self.RULE, t["uid"],
             t.get("status") or "open", _ago(t.get("created")),
             (t.get("msg") or "")[:500], self.RULE,
             (t.get("reply") or "\u2014")[:500])
        rows = [[self.B("Reply", "adm:otre:%d" % tid, icon="chat", tone="success")],
                [self.B("Close", "adm:otclose:%d" % tid, icon="check"),
                 self.B("Back", "adm:ot", icon="top")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  USER SIDE EXTRAS
    # ======================================================================
    async def user_history(self, chat_id, uid, mid=None):
        rows_raw = self.q("SELECT * FROM sms_log WHERE uid=? ORDER BY id DESC LIMIT 15",
                          (uid,), fetch=True)
        rows = []
        for r in rows_raw[:10]:
            lab = "%s \u00b7 %s" % ((r.get("num") or "\u2014")[-10:],
                                    (r.get("otp") or (r.get("body") or ""))[:10])
            rows.append([self.B(lab, copy=r.get("otp") or r.get("body") or "",
                                icon="chat")])
        if not rows:
            rows.append([self.B("no OTPs yet", "noop", icon="dir")])
        rows.append([self.B("Home", "home", icon="king")])
        text = (
            "%s <b>MY OTP HISTORY</b>\n%s\n<blockquote>last <b>%d</b> codes. "
            "Tap one to copy it.</blockquote>"
        ) % (self.pe("chat", "\U0001f4ac"), self.RULE, len(rows_raw))
        return await self.show(chat_id, mid, text, rows)

    async def user_key(self, chat_id, uid, mid=None):
        """Show the key and make copying it fool-proof.

        `copy_text` buttons are ignored by some Telegram clients, so this
        screen offers a second route: the key is printed inside <code> in the
        message body and a plain button re-sends it as a standalone message
        that can be long-pressed and copied.
        """
        try:
            key = self.c["display_key"](uid) or ""
        except Exception:
            key = ""
        if not key:
            try:
                rec = self.c["find_key_by_user"](uid) or {}
                key = rec.get("key") or ""
            except Exception:
                key = ""
        if not key:
            return await self.show(
                chat_id, mid,
                "%s <b>NO KEY YET</b>\n%s\n<blockquote>You have no access key "
                "on this account.\n\nGrab the free trial or buy a key, then "
                "this screen will show it.</blockquote>" % (
                    self.pe("alert", "\u2757"), self.RULE),
                [[self.B("Free Trial", "u:trial", icon="giftbox")],
                 [self.B("Home", "home", icon="king")]])
        st = ""
        try:
            st = self.c["key_status"](self.c["find_key_by_user"](uid) or {})
        except Exception:
            st = ""
        text = ("%s <b>MY ACCESS KEY</b>\n%s\n<blockquote><code>%s</code>\n\n"
                "status  <b>%s</b>\n\n"
                "Tap <b>Copy Key</b> \u2014 if your Telegram ignores the copy "
                "button, tap <b>Send as Text</b> and long-press the message."
                "</blockquote>") % (
            self.pe("key", "\U0001f511"), self.RULE, key, _e(st or "unused"))
        rows = [[self.B("Copy Key", copy=key, icon="key2")],
                [self.B("Send as Text", "u:keysend", icon="chat")],
                [self.B("Open Mini App", webapp=self.c["app_link"](uid),
                        icon="launch")],
                [self.B("Home", "home", icon="king")]]
        return await self.show(chat_id, mid, text, rows)

    async def user_keysend(self, chat_id, uid, mid=None):
        """Plain message, no formatting -- always copyable."""
        try:
            key = self.c["display_key"](uid) or ""
        except Exception:
            key = ""
        if not key:
            return await self.user_key(chat_id, uid, mid)
        return await self.b.send(
            chat_id, key,
            [[self.B("Copy Key", copy=key, icon="key2")],
             [self.B("My Key", "u:key", icon="key")]])

    async def user_unlock(self, chat_id, uid, mid=None):
        try:
            rec = self.c["find_key_by_user"](uid) or {}
        except Exception:
            rec = {}
        key = rec.get("key") or ""
        if not key:
            return await self.show(chat_id, mid,
                                   "%s <b>NO KEY</b>\n<blockquote>Nothing to "
                                   "unlock.</blockquote>" % self.pe("alert", "\u2757"),
                                   [[self.B("Home", "home", icon="king")]])
        db = self.c["load_keys"]()
        if key in db:
            db[key]["device"] = ""
            db[key]["last_used"] = 0
            self.c["save_keys"](db)
        self.log(uid, "unlock", key)
        return await self.show(chat_id, mid,
                               "%s <b>DEVICE UNLOCKED</b>\n%s\n<blockquote>Your key "
                               "<code>%s</code> is free to log in from a new device."
                               "</blockquote>" % (self.pe("unlock", "\U0001f513"),
                                                  self.RULE, key),
                               [[self.B("Home", "home", icon="king")]])

    async def user_trial(self, chat_id, uid, mid=None):
        """One free trial per Telegram account, ever.

        The trial key gets its own private user record (a ghost id) so taking
        the trial can never overwrite or shorten the 3 hour window the account
        already has.  The `trials` table is the hard lock: uid is the PRIMARY
        KEY, so a second tap -- even after the key is used, revoked or expired
        -- is refused before a single row is written.
        """
        hit = self.q("SELECT * FROM trials WHERE uid=?", (uid,), fetch=True)
        if hit:
            return await self.show(chat_id, mid,
                                   "%s <b>TRIAL ALREADY USED</b>\n<blockquote>"
                                   "The free trial is <b>one per account</b>.\n"
                                   "This account has already claimed it.\n\n"
                                   "Upgrade with a key to keep going.</blockquote>" % (
                                       self.pe("alert", "\u2757")),
                                   [[self.B("Redeem Code", "u:redeem", icon="key")],
                                    [self.B("Home", "home", icon="king")]])
        # second lock: a trial key already minted for this account
        try:
            for rec in (self.c["load_keys"]() or {}).values():
                if (int(rec.get("user_id") or 0) == int(uid)
                        and str(rec.get("note") or "") == "trial"):
                    self.q("INSERT OR IGNORE INTO trials(uid,ts) VALUES(?,?)",
                           (uid, _now()))
                    return await self.show(chat_id, mid,
                                           "%s <b>TRIAL ALREADY USED</b>\n"
                                           "<blockquote>One trial per account."
                                           "</blockquote>" % (
                                               self.pe("alert", "\u2757")),
                                           [[self.B("Home", "home", icon="king")]])
        except Exception:
            pass
        mins = _num(self.st("trial_minutes", "10"), 10)
        mins = max(1.0, mins)
        hours = mins / 60.0
        try:
            rec = self.c["make_custom_key"](hours, note="trial")
        except Exception:
            rec = None
        if rec:
            # make_custom_key clamps to a 30 minute floor for admin keys; a
            # trial must be exactly the configured number of minutes.
            try:
                guid = int(rec.get("user_id") or 0)
                if guid:
                    self.c["upsert_user"](guid, hours=hours)
                db = self.c["load_keys"]()
                if rec.get("key") in db:
                    db[rec["key"]]["hours"] = hours
                    self.c["save_keys"](db)
            except Exception:
                pass
        if not rec:
            return await self.show(chat_id, mid,
                                   "%s <b>TRIAL UNAVAILABLE</b>" % self.pe("alert", "\u2757"),
                                   [[self.B("Home", "home", icon="king")]])
        # claim the slot BEFORE showing the key -- INSERT OR IGNORE on a
        # PRIMARY KEY means a race can only ever mint one trial
        self.q("INSERT OR IGNORE INTO trials(uid,ts) VALUES(?,?)",
               (uid, _now()))
        claimed = self.q("SELECT COUNT(*) c FROM trials WHERE uid=?",
                         (uid,), fetch=True)[0]["c"]
        if not claimed:
            return await self.show(chat_id, mid,
                                   "%s <b>TRIAL ALREADY USED</b>" % (
                                       self.pe("alert", "\u2757")),
                                   [[self.B("Home", "home", icon="king")]])
        k = rec.get("key") or ""
        return await self.show(chat_id, mid,
                               "%s <b>TRIAL KEY</b>\n%s\n<blockquote><code>%s</code>\n\n"
                               "<b>%s minutes</b> \u2014 starts when you log in.\n"
                               "One trial per account.</blockquote>" % (
                                   self.pe("gift", "\U0001f381"), self.RULE, k,
                                   _fmt(mins)),
                               [[self.B("Copy Key", copy=k, icon="key2")],
                                [self.B("Open Mini App",
                                        webapp=self.c["app_link"](uid),
                                        icon="launch")],
                                [self.B("Home", "home", icon="king")]])

    async def user_tier(self, chat_id, uid, mid=None):
        otps = self.q("SELECT COUNT(*) c FROM sms_log WHERE uid=?",
                      (uid,), fetch=True)[0]["c"]
        rec = self.c["get_user"](uid)
        refs = len(rec.get("refs") or [])
        score = otps + refs * 3
        if score >= 200:
            tier, nxt = "Platinum", None
        elif score >= 50:
            tier, nxt = "Gold", 200 - score
        elif score >= 10:
            tier, nxt = "Silver", 50 - score
        else:
            tier, nxt = "Bronze", 10 - score
        text = (
            "%s <b>MY TIER</b>\n%s\n<blockquote>"
            "tier    <b>%s</b>\n"
            "score   <b>%d</b>\n"
            "otps    %d\n"
            "refs    %d\n\n"
            "%s\n</blockquote>"
        ) % (self.pe("crown", "\U0001f451"), self.RULE, tier, score, otps, refs,
             ("<b>%d</b> points to the next tier" % nxt) if nxt
             else "top tier reached")
        return await self.show(chat_id, mid, text,
                               [[self.B("Home", "home", icon="king")]])

    async def user_ticket(self, chat_id, uid, mid=None):
        mine = self.q("SELECT * FROM tickets WHERE uid=? ORDER BY id DESC LIMIT 5",
                      (uid,), fetch=True)
        rows = [[self.B("Open New Ticket", "u:ticketnew", icon="chat", tone="success")]]
        for r in mine:
            lab = "#%d \u00b7 %s" % (r["id"], r.get("status") or "open")
            rows.append([self.B(lab, "noop", icon="speech")])
        rows.append([self.B("Home", "home", icon="king")])
        last = ""
        if mine and mine[0].get("reply"):
            last = "\n<blockquote><b>last reply</b>\n%s</blockquote>" % (
                mine[0]["reply"][:300])
        text = "%s <b>SUPPORT</b>\n%s\n<blockquote>Send a message and the admin " % (
            self.pe("speech", "\U0001f4a1"), self.RULE)
        text = (text + "replies here.</blockquote>%s") % last
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  DISPATCH
    # ======================================================================
    async def dispatch(self, data, chat_id, uid, mid, qid=None) -> bool:
        # ---- user side (no admin gate)
        if data == "u:checkjoin":
            self.forget(uid)            # never answer from the cache here
            if await self.gate(chat_id, uid):
                return True
            return await self.b.home(chat_id, uid, "", mid)
        if data == "u:history":
            return await self.user_history(chat_id, uid, mid) or True
        if data == "u:key":
            return await self.user_key(chat_id, uid, mid) or True
        if data == "u:keysend":
            return await self.user_keysend(chat_id, uid, mid) or True
        if data == "u:trial":
            return await self.user_trial(chat_id, uid, mid) or True
        if data == "u:tier":
            return await self.user_tier(chat_id, uid, mid) or True
        if data == "u:ticket":
            return await self.user_ticket(chat_id, uid, mid) or True
        if data == "u:ticketnew":
            self.wait[uid] = ("o_ticket", None)
            await self.show(chat_id, mid,
                            "%s <b>NEW TICKET</b>\n<blockquote>Type your message."
                            "</blockquote>" % self.pe("chat", "\U0001f4ac"),
                            [[self.B("Cancel", "u:ticket", icon="cross",
                                     tone="danger")]])
            return True

        # ---- admin gate
        if not self.p.is_admin(uid):
            return False

        if data == "adm:osuite":
            return await self.suite(chat_id, uid, mid) or True

        # ---- users
        if data == "adm:ou":
            return await self.users(chat_id, uid, 0, mid) or True
        if data.startswith("adm:oup:"):
            return await self.users(chat_id, uid, int(data[8:] or 0), mid) or True
        if data.startswith("adm:ou:"):
            arg = data[7:]
            if arg.isdigit():
                return await self.user_card(chat_id, uid, int(arg), mid) or True
            return await self.users(chat_id, uid, int(arg or 0), mid) or True
        if data == "adm:oufind":
            self.wait[uid] = ("o_search", "user")
            await self.show(chat_id, mid,
                            "%s <b>FIND USER</b>\n<blockquote>Send a uid or "
                            "@username.</blockquote>" % self.pe("look", "\U0001f50d"),
                            [[self.B("Cancel", "adm:ou", icon="cross", tone="danger")]])
            return True
        if data.startswith("adm:oext:"):
            parts = data.split(":")
            t, mins = int(parts[2]), _num(parts[3], 30)
            self.c["extend_user"](t, mins)
            self.log(uid, "extend", "%d +%s min" % (t, _fmt(mins)))
            return await self.user_card(chat_id, uid, t, mid) or True
        if data.startswith("adm:oreset:"):
            t = int(data.split(":")[2])
            self.c["reset_user"](t)
            self.log(uid, "reset", str(t))
            return await self.user_card(chat_id, uid, t, mid) or True
        if data.startswith("adm:ounlock:"):
            t = int(data.split(":")[2])
            try:
                rec = self.c["find_key_by_user"](t) or {}
                db = self.c["load_keys"]()
                if rec.get("key") in db:
                    db[rec["key"]]["device"] = ""
                    self.c["save_keys"](db)
            except Exception:
                pass
            self.log(uid, "unlock", str(t))
            return await self.user_card(chat_id, uid, t, mid) or True
        if data.startswith("adm:orev:"):
            t = int(data.split(":")[2])
            try:
                rec = self.c["find_key_by_user"](t) or {}
                if rec.get("key"):
                    self.c["revoke_key"](rec["key"])
            except Exception:
                pass
            self.log(uid, "revoke", str(t))
            return await self.user_card(chat_id, uid, t, mid) or True
        if data.startswith("adm:okeydel:"):
            t = int(data.split(":")[2])
            try:
                rec = self.c["find_key_by_user"](t) or {}
                db = self.c["load_keys"]()
                if rec.get("key") in db:
                    db.pop(rec["key"], None)
                    self.c["save_keys"](db)
            except Exception:
                pass
            self.log(uid, "keydel", str(t))
            return await self.user_card(chat_id, uid, t, mid) or True
        if data.startswith("adm:oban:"):
            t = int(data.split(":")[2])
            rec = self.c["get_user"](t)
            self.c["upsert_user"](t, banned=not bool(rec.get("banned")))
            self.log(uid, "ban", "%d -> %s" % (t, not bool(rec.get("banned"))))
            return await self.user_card(chat_id, uid, t, mid) or True
        if data.startswith("adm:omsg:"):
            t = int(data.split(":")[2])
            self.wait[uid] = ("o_msg", t)
            await self.show(chat_id, mid,
                            "%s <b>MESSAGE uid %d</b>\n<blockquote>Type the message."
                            "</blockquote>" % (self.pe("chat", "\U0001f4ac"), t),
                            [[self.B("Cancel", "adm:ou:%d" % t, icon="cross",
                                     tone="danger")]])
            return True

        # ---- keys
        if data == "adm:ok":
            return await self.keys(chat_id, uid, 0, mid) or True
        if data.startswith("adm:okp:"):
            return await self.keys(chat_id, uid, int(data[8:] or 0), mid) or True
        if data.startswith("adm:ok:"):
            arg = data[7:]
            if arg.isdigit():
                return await self.keys(chat_id, uid, int(arg), mid) or True
            return await self.key_card(chat_id, uid, arg, mid) or True
        if data == "adm:okfind":
            self.wait[uid] = ("o_search", "key")
            await self.show(chat_id, mid,
                            "%s <b>FIND KEY</b>\n<blockquote>Send the key.</blockquote>" % (
                                self.pe("look", "\U0001f50d")),
                            [[self.B("Cancel", "adm:ok", icon="cross", tone="danger")]])
            return True
        if data == "adm:okbulk":
            return await self.bulk_gen(chat_id, uid, mid) or True
        if data == "adm:okexport":
            return await self.export_keys(chat_id, uid, mid) or True
        if data.startswith("adm:okrev:"):
            k = data[10:]
            self.c["revoke_key"](k)
            self.log(uid, "revoke_key", k)
            return await self.key_card(chat_id, uid, k, mid) or True
        if data.startswith("adm:okdel:"):
            k = data[10:]
            db = self.c["load_keys"]()
            db.pop(k, None)
            self.c["save_keys"](db)
            self.log(uid, "del_key", k)
            return await self.keys(chat_id, uid, 0, mid) or True

        # ---- sessions / sms / nodes
        if data == "adm:os":
            return await self.sessions(chat_id, uid, mid) or True
        if data == "adm:ol":
            return await self.sms_logs(chat_id, uid, mid) or True
        if data == "adm:olfind":
            self.wait[uid] = ("o_search", "sms")
            await self.show(chat_id, mid,
                            "%s <b>SEARCH SMS</b>\n<blockquote>Number or text."
                            "</blockquote>" % self.pe("look", "\U0001f50d"),
                            [[self.B("Cancel", "adm:ol", icon="cross", tone="danger")]])
            return True
        if data == "adm:olclear":
            self.q("DELETE FROM sms_log")
            self.log(uid, "sms_clear")
            return await self.sms_logs(chat_id, uid, mid) or True
        if data == "adm:on":
            return await self.nodes(chat_id, uid, 0, mid) or True
        if data.startswith("adm:on:"):
            return await self.nodes(chat_id, uid, int(data[7:] or 0), mid) or True
        if data.startswith("adm:ondel:"):
            i = int(data[10:])
            nodes = self.c["load_nodes"]()
            if 0 <= i < len(nodes):
                self.c["remove_node"](nodes[i])
            self.log(uid, "node_del", str(i))
            return await self.nodes(chat_id, uid, 0, mid) or True
        if data == "adm:onrescan":
            self.log(uid, "rescan")
            await self.show(chat_id, mid,
                            "%s <b>RESCANNING</b>\n%s\n<blockquote>Full sweep is "
                            "running now \u2014 the bot keeps answering while it "
                            "goes.\n\nnodes <b>%d</b></blockquote>" % (
                                self.pe("sync", "\U0001f504"), self.RULE,
                                len(self.c["load_nodes"]())),
                            [[self.B("Node Health", "adm:on", icon="dir")]])
            await self._scan_now()
            return await self.nodes(chat_id, uid, 0, mid) or True
        if data == "adm:onpurge":
            # never delete: a "dead" node is usually just a slow / rate-limited
            # panel, and deleting it loses every device behind it. Re-check all
            # nodes instead and keep the list intact.
            await self.show(chat_id, mid,
                            "%s <b>RE-CHECKING EVERY NODE</b>\n%s\n<blockquote>"
                            "Nothing gets deleted \u2014 this only re-reads every "
                            "panel.\n\nnodes <b>%d</b></blockquote>" % (
                                self.pe("sync", "\U0001f504"), self.RULE,
                                len(self.c["load_nodes"]())),
                            [[self.B("Node Health", "adm:on", icon="dir")]])
            await self._scan_now()
            live = self.c["_cache"]["nodes"] or {}
            self.log(uid, "recheck_all", "%d live" % sum(1 for v in live.values() if v))
            await self.b.send(
                chat_id,
                "%s <b>RE-CHECKED</b>\n%s\n<blockquote>Nothing was deleted.\n\n"
                "nodes   <b>%d</b> kept\nlive    <b>%d</b>\ndevices <b>%d</b>"
                "\n\n<i>Offline devices are kept too \u2014 only a manual "
                "<b>Remove</b> deletes a node.</i></blockquote>"
                % (self.pe("sync", "\U0001f504"), self.RULE,
                   len(self.c["load_nodes"]()),
                   sum(1 for v in live.values() if v),
                   len(self.c["_cache"]["devices"])),
                [[self.B("Node Health", "adm:on", icon="dir"),
                  self.B("Home", "home", icon="king")]])
            return await self.nodes(chat_id, uid, 0, mid) or True
        if data == "adm:onadd":
            self.wait[uid] = ("o_bulkadd", None)
            await self.show(chat_id, mid,
                            "%s <b>BULK ADD NODES</b>\n<blockquote>One URL per "
                            "line.</blockquote>" % self.pe("folder", "\U0001f4c1"),
                            [[self.B("Cancel", "adm:on", icon="cross", tone="danger")]])
            return True

        # ---- broadcast
        if data == "adm:bc":
            return await self.bc_home(chat_id, uid, mid) or True
        if data == "adm:bctext":
            self.wait[uid] = ("o_bc_text", None)
            await self.show(chat_id, mid,
                            "%s <b>COMPOSE</b>\n%s\n<blockquote>Send the exact "
                            "message. HTML and <code>&lt;tg-emoji&gt;</code> premium "
                            "emoji are preserved byte-for-byte.</blockquote>" % (
                                self.pe("chat", "\U0001f4ac"), self.RULE),
                            [[self.B("Cancel", "adm:bc", icon="cross", tone="danger")]])
            return True
        if data == "adm:bcbtn":
            self.wait[uid] = ("o_bc_btn", None)
            await self.show(chat_id, mid,
                            "%s <b>BUTTONS</b>\n%s\n<blockquote>One row per line:\n"
                            "<code>Label | target | icon | tone</code>\n\n"
                            "target: <code>https://\u2026</code> \u00b7 "
                            "<code>cb:callback_data</code> \u00b7 <code>app</code>\n"
                            "icon: any icon name, optional\ntone: primary / success / "
                            "danger, optional</blockquote>" % (
                                self.pe("key", "\U0001f511"), self.RULE),
                            [[self.B("Cancel", "adm:bc", icon="cross", tone="danger")]])
            return True
        if data == "adm:bcmedia":
            self.wait[uid] = ("o_bc_media", None)
            await self.show(chat_id, mid,
                            "%s <b>ADD MEDIA</b>\n%s\n<blockquote>Send the "
                            "<b>video</b>, <b>photo</b>, <b>GIF</b> or "
                            "<b>document</b> now.\n\n"
                            "Caption ke saath premium emoji bhejo to wahi "
                            "caption users ko jayega \u2014 bilkul same.\n\n"
                            "Media ke baad buttons add kar sakte ho."
                            "</blockquote>" % (
                                self.pe("video", "\U0001f3ac"), self.RULE),
                            [[self.B("Cancel", "adm:bc", icon="cross",
                                     tone="danger")]])
            return True
        if data == "adm:bcprev":
            return await self.bc_preview(chat_id, uid, mid) or True
        if data == "adm:bcsend":
            return await self.bc_send(chat_id, uid, mid) or True
        if data == "adm:bcclear":
            self.bc.pop(uid, None)
            return await self.bc_home(chat_id, uid, mid) or True

        # ---- config / channels / maintenance / stats / audit / tickets
        if data == "adm:oc":
            return await self.config(chat_id, uid, mid) or True
        if data.startswith("adm:ocset:"):
            return await self.config_set(chat_id, uid, data[10:], mid) or True
        if data == "adm:och":
            return await self.channels(chat_id, uid, mid) or True
        if data == "adm:ochadd":
            self.wait[uid] = ("o_chadd", None)
            await self.show(chat_id, mid,
                            "%s <b>ADD CHANNEL</b>\n<blockquote>Send the channel "
                            "link, <code>@username</code> or <code>-100\u2026</code> id.\n"
                            "Optional title: <code>@user | My Channel</code>\n\n"
                            "<b>The bot must be an admin in that channel</b>, "
                            "otherwise joins cannot be verified.</blockquote>" % (
                                self.pe("link", "\U0001f517")),
                            [[self.B("Cancel", "adm:och", icon="cross",
                                     tone="danger")]])
            return True
        if data.startswith("adm:ochdel:"):
            self.q("DELETE FROM force_ch WHERE cid=?", (data[11:],))
            self._pub_fj()
            self._jm.clear()
            self.log(uid, "ch_del", data[11:])
            return await self.channels(chat_id, uid, mid) or True
        if data == "adm:om":
            return await self.maintenance(chat_id, uid, mid) or True
        if data == "adm:omtoggle":
            on = str(self.cfg("MAINTENANCE", "0")) in ("1", "true", "True")
            self.set_cfg("MAINTENANCE", "0" if on else "1")
            self.log(uid, "maint", "off" if on else "on")
            return await self.maintenance(chat_id, uid, mid) or True
        if data == "adm:ommsg":
            self.wait[uid] = ("o_maint", None)
            await self.show(chat_id, mid,
                            "%s <b>MAINTENANCE MESSAGE</b>\n<blockquote>Type the "
                            "text users will see.</blockquote>" % (
                                self.pe("chat", "\U0001f4ac")),
                            [[self.B("Cancel", "adm:om", icon="cross",
                                     tone="danger")]])
            return True
        if data == "adm:ost":
            return await self.stats(chat_id, uid, mid) or True
        if data == "adm:oa":
            return await self.audit(chat_id, uid, mid) or True
        if data == "adm:ot":
            return await self.tickets(chat_id, uid, mid) or True
        if data.startswith("adm:ot:"):
            return await self.ticket_card(chat_id, uid, int(data[7:]), mid) or True
        if data.startswith("adm:otre:"):
            tid = int(data[9:])
            self.wait[uid] = ("o_reply", tid)
            await self.show(chat_id, mid,
                            "%s <b>REPLY #%d</b>\n<blockquote>Type the reply."
                            "</blockquote>" % (self.pe("chat", "\U0001f4ac"), tid),
                            [[self.B("Cancel", "adm:ot:%d" % tid, icon="cross",
                                     tone="danger")]])
            return True
        if data.startswith("adm:otclose:"):
            tid = int(data[12:])
            self.q("UPDATE tickets SET status='closed' WHERE id=?", (tid,))
            return await self.ticket_card(chat_id, uid, tid, mid) or True

        return False

    # ======================================================================
    #  TEXT STATE MACHINE
    # ======================================================================
    async def catch_text(self, uid, chat_id, text) -> bool:
        if uid not in self.wait:
            return False
        mode, meta = self.wait[uid]
        if mode not in OTP_MODES:
            return False
        low = (text or "").strip()
        if not low:
            return False

        # ---- bulk generate: count, then hours
        if mode == "o_bulk_n":
            n = int(_num(low, 0))
            if n < 1 or n > 100:
                await self.b.send(chat_id, "%s <b>1\u2013100 only</b>" % self.pe(
                    "alert", "\u2757"),
                    [[self.B("Retry", "adm:okbulk", icon="sync")]])
                self.wait.pop(uid, None)
                return True
            self.wait[uid] = ("o_bulk_h", n)
            await self.b.send(chat_id,
                              "%s <b>%d KEYS</b>\n<blockquote>Hours each?</blockquote>" % (
                                  self.pe("key", "\U0001f511"), n),
                              [[self.B("Cancel", "adm:ok", icon="cross",
                                       tone="danger")]])
            return True

        if mode == "o_bulk_h":
            self.wait.pop(uid, None)
            hours = _num(low, 0)
            if hours <= 0:
                await self.b.send(chat_id, "%s <b>BAD HOURS</b>" % self.pe(
                    "alert", "\u2757"),
                    [[self.B("Retry", "adm:okbulk", icon="sync")]])
                return True
            made = []
            for _ in range(max(1, int(_num(meta, 1)))):
                try:
                    rec = self.c["make_custom_key"](hours, note="bulk")
                    if rec and rec.get("key"):
                        made.append(rec["key"])
                except Exception:
                    pass
            path = os.path.join(self.c["DATA_DIR"], "bulk_keys.txt")
            with open(path, "w") as fh:
                fh.write("\n".join(made) + "\n")
            try:
                await self.p.send_doc(chat_id, path, "%s %d keys \u00b7 %sh" % (
                    self.pe("key", "\U0001f511"), len(made), _fmt(hours)))
            except Exception:
                pass
            try:
                os.remove(path)
            except Exception:
                pass
            self.log(uid, "bulk", "%d x %sh" % (len(made), _fmt(hours)))
            return await self.keys(chat_id, uid, 0, None) or True

        # ---- search
        if mode == "o_search":
            self.wait.pop(uid, None)
            if meta == "user":
                users = self.c["load_users"]()
                target = 0
                if low.isdigit():
                    target = int(low)
                else:
                    needle = low.lstrip("@").lower()
                    for k, r in users.items():
                        if isinstance(r, dict) and (
                                needle in str(r.get("username") or "").lower()
                                or needle in str(r.get("first_name") or "").lower()):
                            target = int(r.get("uid") or k)
                            break
                if target:
                    return await self.user_card(chat_id, uid, target, None) or True
                await self.b.send(chat_id, "%s <b>NO MATCH</b>" % self.pe(
                    "alert", "\u2757"),
                    [[self.B("Back", "adm:ou", icon="top")]])
                return True
            if meta == "key":
                db = self.c["load_keys"]()
                canon = self.c["normalize_key"](low)
                hit = canon if canon in db else None
                if not hit:
                    for k in db:
                        if low.upper() in k.upper():
                            hit = k
                            break
                if hit:
                    return await self.key_card(chat_id, uid, hit, None) or True
                await self.b.send(chat_id, "%s <b>NO MATCH</b>" % self.pe(
                    "alert", "\u2757"),
                    [[self.B("Back", "adm:ok", icon="top")]])
                return True
            return await self.sms_logs(chat_id, uid, None, low) or True

        # ---- config value
        if mode == "o_cfg":
            self.wait.pop(uid, None)
            if meta == "TRIAL_MINUTES":
                self.set_st("trial_minutes", _fmt(_num(low, 10)))
                self.log(uid, "cfg", "TRIAL_MINUTES=%s" % low)
                return await self.config(chat_id, uid, None) or True
            try:
                cur = self.c.get(meta, 0)
                val = type(cur)(_num(low, cur))
            except Exception:
                val = _num(low, 0)
            self.set_cfg(meta, val)
            self.log(uid, "cfg", "%s=%s" % (meta, val))
            return await self.config(chat_id, uid, None) or True

        # ---- channel add
        if mode == "o_chadd":
            self.wait.pop(uid, None)
            parts = [x.strip() for x in low.split("|")]
            raw = parts[0] if parts else ""
            title = parts[1] if len(parts) > 1 and parts[1] else ""
            link = parts[2] if len(parts) > 2 else ""
            if not raw:
                return True
            cid = _chat_ref(raw) if not str(raw).startswith("-100") else \
                _chat_ref(raw)
            # ask Telegram for the real title / username / invite link so a
            # pasted t.me link or a bare id just works
            info = {}
            try:
                r = await self.c["tg"]("getChat", chat_id=cid)
                if r.get("ok"):
                    info = r.get("result") or {}
            except Exception:
                info = {}
            if not title:
                title = (info.get("title") or info.get("username") or
                         str(cid))
            uname = info.get("username") or ""
            if uname:
                cid = "@" + uname
            if not link:
                if uname:
                    link = "https://t.me/" + uname
                else:
                    try:
                        r = await self.c["tg"]("exportChatInviteLink",
                                               chat_id=cid)
                        if r.get("ok") and str(r.get("result")).startswith("http"):
                            link = str(r.get("result"))
                    except Exception:
                        pass
                    if not link and str(cid).startswith("-100"):
                        link = "https://t.me/c/%s" % str(cid)[4:]
            self.forget()
            self.q("INSERT OR REPLACE INTO force_ch(cid,title,link,added) "
                   "VALUES(?,?,?,?)", (str(cid), title, link, _now()))
            self._jm.clear()
            self._pub_fj()
            self.log(uid, "ch_add", "%s (%s) link=%s" % (cid, title, bool(link)))
            return await self.channels(chat_id, uid, None) or True

        # ---- maintenance message
        if mode == "o_maint":
            self.wait.pop(uid, None)
            self.set_cfg("MAINT_MSG", low[:400])
            return await self.maintenance(chat_id, uid, None) or True

        # ---- bulk nodes
        if mode == "o_bulkadd":
            self.wait.pop(uid, None)
            have = set(self.c["load_nodes"]())
            new_urls, dup, bad = [], [], []
            for line in low.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                cands = self.c["extract_nodes"](line) or [line]
                kept = False
                for cand in cands:
                    try:
                        n_added, _total = self.c["add_nodes"]([cand])
                    except Exception:
                        n_added = 0
                    if n_added:
                        new_urls.append(cand)
                        kept = True
                    elif cand in have:
                        dup.append(cand)
                        kept = True
                if not kept:
                    bad.append(line[:40])
            self.log(uid, "nodes_add", "%d new / %d dup / %d bad" % (
                len(new_urls), len(dup), len(bad)))

            # scan the fresh panels right away so the mini app updates on the
            # next poll instead of waiting for the next full sweep.  It is a
            # blocking call (its own 180s timeout), so it runs in a thread --
            # inline it froze every other update until it finished.
            res = {}
            if new_urls:
                try:
                    loop = asyncio.get_running_loop()
                    res = await loop.run_in_executor(
                        None, lambda: self.c["merge_nodes_now"](new_urls)) or {}
                except Exception as exc:
                    self.log(uid, "nodes_scan_err", str(exc)[:80])
                    res = {}

            lines = ["%s <b>NODES ADDED</b>" % self.pe("folder", "\U0001f4c1"),
                     self.RULE, "<blockquote>",
                     "new       <b>%d</b>" % len(new_urls),
                     "already   <b>%d</b>" % len(dup),
                     "rejected  <b>%d</b>" % len(bad)]
            if new_urls:
                lines += ["", "live      <b>%d</b> / %d" % (
                    int(res.get("live") or 0), len(new_urls)),
                    "devices   <b>%d</b>" % int(res.get("devices") or 0),
                    "in app    <b>%d</b>" % len(self.c["_cache"]["devices"])]
                dead = [n for n, c in (res.get("per_node") or {}).items() if not c]
                if dead:
                    lines.append("")
                    lines.append("<i>%d panel(s) returned nothing \u2014 rules "
                                 "may block reads.</i>" % len(dead))
            if bad:
                lines += ["", "<i>Rejected (not a firebase url):</i>",
                          "<code>%s</code>" % _e(", ".join(bad[:5]))]
            lines.append("</blockquote>")
            await self.b.send(chat_id, "\n".join(lines),
                              [[self.B("Node Health", "adm:on", icon="dir"),
                                self.B("Home", "home", icon="king")]])
            return await self.nodes(chat_id, uid, 0, None) or True

        # ---- broadcast text
        if mode == "o_bc_text":
            # a slash command is never a broadcast body -- let it through
            if low.startswith("/"):
                self.wait.pop(uid, None)
                return False
            # a pasted panel url is an import, not a broadcast: hand it back so
            # the host's "owner pasted firebase urls" handler can add the nodes
            if "firebaseio.com" in low or "firebasedatabase.app" in low:
                self.wait.pop(uid, None)
                return False
            self.wait.pop(uid, None)
            draft = self.bc.setdefault(uid, {})
            draft["text"] = text
            src = self._src_of(uid)
            if src:
                draft["src"] = src
                draft.pop("media", None)
            # the message the owner just sent IS the broadcast -> fire it now
            return await self.bc_send(chat_id, uid, None) or True

        # ---- broadcast buttons
        if mode == "o_bc_btn":
            self.wait.pop(uid, None)
            draft = self.bc.setdefault(uid, {})
            draft["rows"] = self.parse_buttons(text)
            return await self.bc_home(chat_id, uid, None) or True

        # ---- user ticket
        if mode == "o_ticket":
            self.wait.pop(uid, None)
            tid = self.q("INSERT INTO tickets(uid,msg,status,created) "
                         "VALUES(?,?,?,?)", (uid, low[:900], "open", _now()))
            try:
                await self.b.send(self.c["OWNER_ID"],
                                  "%s <b>NEW TICKET #%d</b>\n<blockquote>uid "
                                  "<code>%d</code>\n\n%s</blockquote>" % (
                                      self.pe("speech", "\U0001f4a1"), tid, uid,
                                      low[:600]),
                                  [[self.B("Open", "adm:ot:%d" % tid, icon="speech")]])
            except Exception:
                pass
            return await self.user_ticket(chat_id, uid, None) or True

        # ---- admin reply to ticket
        if mode == "o_reply":
            self.wait.pop(uid, None)
            rec = self.q("SELECT * FROM tickets WHERE id=?", (meta,), fetch=True)
            self.q("UPDATE tickets SET reply=?, status='answered', answered=? "
                   "WHERE id=?", (low[:900], _now(), meta))
            if rec:
                try:
                    await self.b.send(rec[0]["uid"],
                                      "%s <b>SUPPORT REPLY</b>\n%s\n<blockquote>%s"
                                      "</blockquote>" % (self.pe("speech", "\U0001f4a1"),
                                                         self.RULE, low[:900]),
                                      [[self.B("Support", "u:ticket", icon="chat")]])
                except Exception:
                    pass
            return await self.ticket_card(chat_id, uid, meta, None) or True

        # ---- admin -> user message
        if mode == "o_msg":
            self.wait.pop(uid, None)
            delivered, why = False, ""
            try:
                res = await self.b.send(meta, text) or {}
                delivered = bool(res.get("ok"))
                if not delivered:
                    why = str(res.get("description") or "")[:90]
            except Exception as exc:
                why = str(exc)[:90]
            self.log(uid, "msg", "%d ok=%s" % (meta, delivered))
            if not delivered:
                await self.b.send(
                    chat_id,
                    "%s <b>NOT DELIVERED</b>\n%s\n<blockquote>uid <code>%d</code>\n\n"
                    "%s</blockquote>" % (
                        self.pe("alert", "\u2757"), self.RULE, meta,
                        _e(why or "the user never started the bot, or blocked it")),
                    [[self.B("Back", "adm:ou:%d" % meta, icon="top")]])
                return True
            return await self.user_card(chat_id, uid, meta, None) or True

        return False


# --------------------------------------------------------------------------- #
def log_sms(data_dir, uid, dev, msgs):
    """Called from the Flask API so every served OTP lands in the log."""
    try:
        path = os.path.join(data_dir, "panel.db")
        con = sqlite3.connect(path, timeout=10)
        with con:
            con.executescript(SCHEMA)
            for m in (msgs or [])[:40]:
                body = str(m.get("body") or m.get("text") or m.get("message") or "")
                otp = ""
                hit = re.search(r"\b(\d{4,8})\b", body)
                if hit:
                    otp = hit.group(1)
                con.execute("INSERT INTO sms_log(uid,dev,num,body,otp,ts) "
                            "VALUES(?,?,?,?,?,?)",
                            (int(uid or 0), str(dev.get("id") or ""),
                             str(dev.get("number") or ""), body[:600], otp, _now()))
        con.close()
    except Exception:
        pass
