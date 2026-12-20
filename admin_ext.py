#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
admin_ext.py  路  PagaLxOTP Ai full admin console
================================================================================
Premium monochrome admin surface for @PagaLOtpAi
Owner: 饾檹饾檭饾檧 饾檧饾檷饾檧饾檳 饾檧饾檷饾樇  (@TheErenEra)

Wiring inside app.py
--------------------
    import admin_ext
    ADMIN_CTX = { ... }                       # built after the helpers exist
    class Bot:
        def __init__(self):
            self.panel = admin_ext.Panel(self, ADMIN_CTX)

    # on_callback
    if data == "adm" or data.startswith("adm:") or data.startswith("u:") \
            or data.startswith("gv:"):
        return await self.panel.dispatch(data, chat_id, uid, mid, q.get("id"))

    # on_message  (before the legacy state machine)
    if await self.panel.catch_text(uid, chat_id, text):
        return

Storage: <DATA_DIR>/panel.db  (sqlite, WAL, created on first boot)
================================================================================
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import random
import re
import socket
import sqlite3
import string

import otp_ext
import time
import zipfile
from datetime import datetime, timezone

import aiohttp

E = html.escape

# --------------------------------------------------------------------------- #
#  BRANDING CONSTANTS  (PagaLxOTP Ai 路 @PagaLOtpAi 路 THE EREN ERA)
# --------------------------------------------------------------------------- #
BRAND_NAME = "PagaLxOTP Ai"
BRAND_USER = "@PagaLOtpAi"
BRAND_OWNER = "饾檹饾檭饾檧 饾檧饾檷饾檧饾檳 饾檧饾檷饾樇"
BRAND_OWNER_USER = "@TheErenEra"
BRAND_FOOTER = "%s \u2022 %s" % (BRAND_NAME, BRAND_USER)


# --------------------------------------------------------------------------- #
#  small helpers
# --------------------------------------------------------------------------- #
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(v) -> float:
    try:
        return float(v)
    except Exception:
        return 0.0


def _fmt(v) -> str:
    v = _num(v)
    return str(int(v)) if abs(v - int(v)) < 1e-9 else ("%.2f" % v)


def _code(prefix: str = "PX", n: int = 8) -> str:
    """PagaLxOTP redeem code prefix (was QX)."""
    al = string.ascii_uppercase + string.digits
    return prefix + "-" + "".join(random.choice(al) for _ in range(n))


def _cut(s, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "\u2026"


SCHEMA = """
CREATE TABLE IF NOT EXISTS vps(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    host TEXT, port TEXT, user TEXT, pass TEXT, note TEXT,
    kind TEXT DEFAULT 'stock', assigned_to INTEGER DEFAULT 0,
    assigned_at TEXT, status TEXT DEFAULT 'free', created TEXT);
CREATE TABLE IF NOT EXISTS redeem(
    code TEXT PRIMARY KEY, points REAL DEFAULT 1, used_by INTEGER DEFAULT 0,
    used_at TEXT, note TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS free_methods(
    id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, name TEXT, token TEXT,
    extra TEXT, enabled INTEGER DEFAULT 1, created TEXT);
CREATE TABLE IF NOT EXISTS staff(
    uid INTEGER PRIMARY KEY, role TEXT DEFAULT 'admin',
    added_by INTEGER DEFAULT 0, added TEXT);
CREATE TABLE IF NOT EXISTS channels(
    cid TEXT PRIMARY KEY, title TEXT, added TEXT);
CREATE TABLE IF NOT EXISTS payouts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, points REAL,
    method TEXT, address TEXT, status TEXT DEFAULT 'pending', created TEXT);
CREATE TABLE IF NOT EXISTS orders(
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, kind TEXT,
    amount REAL, status TEXT DEFAULT 'pending', created TEXT, paid_at TEXT);
CREATE TABLE IF NOT EXISTS giveaway(
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, prize REAL,
    status TEXT DEFAULT 'open', winner INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS gv_join(
    gid INTEGER, uid INTEGER, PRIMARY KEY(gid, uid));
CREATE TABLE IF NOT EXISTS provider_keys(
    id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT, key TEXT UNIQUE,
    state TEXT DEFAULT 'unknown', added TEXT, checked TEXT);
CREATE TABLE IF NOT EXISTS points(uid INTEGER PRIMARY KEY, bal REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS uban(
    uid INTEGER PRIMARY KEY, banned INTEGER DEFAULT 0, reason TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS logs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, action TEXT,
    detail TEXT, ts TEXT);
"""

DEFAULTS = {
    "ref_points": "1",
    "daily_bonus": "1",
    "max_vps_per_user": "1",
    "points_per_vps": "5",
    "support": "@TheErenEra",
    "buy_contact": "@TheErenEra",
    "payout_channel": "",
    "payout_min": "10",
    "src_price": "800",
    "src_min": "300",
    "ui_mode": "2",
    "stock_auto": "0",
}


# --------------------------------------------------------------------------- #
#  the panel
# --------------------------------------------------------------------------- #
class Panel:
    def __init__(self, bot, ctx: dict):
        self.b = bot
        self.c = ctx
        self.db_path = os.path.join(ctx["DATA_DIR"], "panel.db")
        self.wait: dict[int, tuple] = {}
        self.init_db()
        self.otp = otp_ext.OtpExt(self)

    # ---------------------------------------------------------------- storage
    def con(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    def q(self, sql: str, args: tuple = (), fetch: bool = False):
        with self.con() as c:
            cur = c.execute(sql, args)
            if fetch:
                return [dict(r) for r in cur.fetchall()]
            c.commit()
            return cur.lastrowid

    def init_db(self) -> None:
        with self.con() as c:
            c.executescript(SCHEMA)
            c.commit()
        for k, v in DEFAULTS.items():
            if not self.q("SELECT v FROM settings WHERE k=?", (k,), fetch=True):
                self.q("INSERT INTO settings(k,v) VALUES(?,?)", (k, v))

    def st(self, k: str, default: str = "") -> str:
        r = self.q("SELECT v FROM settings WHERE k=?", (k,), fetch=True)
        return r[0]["v"] if r else default

    def set_st(self, k: str, v) -> None:
        self.q("INSERT INTO settings(k,v) VALUES(?,?) "
               "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))

    def bal(self, uid: int) -> float:
        r = self.q("SELECT bal FROM points WHERE uid=?", (uid,), fetch=True)
        return _num(r[0]["bal"]) if r else 0.0

    def add_bal(self, uid: int, delta: float) -> float:
        cur = self.bal(uid) + _num(delta)
        self.q("INSERT INTO points(uid,bal) VALUES(?,?) "
               "ON CONFLICT(uid) DO UPDATE SET bal=excluded.bal", (uid, cur))
        return cur

    def banned(self, uid: int) -> bool:
        r = self.q("SELECT banned FROM uban WHERE uid=?", (uid,), fetch=True)
        return bool(r and r[0]["banned"])

    def set_ban(self, uid: int, flag: bool, reason: str = "") -> None:
        self.q("INSERT INTO uban(uid,banned,reason,ts) VALUES(?,?,?,?) "
               "ON CONFLICT(uid) DO UPDATE SET banned=excluded.banned, "
               "reason=excluded.reason, ts=excluded.ts",
               (uid, 1 if flag else 0, reason, _now()))

    def is_admin(self, uid: int) -> bool:
        if uid and uid == self.c["OWNER_ID"]:
            return True
        if uid and uid in (self.c.get("OWNER_IDS") or ()):
            return True
        return bool(self.q("SELECT uid FROM staff WHERE uid=?", (uid,), fetch=True))

    def is_owner(self, uid: int) -> bool:
        """Full-admin check.  A hard-coded owner always wins; a staff record
        with role 'owner'/'full'/'super'/'root' is treated exactly the same, so the
        console can promote anybody to a second (or third) owner."""
        if not uid:
            return False
        if uid == self.c["OWNER_ID"]:
            return True
        if uid in (self.c.get("OWNER_IDS") or ()):
            return True
        r = self.q("SELECT role FROM staff WHERE uid=?", (uid,), fetch=True)
        if not r:
            return False
        return str(r[0].get("role") or "").strip().lower() in (
            "owner", "full", "super", "root")

    def logact(self, uid: int, action: str, detail: str = "") -> None:
        try:
            self.q("INSERT INTO logs(uid,action,detail,ts) VALUES(?,?,?,?)",
                   (uid, action, str(detail)[:300], _now()))
        except Exception:
            pass

    # ---------------------------------------------------------------- render
    def _tone(self, rows):
        """User-side screens follow one colour rule everywhere:
        first 4 -> primary (blue/purple), half of the rest -> danger (red),
        whatever is left -> success (green). Admin screens keep their own."""
        flat = [b for r in (rows or []) for b in r]
        if not flat:
            return rows
        for b in flat:
            d = str(b.get("callback_data") or "")
            if not (d == "home" or d.startswith("u:") or b.get("web_app")):
                return rows
        fn = self.c.get("tone_rows")
        return fn(rows) if callable(fn) else rows

    async def show(self, chat_id, mid, text, rows):
        rows = self._tone(rows)
        if mid:
            r = await self.b.edit(chat_id, mid, text, rows)
            if r.get("ok") or "not modified" in str(r.get("description", "")).lower():
                return r
        return await self.b.send(chat_id, text, rows)

    async def send(self, chat_id, mid, text, rows=None):
        """Convenience: edit when we have a message id, else send fresh."""
        rows = self._tone(rows)
        if mid:
            r = await self.b.edit(chat_id, mid, text, rows)
            if r.get("ok") or "not modified" in str(r.get("description", "")).lower():
                return r
        return await self.b.send(chat_id, text, rows)

    def B(self, text, data=None, **kw):
        return self.c["B"](text, data, **kw)

    def pe(self, key, fb="\u25c8"):
        return self.c["pe"](key, fb)

    @property
    def RULE(self):
        return self.c["RULE"]

    # ======================================================================
    #  HOME
    # ======================================================================
    async def home(self, chat_id, uid, edit_id=None):
        if not self.is_admin(uid):
            return None
        vps = self.q("SELECT COUNT(*) c FROM vps", fetch=True)[0]["c"]
        stock = self.q("SELECT COUNT(*) c FROM vps WHERE assigned_to=0", fetch=True)[0]["c"]
        users = self.c["load_users"]()
        codes = self.q("SELECT COUNT(*) c FROM redeem WHERE used_by=0", fetch=True)[0]["c"]
        keys = len(self.c["load_keys"]())
        nodes = len(self.c["load_nodes"]())
        devs = self.c["_cache"]["devices"]
        online = sum(1 for d in devs.values() if d.get("online"))
        pend = self.q("SELECT COUNT(*) c FROM payouts WHERE status='pending'",
                      fetch=True)[0]["c"]
        orders = self.q("SELECT COUNT(*) c FROM orders WHERE status='pending'",
                        fetch=True)[0]["c"]
        text = (
            "%s <b>%s \u2014 ADMIN CONSOLE</b>\n%s\n"
            "<blockquote>Owner  <b>%s</b>\nHandle <b>%s</b>\n\n"
            "%s nodes      <b>%d</b> / %d\n"
            "%s devices    <b>%d</b>  (online %d)\n"
            "%s users      <b>%d</b>\n"
            "%s keys       <b>%d</b>   codes <b>%d</b>\n"
            "%s vps        <b>%d</b>   stock <b>%d</b>\n"
            "%s pending    payouts <b>%d</b>  orders <b>%d</b>\n"
            "</blockquote>"
        ) % (self.pe("tools", "\U0001f6e0"), BRAND_NAME.upper(), self.RULE,
             BRAND_OWNER, BRAND_OWNER_USER,
             self.pe("dir", "\U0001f52e"), nodes, self.c["MAX_NODES"],
             self.pe("mobile", "\U0001f4f1"), len(devs), online,
             self.pe("person", "\U0001f464"), len(users),
             self.pe("key", "\U0001f511"), keys, codes,
             self.pe("robot", "\U0001f916"), vps, stock,
             self.pe("money", "\U0001f4b0"), pend, orders)

        rows = []
        if self.is_owner(uid):
            rows.append([self.B("Admins", "adm:staff", icon="crown", tone="danger"),
                         self.B("Built-in VPS", "adm:bi", icon="robot", tone="success")])
        rows += [
            [self.B("Add VPS", "adm:add", icon="folder", tone="success"),
             self.B("Stock", "adm:stock", icon="dir")],
            [self.B("Giveaway", "adm:giveaway", icon="gift", tone="success"),
             self.B("Users", "adm:users", icon="person")],
            [self.B("Set Points", "adm:points", icon="money"),
             self.B("Ref Points", "adm:set:ref_points", icon="giftbox", tone="success")],
            [self.B("Daily Bonus", "adm:set:daily_bonus", icon="clock"),
             self.B("Channels", "adm:ch", icon="link", tone="danger")],
            [self.B("Create Redeem", "adm:redeem", icon="key", tone="success"),
             self.B("All Codes", "adm:codes", icon="abc")],
            [self.B("Payout Channel", "adm:payout", icon="moneyout", tone="success"),
             self.B("Broadcast", "adm:bc", icon="mega", tone="danger")],
            [self.B("Manage VPS", "adm:delvps", icon="cross", tone="danger"),
             self.B("Stats", "adm:stats", icon="stats2")],
            [self.B("Auto Add VPS", "adm:auto", icon="robot", tone="success"),
             self.B("DB Backup", "adm:backup", icon="dir")],
            [self.B("Free Methods", "adm:free", icon="free", tone="success"),
             self.B("Premium Sender", "adm:ub", icon="star", tone="success")],
            [self.B("VPS Vault", "adm:vault", icon="lock", tone="success"),
             self.B("Typewriter", "adm:tw", icon="gear")],
            [self.B("Source Store", "adm:src", icon="key2", tone="danger"),
             self.B("Provider Keys", "adm:keys", icon="plug", tone="success")],
            [self.B("VPS Limit", "adm:set:max_vps_per_user", icon="person"),
             self.B("Cleanup Nodes", "adm:clean", icon="dead", tone="danger")],
            [self.B("Set Support", "adm:set:support", icon="chat", tone="success"),
             self.B("Buy Contact", "adm:set:buy_contact", icon="credit")],
            [self.B("OTP Suite", "adm:osuite", icon="tools", tone="primary"),
             self.B("OTP Core", "adm:core", icon="gear")],
            [self.B("Main Menu", "home", icon="king", tone="danger")],
        ]
        return await self.show(chat_id, edit_id, text, rows)

    # ======================================================================
    #  OTP CORE (the original six, kept and expanded)
    # ======================================================================
    async def core(self, chat_id, uid, mid=None):
        nodes = self.c["load_nodes"]()
        keys = self.c["custom_keys"](8)
        text = (
            "%s <b>%s \u2014 OTP CORE</b>\n%s\n"
            "<blockquote>nodes <b>%d</b>\ncustom keys <b>%d</b>\n"
            "scan <b>%s</b></blockquote>"
        ) % (self.pe("gear", "\u2699"), BRAND_NAME, self.RULE, len(nodes), len(keys),
             self.c["_cache"]["scanned_at"] or "\u2014")
        rows = [
            [self.B("Rescan Now", "adm:scan", icon="sync", tone="success"),
             self.B("Add Nodes", "adm:nodes:add", icon="folder")],
            [self.B("Node List", "adm:nodes:0", icon="dir"),
             self.B("Custom Key", "adm:keynew", icon="key")],
            [self.B("Key List", "adm:keylist", icon="abc"),
             self.B("Premium UI", "adm:ui", icon="star")],
            [self.B("Back", "adm", icon="top")],
        ]
        return await self.show(chat_id, mid, text, rows)

    async def ui_mode(self, chat_id, uid, mid=None):
        mode = int(_num(self.st("ui_mode", "2")))
        mode = (mode + 1) % 3
        self.set_st("ui_mode", mode)
        prem = self.c["PREMIUM"]
        prem["text"] = mode >= 2
        prem["icons"] = mode >= 1
        label = {0: "OFF \u2014 plain text", 1: "FAST \u2014 icons only",
                 2: "FULL \u2014 premium text + icons"}[mode]
        text = ("%s <b>UI MODE</b>\n%s\n<blockquote>mode <b>%d</b>\n"
                "%s</blockquote>") % (self.pe("gear", "\u2699"), self.RULE, mode, label)
        rows = [[self.B("Cycle Again", "adm:ui", icon="sync"),
                 self.B("Admin", "adm", icon="gear")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  ADD VPS / STOCK / AUTO / BUILT-IN
    # ======================================================================
    async def add_vps(self, chat_id, uid, mid=None):
        self.wait[uid] = ("vps_add", None)
        text = (
            "%s <b>ADD VPS</b>\n%s\n"
            "<blockquote>One per line:\n"
            "<code>host:port:user:password</code>\n"
            "<code>host:port:user:password|note</code>\n\n"
            "Bulk paste is fine \u2014 1 line or 500.</blockquote>"
        ) % (self.pe("folder", "\U0001f4c1"), self.RULE)
        rows = [[self.B("Cancel", "adm", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    async def stock(self, chat_id, uid, page=0, mid=None):
        per = 6
        total = self.q("SELECT COUNT(*) c FROM vps WHERE assigned_to=0", fetch=True)[0]["c"]
        pages = max(1, (total + per - 1) // per)
        page = max(0, min(page, pages - 1))
        recs = self.q("SELECT * FROM vps WHERE assigned_to=0 ORDER BY id DESC "
                      "LIMIT ? OFFSET ?", (per, page * per), fetch=True)
        rows = []
        for r in recs:
            rows.append([
                self.B("%s:%s" % (_cut(r["host"], 18), r["port"] or "22"),
                       "noop", icon="dir"),
                self.B("Del", "adm:stockdel:%d" % r["id"], icon="cross", tone="danger"),
            ])
        if not recs:
            rows.append([self.B("Stock empty \u2014 add VPS", "adm:add", icon="folder")])
        nav = []
        if page > 0:
            nav.append(self.B("Prev", "adm:stock:%d" % (page - 1), icon="top"))
        nav.append(self.B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(self.B("Next", "adm:stock:%d" % (page + 1), icon="arrow"))
        rows.append(nav)
        rows.append([self.B("Add VPS", "adm:add", icon="folder", tone="success"),
                     self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>STOCK</b>\n%s\n<blockquote>free <b>%d</b>\n"
                "total <b>%d</b></blockquote>") % (
            self.pe("dir", "\U0001f52e"), self.RULE, total,
            self.q("SELECT COUNT(*) c FROM vps", fetch=True)[0]["c"])
        return await self.show(chat_id, mid, text, rows)

    async def auto_add(self, chat_id, uid, mid=None):
        methods = self.q("SELECT * FROM free_methods WHERE enabled=1", fetch=True)
        made = 0
        for m in methods:
            try:
                ex = json.loads(m["extra"] or "{}")
            except Exception:
                ex = {}
            host = ex.get("repo") or ex.get("app") or ex.get("region") or m["key"]
            exists = self.q("SELECT id FROM vps WHERE host=? AND kind='free'",
                            (host,), fetch=True)
            if exists:
                continue
            self.q("INSERT INTO vps(host,port,user,pass,note,kind,created) "
                   "VALUES(?,?,?,?,?,?,?)",
                   (host, "22", "free", "-", m["name"] or m["key"], "free", _now()))
            made += 1
        text = ("%s <b>AUTO ADD VPS</b>\n%s\n<blockquote>methods scanned <b>%d</b>\n"
                "new stock rows <b>%d</b></blockquote>") % (
            self.pe("robot", "\U0001f916"), self.RULE, len(methods), made)
        rows = [[self.B("Stock", "adm:stock", icon="dir"),
                 self.B("Free Methods", "adm:free", icon="free")],
                [self.B("Admin", "adm", icon="gear")]]
        return await self.show(chat_id, mid, text, rows)

    async def builtin(self, chat_id, uid, mid=None):
        if not self.is_owner(uid):
            return None
        recs = self.q("SELECT * FROM vps WHERE kind='builtin' ORDER BY id DESC",
                      fetch=True)
        rows = []
        for r in recs:
            rows.append([self.B("%s:%s" % (_cut(r["host"], 20), r["port"]),
                                "noop", icon="robot"),
                         self.B("Del", "adm:stockdel:%d" % r["id"],
                                icon="cross", tone="danger")])
        rows.append([self.B("Create From This Host", "adm:bi:new",
                            icon="robot", tone="success")])
        rows.append([self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>BUILT-IN VPS</b>\n%s\n<blockquote>Records that point at "
                "the machine this bot runs on. They are handed out like normal "
                "stock but flagged <b>builtin</b> so you can purge them in one "
                "tap.</blockquote>\n<b>%d</b> record(s)") % (
            self.pe("robot", "\U0001f916"), self.RULE, len(recs))
        return await self.show(chat_id, mid, text, rows)

    async def builtin_new(self, chat_id, uid, mid=None):
        if not self.is_owner(uid):
            return None
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            ip = ""
        # the hostname inside a container/host is not reachable over ssh from
        # the outside, so the record has to carry the resolved address
        host = ip or socket.gethostname() or "127.0.0.1"
        self.q("INSERT INTO vps(host,port,user,pass,note,kind,created) "
               "VALUES(?,?,?,?,?,?,?)",
               (host, "22", "root", "-", "builtin %s" % host, "builtin", _now()))
        return await self.builtin(chat_id, uid, mid)

    # ======================================================================
    #  USERS
    # ======================================================================
    async def users(self, chat_id, uid, page=0, mid=None):
        per = 8
        recs = self.c["load_users"]()
        items = sorted(recs.items(),
                       key=lambda kv: _num(kv[1].get("access_started_at") or 0),
                       reverse=True)
        pages = max(1, (len(items) + per - 1) // per)
        page = max(0, min(page, pages - 1))
        rows = []
        for u, r in items[page * per:(page + 1) * per]:
            st = self.c["access_state"](int(u))
            mark = "green" if st.get("valid") else "red"
            who = r.get("username") or r.get("first_name") or str(u)
            rows.append([
                self.B("%s \u00b7 %s" % (_cut(who, 14), _fmt(self.bal(int(u)))),
                       "adm:u:%s" % u, icon=mark),
            ])
        if not items:
            rows.append([self.B("No users yet", "noop", icon="person")])
        nav = []
        if page > 0:
            nav.append(self.B("Prev", "adm:users:%d" % (page - 1), icon="top"))
        nav.append(self.B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(self.B("Next", "adm:users:%d" % (page + 1), icon="arrow"))
        rows.append(nav)
        rows.append([self.B("Find By ID", "adm:ufind", icon="look", tone="success"),
                     self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>USERS</b>\n%s\n<blockquote>total <b>%d</b></blockquote>") % (
            self.pe("person", "\U0001f464"), self.RULE, len(items))
        return await self.show(chat_id, mid, text, rows)

    async def user_card(self, chat_id, uid, target, mid=None):
        rec = self.c["get_user"](target) or {}
        st = self.c["access_state"](target)
        vps = self.q("SELECT COUNT(*) c FROM vps WHERE assigned_to=?",
                     (target,), fetch=True)[0]["c"]
        ban = self.banned(target)
        text = (
            "%s <b>USER %s</b>\n%s\n"
            "<blockquote>"
            "name     <b>%s</b>\n"
            "username <b>@%s</b>\n"
            "key      <code>%s</code>\n"
            "access   <b>%s</b>\n"
            "points   <b>%s</b>\n"
            "vps      <b>%d</b>\n"
            "banned   <b>%s</b>\n"
            "</blockquote>"
        ) % (self.pe("person", "\U0001f464"), target, self.RULE,
             E(_cut(rec.get("first_name") or "\u2014", 20)),
             E(rec.get("username") or "\u2014"),
             E(rec.get("key") or "\u2014"),
             self.c["fmt_remaining"](st["remaining"]) if st.get("valid") else "expired",
             _fmt(self.bal(target)), vps, "YES" if ban else "no")
        rows = [
            [self.B("Unban" if ban else "Ban", "adm:ub:%d" % target,
                    icon="unlock" if ban else "lock", tone="danger"),
             self.B("Reset Access", "adm:ureset:%d" % target, icon="sync")],
            [self.B("+10 Points", "adm:up:%d:10" % target, icon="money", tone="success"),
             self.B("-10 Points", "adm:up:%d:-10" % target, icon="moneyout", tone="danger")],
            [self.B("+1 Hour", "adm:uext:%d" % target, icon="hour", tone="success"),
             self.B("New Key", "adm:ukey:%d" % target, icon="key")],
            [self.B("Message", "adm:umsg:%d" % target, icon="chat"),
             self.B("Back", "adm:users:0", icon="top")],
        ]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  SETTINGS
    # ======================================================================
    async def points_menu(self, chat_id, uid, mid=None):
        rows = [
            [self.B("Ref Points", "adm:set:ref_points", icon="giftbox", tone="success"),
             self.B("Daily Bonus", "adm:set:daily_bonus", icon="clock")],
            [self.B("Points / VPS", "adm:set:points_per_vps", icon="robot"),
             self.B("VPS Limit", "adm:set:max_vps_per_user", icon="person")],
            [self.B("Payout Min", "adm:set:payout_min", icon="moneyout"),
             self.B("Admin", "adm", icon="gear")],
        ]
        text = (
            "%s <b>POINT ECONOMY</b>\n%s\n"
            "<blockquote>ref points     <b>%s</b>\n"
            "daily bonus    <b>%s</b>\n"
            "points / vps   <b>%s</b>\n"
            "vps per user   <b>%s</b>\n"
            "payout min     <b>%s</b></blockquote>"
        ) % (self.pe("money", "\U0001f4b0"), self.RULE,
             self.st("ref_points"), self.st("daily_bonus"),
             self.st("points_per_vps"), self.st("max_vps_per_user"),
             self.st("payout_min"))
        return await self.show(chat_id, mid, text, rows)

    async def ask_set(self, chat_id, uid, key, mid=None):
        self.wait[uid] = ("set", key)
        label = key.replace("_", " ").title()
        text = ("%s <b>SET %s</b>\n%s\n<blockquote>current  <b>%s</b>\n\n"
                "Send the new value.</blockquote>") % (
            self.pe("gear", "\u2699"), label.upper(), self.RULE, self.st(key))
        rows = [[self.B("Cancel", "adm", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  CHANNELS
    # ======================================================================
    async def channels(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM channels ORDER BY added DESC", fetch=True)
        rows = []
        for r in recs:
            rows.append([self.B(_cut(r["title"] or r["cid"], 22), "noop", icon="link"),
                         self.B("Del", "adm:chdel:%s" % r["cid"],
                                icon="cross", tone="danger")])
        rows.append([self.B("Add Channel", "adm:chadd", icon="link", tone="success")])
        rows.append([self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>FORCE-JOIN CHANNELS</b>\n%s\n<blockquote>%d channel(s)\n"
                "Bot must be admin in each one.</blockquote>") % (
            self.pe("link", "\U0001f517"), self.RULE, len(recs))
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  REDEEM CODES
    # ======================================================================
    async def redeem_new(self, chat_id, uid, mid=None):
        self.wait[uid] = ("redeem", None)
        text = ("%s <b>CREATE REDEEM CODE</b>\n%s\n<blockquote>Send the point "
                "value \u2014 e.g. <code>5</code>\n\nA one-time code is minted "
                "and works in <b>Redeem Code</b> on the user side.</blockquote>") % (
            self.pe("key", "\U0001f511"), self.RULE)
        rows = [[self.B("Cancel", "adm", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    async def codes(self, chat_id, uid, page=0, mid=None):
        per = 8
        total = self.q("SELECT COUNT(*) c FROM redeem", fetch=True)[0]["c"]
        pages = max(1, (total + per - 1) // per)
        page = max(0, min(page, pages - 1))
        recs = self.q("SELECT * FROM redeem ORDER BY created DESC LIMIT ? OFFSET ?",
                      (per, page * per), fetch=True)
        rows = []
        for r in recs:
            used = bool(r["used_by"])
            rows.append([
                self.B("%s \u00b7 %s" % (r["code"], _fmt(r["points"])),
                       "noop", icon="red" if used else "green"),
                self.B("Del", "adm:codedel:%s" % r["code"], icon="cross", tone="danger"),
            ])
        if not recs:
            rows.append([self.B("No codes \u2014 create one", "adm:redeem", icon="key")])
        nav = []
        if page > 0:
            nav.append(self.B("Prev", "adm:codes:%d" % (page - 1), icon="top"))
        nav.append(self.B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(self.B("Next", "adm:codes:%d" % (page + 1), icon="arrow"))
        rows.append(nav)
        rows.append([self.B("New Code", "adm:redeem", icon="key", tone="success"),
                     self.B("Admin", "adm", icon="gear")])
        unused = self.q("SELECT COUNT(*) c FROM redeem WHERE used_by=0",
                        fetch=True)[0]["c"]
        text = ("%s <b>REDEEM CODES</b>\n%s\n<blockquote>total <b>%d</b>\n"
                "unused <b>%d</b></blockquote>") % (
            self.pe("abc", "\U0001f524"), self.RULE, total, unused)
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  PAYOUTS
    # ======================================================================
    async def payout(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM payouts ORDER BY id DESC LIMIT 8", fetch=True)
        rows = []
        for r in recs:
            tag = {"pending": "yellow", "paid": "green", "rejected": "red"}.get(
                r["status"], "dir")
            if r["status"] == "pending":
                rows.append([
                    self.B("%s \u00b7 %s" % (r["uid"], _fmt(r["points"])),
                           "noop", icon=tag),
                    self.B("Pay", "adm:payok:%d" % r["id"], icon="check", tone="success"),
                    self.B("Rej", "adm:payno:%d" % r["id"], icon="cross", tone="danger"),
                ])
            else:
                rows.append([self.B("%s \u00b7 %s \u00b7 %s" % (
                    r["uid"], _fmt(r["points"]), r["status"]), "noop", icon=tag)])
        rows.append([self.B("Set Payout Channel", "adm:set:payout_channel",
                            icon="mega", tone="success")])
        rows.append([self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>PAYOUTS</b>\n%s\n<blockquote>channel  <b>%s</b>\n"
                "min      <b>%s</b> points</blockquote>") % (
            self.pe("moneyout", "\U0001f4b8"), self.RULE,
            self.st("payout_channel") or "\u2014", self.st("payout_min"))
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  MANAGE VPS
    # ======================================================================
    async def manage_vps(self, chat_id, uid, page=0, mid=None):
        per = 6
        total = self.q("SELECT COUNT(*) c FROM vps WHERE assigned_to>0",
                       fetch=True)[0]["c"]
        pages = max(1, (total + per - 1) // per)
        page = max(0, min(page, pages - 1))
        recs = self.q("SELECT * FROM vps WHERE assigned_to>0 ORDER BY id DESC "
                      "LIMIT ? OFFSET ?", (per, page * per), fetch=True)
        rows = []
        for r in recs:
            rows.append([
                self.B("%s \u2192 %s" % (_cut(r["host"], 14), r["assigned_to"]),
                       "noop", icon="dir"),
                self.B("Free", "adm:vpsfree:%d" % r["id"], icon="unlock", tone="success"),
                self.B("Del", "adm:stockdel:%d" % r["id"], icon="cross", tone="danger"),
            ])
        if not recs:
            rows.append([self.B("Nothing assigned", "noop", icon="dir")])
        nav = []
        if page > 0:
            nav.append(self.B("Prev", "adm:delvps:%d" % (page - 1), icon="top"))
        nav.append(self.B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(self.B("Next", "adm:delvps:%d" % (page + 1), icon="arrow"))
        rows.append(nav)
        rows.append([self.B("Stock", "adm:stock", icon="dir"),
                     self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>MANAGE VPS</b>\n%s\n<blockquote>assigned <b>%d</b></blockquote>") % (
            self.pe("cross", "\u274c"), self.RULE, total)
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  STATS
    # ======================================================================
    async def stats(self, chat_id, uid, mid=None):
        users = self.c["load_users"]()
        active = sum(1 for u in users if self.c["access_state"](int(u)).get("valid"))
        devs = self.c["_cache"]["devices"]
        top = self.q("SELECT uid, bal FROM points ORDER BY bal DESC LIMIT 5", fetch=True)
        top_txt = "\n".join("%d. <code>%s</code> \u2014 <b>%s</b>" % (
            i + 1, r["uid"], _fmt(r["bal"])) for i, r in enumerate(top)) or "\u2014"
        text = (
            "%s <b>%s \u2014 STATS</b>\n%s\n"
            "<blockquote>users       <b>%d</b>  (active %d)\n"
            "devices     <b>%d</b>  (online %d)\n"
            "nodes       <b>%d</b>\n"
            "keys        <b>%d</b>\n"
            "vps         <b>%d</b>  stock <b>%d</b>\n"
            "codes       <b>%d</b>\n"
            "payouts     <b>%d</b>\n"
            "</blockquote>\n%s\n<b>TOP POINTS</b>\n%s"
        ) % (self.pe("stats2", "\U0001f4ca"), BRAND_NAME, self.RULE,
             len(users), active, len(devs),
             sum(1 for d in devs.values() if d.get("online")),
             len(self.c["load_nodes"]()), len(self.c["load_keys"]()),
             self.q("SELECT COUNT(*) c FROM vps", fetch=True)[0]["c"],
             self.q("SELECT COUNT(*) c FROM vps WHERE assigned_to=0", fetch=True)[0]["c"],
             self.q("SELECT COUNT(*) c FROM redeem", fetch=True)[0]["c"],
             self.q("SELECT COUNT(*) c FROM payouts", fetch=True)[0]["c"],
             self.RULE, top_txt)
        rows = [[self.B("Rescan", "adm:scan", icon="sync", tone="success"),
                 self.B("Admin", "adm", icon="gear")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  BACKUP  路  automatic every N hours -> every owner, plus manual restore
    # ======================================================================
    async def backup(self, chat_id, uid, mid=None):
        cfg = self.c["backup_cfg"]()
        hours = float(cfg.get("hours") or 3)
        auto = bool(cfg.get("enabled", True))
        last = float(cfg.get("last") or 0)
        nxt = self.c["next_backup_at"]()
        left = max(0, int(nxt - time.time()))
        targets = self.c["backup_targets"]()
        users = len(self.c["load_users"]())
        keys = len(self.c["load_keys"]())
        text = (
            "%s <b>DATABASE BACKUP</b>\n%s\n"
            "<blockquote>"
            "%s <b>Auto</b>  %s  every <b>%s hours</b>\n"
            "%s <b>Next</b>  in <b>%s</b>\n"
            "%s <b>Last</b>  %s\n"
            "%s <b>Sent</b>  <b>%s</b> snapshots - <b>%s</b> failed\n"
            "%s <b>Targets</b>  %s\n\n"
            "%s users <b>%d</b> - keys <b>%d</b></blockquote>\n"
            "%s\n<blockquote>send any snapshot .zip back to this chat and the "
            "bot restores it automatically.</blockquote>") % (
            self.pe("dir", "\U0001f4c1"), self.RULE,
            self.pe("sync", "\U0001f504"), "ON" if auto else "OFF",
            _fmt(hours),
            self.pe("clock", "\U0001f550"),
            (self._dur(left) if auto else "paused"),
            self.pe("check", "\u2705"),
            (self._ago(last) if last else "never"),
            self.pe("mega", "\U0001f4e3"), int(cfg.get("sent") or 0),
            int(cfg.get("errors") or 0),
            self.pe("person", "\U0001f464"),
            " ".join("<code>%s</code>" % t for t in targets) or "no owner",
            self.pe("chart", "\U0001f4ca"), users, keys,
            self.RULE)
        rows = [
            [self.B("Backup Now", "adm:bk:now", icon="dir", tone="success"),
             self.B("Send to Owners", "adm:bk:send", icon="mega", tone="danger")],
            [self.B("Every 1h", "adm:bk:h:1", icon="clock", tone="success"),
             self.B("3h", "adm:bk:h:3", icon="clock", tone="success"),
             self.B("6h", "adm:bk:h:6", icon="clock", tone="success"),
             self.B("12h", "adm:bk:h:12", icon="clock", tone="success")],
            [self.B("Auto: %s" % ("ON" if auto else "OFF"), "adm:bk:auto",
                    icon="sync", tone="danger" if auto else "success")],
            [self.B("Admin", "adm", icon="gear")],
        ]
        return await self.show(chat_id, mid, text, rows)

    def _ago(self, ts) -> str:
        try:
            d = max(0, int(time.time() - float(ts or 0)))
        except (TypeError, ValueError):
            return "never"
        if not ts:
            return "never"
        if d < 60:
            return "%ds ago" % d
        if d < 3600:
            return "%dm ago" % (d // 60)
        if d < 86400:
            return "%dh ago" % (d // 3600)
        return "%dd ago" % (d // 86400)

    def _dur(self, sec) -> str:
        try:
            sec = max(0, int(float(sec or 0)))
        except (TypeError, ValueError):
            sec = 0
        h, m = sec // 3600, (sec % 3600) // 60
        if h:
            return "%dh %02dm" % (h, m)
        return "%dm" % m

    async def backup_now(self, chat_id, uid, mid=None, label="manual"):
        """Zip the live database and hand it over in this chat right away."""
        try:
            path = self.c["build_backup_zip"](label)
        except Exception as exc:
            return await self.send(chat_id, mid,
                                   "%s <b>BACKUP FAILED</b>\n<blockquote>%s"
                                   "</blockquote>" % (self.pe("alert", "\u2757"),
                                                      E(str(exc)[:200])),
                                   [[self.B("Backup", "adm:backup", icon="dir")]])
        try:
            res = await self.send_doc(
                chat_id, path,
                "%s <b>%s \u2014 DB BACKUP</b>\n<blockquote>users <b>%d</b> - keys "
                "<b>%d</b></blockquote>" % (
                    self.pe("dir", "\U0001f4c1"), BRAND_NAME,
                    len(self.c["load_users"]()), len(self.c["load_keys"]())))
            if not res.get("ok"):
                return await self.send(
                    chat_id, mid,
                    "%s <b>BACKUP FAILED</b>\n<blockquote>%s</blockquote>" % (
                        self.pe("alert", "\u2757"),
                        E(str(res.get("description"))[:200])),
                    [[self.B("Backup", "adm:backup", icon="dir")]])
            self.logact(uid, "backup", "manual snapshot")
            return await self.backup(chat_id, uid, mid)
        finally:
            try:
                os.remove(path)
            except Exception:
                pass

    async def backup_owners(self, chat_id, uid, mid=None):
        """Push one snapshot to every owner account immediately."""
        try:
            # run_backup_now is synchronous and uploads a file per target, so it
            # has to leave the event loop or every button press hangs meanwhile
            got = await asyncio.to_thread(self.c["run_backup_now"], "manual")
        except Exception as exc:
            return await self.send(chat_id, mid,
                                   "%s <b>BACKUP FAILED</b>\n<blockquote>%s"
                                   "</blockquote>" % (self.pe("alert", "\u2757"),
                                                      E(str(exc)[:200])),
                                   [[self.B("Backup", "adm:backup", icon="dir")]])
        await self.send(chat_id, mid,
                        "%s <b>BACKUP DELIVERED</b>\n%s\n<blockquote>sent to "
                        "<b>%d</b> chat(s).</blockquote>" % (
                            self.pe("check", "\u2705"), self.RULE, len(got)))
        return await self.backup(chat_id, uid, None)

    async def send_doc(self, chat_id, path, caption=""):
        sess = await self.c["http"]()
        url = self.c["API_BASE"] + "sendDocument"
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        if caption:
            form.add_field("caption", caption[:1000])
            form.add_field("parse_mode", "HTML")
        with open(path, "rb") as fh:
            form.add_field("document", fh, filename=os.path.basename(path))
            try:
                async with sess.post(url, data=form, proxy=self.c["outbound_proxy"](),
                                     timeout=aiohttp.ClientTimeout(total=120)) as resp:
                    return await resp.json(content_type=None)
            except Exception as exc:
                return {"ok": False, "description": str(exc)}

    # ======================================================================
    #  FREE METHODS
    # ======================================================================
    async def free(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM free_methods ORDER BY id", fetch=True)
        rows = [[self.B("Add Method", "adm:free:new", icon="giftbox", tone="success"),
                 self.B("Create VPS", "adm:auto", icon="bolt", tone="danger")]]
        for r in recs[:6]:
            rows.append([
                self.B("Test " + _cut(r["name"] or r["key"], 12),
                       "adm:free:test:%d" % r["id"], icon="plug"),
                self.B("Del " + _cut(r["name"] or r["key"], 10),
                       "adm:free:del:%d" % r["id"], icon="cross", tone="danger"),
            ])
        rows.append([self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>FREE METHODS</b>\n%s\n<blockquote>Zero-cost providers the "
                "auto-add engine can turn into stock rows.</blockquote>\n"
                "<b>%d</b> method(s)") % (
            self.pe("free", "\U0001f193"), self.RULE, len(recs))
        return await self.show(chat_id, mid, text, rows)

    async def free_new(self, chat_id, uid, mid=None):
        self.wait[uid] = ("free_new", None)
        text = ("%s <b>ADD FREE METHOD</b>\n%s\n<blockquote>Format:\n"
                "<code>key|name|target</code>\n\ne.g. "
                "<code>gha|GitHub Actions|https://github.com/features/actions</code>"
                "</blockquote>") % (self.pe("gift", "\U0001f381"), self.RULE)
        rows = [[self.B("Cancel", "adm:free", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  PREMIUM SENDER
    # ======================================================================
    async def premium_sender(self, chat_id, uid, mid=None):
        self.wait[uid] = ("ub", None)
        text = ("%s <b>PREMIUM SENDER</b>\n%s\n<blockquote>Format:\n"
                "<code>uid|message</code>\n\nMessage accepts HTML and premium "
                "emoji. Delivered straight to that user.</blockquote>") % (
            self.pe("star", "\u2b50"), self.RULE)
        rows = [[self.B("Cancel", "adm", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  VAULT
    # ======================================================================
    async def vault(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM vps ORDER BY id DESC LIMIT 6", fetch=True)
        rows = []
        for r in recs:
            rows.append([
                self.B("%s \u00b7 %s" % (_cut(r["host"], 16), r["user"] or "root"),
                       "noop", icon="lock"),
                self.B("Copy", copy="ssh %s@%s -p %s  # %s" % (
                    r["user"] or "root", r["host"], r["port"] or "22",
                    r["pass"] or ""), icon="key2"),
            ])
        if not recs:
            rows.append([self.B("Vault empty", "noop", icon="lock")])
        rows.append([self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>VPS VAULT</b>\n%s\n<blockquote>Every credential in one "
                "place. Tap <b>Copy</b> for a ready SSH line.</blockquote>") % (
            self.pe("lock", "\U0001f512"), self.RULE)
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  SOURCE STORE
    # ======================================================================
    async def source(self, chat_id, uid, mid=None):
        pend = self.q("SELECT * FROM orders WHERE status='pending' ORDER BY id DESC",
                      fetch=True)
        sold = self.q("SELECT COUNT(*) c FROM orders WHERE status='paid'",
                      fetch=True)[0]["c"]
        rows = []
        for r in pend[:6]:
            rows.append([
                self.B("#%d \u00b7 %s \u00b7 %s\u2b50" % (r["id"], r["uid"],
                                                          _fmt(r["amount"])),
                       "noop", icon="yellow"),
                self.B("OK", "adm:srcok:%d" % r["id"], icon="check", tone="success"),
                self.B("No", "adm:srcno:%d" % r["id"], icon="cross", tone="danger"),
            ])
        rows.append([self.B("Set Fixed Price", "adm:set:src_price",
                            icon="money", tone="success"),
                     self.B("Set Min", "adm:set:src_min", icon="moneyout")])
        rows.append([self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>%s \u2014 SOURCE STORE</b>\n%s\n<blockquote>fixed price  <b>%s\u2b50</b>\n"
                "minimum      <b>%s\u2b50</b>\nsold         <b>%d</b>\n"
                "pending      <b>%d</b></blockquote>") % (
            self.pe("key2", "\U0001f510"), BRAND_NAME, self.RULE, self.st("src_price"),
            self.st("src_min"), sold, len(pend))
        return await self.show(chat_id, mid, text, rows)

    async def src_approve(self, chat_id, uid, oid, mid=None):
        rec = self.q("SELECT * FROM orders WHERE id=?", (oid,), fetch=True)
        if not rec:
            return await self.source(chat_id, uid, mid)
        o = rec[0]
        # Never hand over the live app.py: it carries the owner's token and the
        # buyer paid for the whole bundle, not one file.  Pack the sanitised
        # source first, and fall back to the bot's own delivery routine.
        zipper = self.c.get("build_source_zip")
        deliver = self.c.get("deliver_source")
        res = {}
        status = "approved"
        if callable(zipper):
            path = ""
            try:
                path = zipper()
                res = await self.send_doc(
                    o["uid"], path,
                    "%s <b>%s \u2014 SOURCE</b>\n<blockquote>Order #%d approved.\n"
                    "Inside: <code>app.py</code>, <code>admin_ext.py</code>, "
                    "<code>otp_ext.py</code>, the mini app and the run guide. "
                    "Token stripped.\nOwner: %s (%s)</blockquote>" % (
                        self.pe("gem", "\U0001f48e"), BRAND_NAME.upper(), oid,
                        BRAND_OWNER, BRAND_OWNER_USER))
            except Exception as exc:
                res = {"ok": False, "description": str(exc)}
            finally:
                if path:
                    try:
                        os.remove(path)
                    except Exception:
                        pass
            status = "paid" if res.get("ok") else "approved"
        elif callable(deliver):
            # that path books its own paid order row, so this one stays as
            # "approved" to keep the sales counter honest
            try:
                res = await deliver(o["uid"], o["uid"], int(_num(o["amount"])))
            except Exception as exc:
                res = {"ok": False, "description": str(exc)}
        else:
            res = {"ok": False, "description": "source packer unavailable"}
        self.q("UPDATE orders SET status=?, paid_at=? WHERE id=?",
               (status, _now(), oid))
        self.logact(uid, "src_approve", "%s -> %s" % (oid, status))
        await self.b.send(chat_id, "%s <b>ORDER #%d</b>\n<blockquote>%s</blockquote>" % (
            self.pe("check", "\u2705"), oid,
            "delivered" if res.get("ok") else E(str(res.get("description"))[:150])),
            [[self.B("Store", "adm:src", icon="key2"), self.B("Admin", "adm", icon="gear")]])
        return await self.source(chat_id, uid, mid)

    # ======================================================================
    #  PROVIDER KEYS
    # ======================================================================
    async def provider_keys(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM provider_keys ORDER BY id DESC LIMIT 8",
                      fetch=True)
        rows = []
        for r in recs:
            tag = {"live": "green", "dead": "red", "full": "yellow",
                   "unknown": "dir"}.get(r["state"], "dir")
            rows.append([
                self.B("%s \u00b7 %s" % (r["provider"], _cut(r["key"], 12)),
                       "noop", icon=tag),
                self.B("Del", "adm:keydel:%d" % r["id"], icon="cross", tone="danger"),
            ])
        rows.append([self.B("Health Check All", "adm:keycheck",
                            icon="sync", tone="success"),
                     self.B("Add One Key", "adm:keyadd", icon="plug")])
        rows.append([self.B("Bulk Import", "adm:keybulk", icon="folder", tone="success"),
                     self.B("Admin", "adm", icon="gear")])
        total = self.q("SELECT COUNT(*) c FROM provider_keys", fetch=True)[0]["c"]
        live = self.q("SELECT COUNT(*) c FROM provider_keys WHERE state='live'",
                      fetch=True)[0]["c"]
        text = ("%s <b>PROVIDER KEYS</b>\n%s\n<blockquote>pool <b>%d</b>\n"
                "live <b>%d</b></blockquote>") % (
            self.pe("plug", "\U0001f50c"), self.RULE, total, live)
        return await self.show(chat_id, mid, text, rows)

    async def key_check(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM provider_keys", fetch=True)
        live = dead = 0
        for r in recs:
            state = "dead"
            k = r["key"] or ""
            if len(k) >= 20 and re.match(r"^[A-Za-z0-9_\-\.]+$", k):
                state = "live"
                live += 1
            else:
                dead += 1
            self.q("UPDATE provider_keys SET state=?, checked=? WHERE id=?",
                   (state, _now(), r["id"]))
        text = ("%s <b>HEALTH CHECK</b>\n%s\n<blockquote>checked <b>%d</b>\n"
                "live    <b>%d</b>\ndead    <b>%d</b>\n\n<i>Format check only \u2014 "
                "a key that passes still needs a real provider call before it "
                "creates anything.</i></blockquote>") % (
            self.pe("sync", "\U0001f504"), self.RULE, len(recs), live, dead)
        rows = [[self.B("Keys", "adm:keys", icon="plug"), self.B("Admin", "adm", icon="gear")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  CLEANUP
    # ======================================================================
    async def clean(self, chat_id, uid, mid=None):
        nodes = self.c["load_nodes"]()
        cache = self.c["_cache"]["nodes"] or {}
        dead = [n for n in nodes if not cache.get(n)]
        text = ("%s <b>CLEANUP</b>\n%s\n<blockquote>nodes total <b>%d</b>\n"
                "no devices  <b>%d</b>\n\nRemoving dead nodes keeps the scan "
                "cycle fast.</blockquote>") % (
            self.pe("dead", "\U0001f480"), self.RULE, len(nodes), len(dead))
        rows = [[self.B("Remove %d Dead" % len(dead), "adm:cleandead",
                        icon="cross", tone="danger")],
                [self.B("Admin", "adm", icon="gear")]]
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  STAFF
    # ======================================================================
    async def staff(self, chat_id, uid, mid=None):
        if not self.is_owner(uid):
            return None
        recs = self.q("SELECT * FROM staff ORDER BY added DESC", fetch=True)
        owners = self.q("SELECT uid FROM staff WHERE lower(role) IN "
                        "('owner','full','super','root')", fetch=True)
        rows = []
        for r in recs:
            role = str(r["role"] or "admin").lower()
            full = role in ("owner", "full", "super", "root")
            rows.append([
                self.B("%s \u00b7 %s" % (r["uid"], "FULL" if full else "LIMITED"),
                       "noop", icon="crown" if full else "person"),
                self.B("Make Limited" if full else "Make Full",
                       "adm:staffrole:%d" % r["uid"],
                       icon="person" if full else "crown",
                       tone="danger" if full else "success"),
                self.B("Del", "adm:staffdel:%d" % r["uid"],
                       icon="cross", tone="danger"),
            ])
        rows.append([self.B("Add Full Admin", "adm:staffadd:owner",
                            icon="king", tone="success"),
                     self.B("Add Limited", "adm:staffadd:admin", icon="person")])
        rows.append([self.B("Admin", "adm", icon="gear")])
        owner_ids = list(self.c.get("OWNER_IDS") or (self.c["OWNER_ID"],))
        owner_list = ", ".join("<code>%s</code>" % o for o in owner_ids)
        limited = max(0, len(recs) - len(owners))
        text = ("%s <b>%s \u2014 ADMINS</b>\n%s\n<blockquote>hard-coded owners "
                "<b>%d</b>: %s\nfull admins <b>%d</b>\nlimited staff <b>%d</b>"
                "\n\n<b>FULL</b> = owner power: admins, source store, built-in "
                "VPS, everything.\n<b>LIMITED</b> = console only.</blockquote>") % (
            self.pe("crown", "\U0001f451"), BRAND_NAME.upper(), self.RULE, len(owner_ids),
            owner_list or "\u2014", len(owners), limited)
        return await self.show(chat_id, mid, text, rows)

    # ======================================================================
    #  GIVEAWAY
    # ======================================================================
    async def giveaway(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM giveaway ORDER BY id DESC LIMIT 6", fetch=True)
        rows = []
        for r in recs:
            joins = self.q("SELECT COUNT(*) c FROM gv_join WHERE gid=?",
                           (r["id"],), fetch=True)[0]["c"]
            if r["status"] == "open":
                rows.append([
                    self.B("%s \u00b7 %d joined" % (_cut(r["title"], 14), joins),
                           "noop", icon="gift"),
                    self.B("Pick", "adm:gvpick:%d" % r["id"], icon="crown",
                           tone="success"),
                ])
            else:
                rows.append([self.B("%s \u00b7 won %s" % (
                    _cut(r["title"], 12), r["winner"]), "noop", icon="check")])
        rows.append([self.B("New Giveaway", "adm:gvnew", icon="gift", tone="success")])
        rows.append([self.B("Admin", "adm", icon="gear")])
        text = ("%s <b>%s \u2014 GIVEAWAY ENGINE</b>\n%s\n<blockquote>A giveaway post goes "
                "out with a Join button. Every tap is recorded, the winner is "
                "picked at random and the code is DM'd.</blockquote>") % (
            self.pe("gift", "\U0001f381"), BRAND_NAME, self.RULE)
        return await self.show(chat_id, mid, text, rows)

    async def gv_new(self, chat_id, uid, mid=None):
        self.wait[uid] = ("gv_new", None)
        text = ("%s <b>NEW GIVEAWAY</b>\n%s\n<blockquote>Format:\n"
                "<code>title|points</code>\n\ne.g. <code>Weekend drop|5</code>"
                "</blockquote>") % (self.pe("gift", "\U0001f381"), self.RULE)
        rows = [[self.B("Cancel", "adm:giveaway", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    async def gv_post(self, chat_id, uid, title, points):
        gid = self.q("INSERT INTO giveaway(title,prize,status,created) VALUES(?,?,?,?)",
                     (title, points, "open", _now()))
        text = ("%s <b>%s \u2014 GIVEAWAY \u2014 %s</b>\n%s\n<blockquote>Prize  <b>%s point</b>\n"
                "Tap <b>Join</b> to enter. One entry per account.</blockquote>") % (
            self.pe("gift", "\U0001f381"), BRAND_NAME, E(title), self.RULE, _fmt(points))
        rows = [[self.B("Join Giveaway", "gv:join:%d" % gid, icon="gift",
                        tone="success")]]
        await self.b.send(chat_id, text, rows)
        return await self.giveaway(chat_id, uid, None)

    async def gv_pick(self, chat_id, uid, gid, mid=None):
        joins = self.q("SELECT uid FROM gv_join WHERE gid=?", (gid,), fetch=True)
        if not joins:
            await self.b.send(chat_id, "%s <b>NO ENTRIES</b>" % self.pe("alert", "\u2757"),
                              [[self.B("Giveaway", "adm:giveaway", icon="gift")]])
            return
        winner = random.choice(joins)["uid"]
        prize = _num(self.q("SELECT prize FROM giveaway WHERE id=?",
                            (gid,), fetch=True)[0]["prize"])
        code = _code("GV")
        self.q("INSERT INTO redeem(code,points,note,created) VALUES(?,?,?,?)",
               (code, prize, "giveaway %d" % gid, _now()))
        self.q("UPDATE giveaway SET status='done', winner=? WHERE id=?", (winner, gid))
        await self.b.send(winner,
                          "%s <b>%s \u2014 YOU WON</b>\n%s\n<blockquote>Code  <code>%s</code>\n"
                          "Worth <b>%s point</b>\nRedeem it from the main menu."
                          "</blockquote>" % (self.pe("crown", "\U0001f451"), BRAND_NAME,
                                             self.RULE, code, _fmt(prize)),
                          [[self.B("Copy Code", copy=code, icon="key2")]])
        await self.b.send(chat_id, "%s <b>WINNER PICKED</b>\n<blockquote>uid  "
                                   "<code>%s</code>\ncode <code>%s</code></blockquote>" % (
            self.pe("check", "\u2705"), winner, code),
            [[self.B("Giveaway", "adm:giveaway", icon="gift")]])
        return await self.giveaway(chat_id, uid, mid)

    # ======================================================================
    #  USER SIDE
    # ======================================================================
    async def user_points(self, chat_id, uid, mid=None):
        bal = self.bal(uid)
        rank = self.q("SELECT COUNT(*) c FROM points WHERE bal>?",
                      (bal,), fetch=True)[0]["c"] + 1
        text = ("%s <b>%s \u2014 MY POINTS</b>\n%s\n<blockquote>balance <b>%s</b>\n"
                "rank    <b>#%d</b>\n\nEarn: invite a friend (+%s), daily bonus "
                "(+%s), redeem a code.</blockquote>") % (
            self.pe("money", "\U0001f4b0"), BRAND_NAME, self.RULE, _fmt(bal), rank,
            self.st("ref_points"), self.st("daily_bonus"))
        rows = [[self.B("Redeem Code", "u:redeem", icon="key", tone="success"),
                 self.B("Daily Bonus", "u:bonus", icon="giftbox")],
                [self.B("Payout", "u:payout", icon="moneyout"),
                 self.B("Leaderboard", "u:lb", icon="crown")],
                [self.B("Home", "home", icon="king")]]
        return await self.show(chat_id, mid, text, rows)

    async def user_redeem(self, chat_id, uid, mid=None):
        self.wait[uid] = ("u_redeem", None)
        text = ("%s <b>REDEEM CODE</b>\n%s\n<blockquote>Send your code \u2014 "
                "e.g. <code>PX-AB12CD34</code></blockquote>") % (
            self.pe("key", "\U0001f511"), self.RULE)
        rows = [[self.B("Cancel", "u:points", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    async def user_bonus(self, chat_id, uid, mid=None):
        last = _num(self.st("bonus_%d" % uid, "0"))
        if time.time() - last < 86400:
            left = int(86400 - (time.time() - last))
            await self.b.send(chat_id, "%s <b>ALREADY CLAIMED</b>\n<blockquote>"
                                       "Next bonus in <b>%dh %dm</b>.</blockquote>" % (
                self.pe("clock", "\U0001f550"), left // 3600, (left % 3600) // 60),
                [[self.B("Points", "u:points", icon="money")]])
            return
        amt = _num(self.st("daily_bonus", "1"))
        self.add_bal(uid, amt)
        self.set_st("bonus_%d" % uid, str(int(time.time())))
        await self.b.send(chat_id, "%s <b>DAILY BONUS</b>\n<blockquote>+%s point\n"
                                   "balance <b>%s</b></blockquote>" % (
            self.pe("gift", "\U0001f381"), _fmt(amt), _fmt(self.bal(uid))),
            [[self.B("Points", "u:points", icon="money")]])

    async def user_lb(self, chat_id, uid, mid=None):
        top = self.q("SELECT uid, bal FROM points ORDER BY bal DESC LIMIT 10",
                     fetch=True)
        lines = []
        for i, r in enumerate(top):
            mark = "\u2190 you" if r["uid"] == uid else ""
            lines.append("%d. <code>%s</code> \u2014 <b>%s</b> %s" % (
                i + 1, r["uid"], _fmt(r["bal"]), mark))
        text = ("%s <b>%s \u2014 LEADERBOARD</b>\n%s\n<blockquote>%s</blockquote>") % (
            self.pe("crown", "\U0001f451"), BRAND_NAME, self.RULE,
            "\n".join(lines) or "No points yet.")
        rows = [[self.B("Points", "u:points", icon="money"),
                 self.B("Home", "home", icon="king")]]
        return await self.show(chat_id, mid, text, rows)

    async def user_myvps(self, chat_id, uid, mid=None):
        recs = self.q("SELECT * FROM vps WHERE assigned_to=? ORDER BY id DESC",
                      (uid,), fetch=True)
        rows = []
        for r in recs:
            rows.append([self.B("%s:%s" % (_cut(r["host"], 20), r["port"]),
                                "noop", icon="dir"),
                         self.B("Copy", copy="ssh %s@%s -p %s" % (
                             r["user"] or "root", r["host"], r["port"] or "22"),
                             icon="key2")])
        rows.append([self.B("Get VPS (%s pts)" % self.st("points_per_vps"),
                            "u:buyvps", icon="robot", tone="success")])
        rows.append([self.B("Points", "u:points", icon="money"),
                     self.B("Home", "home", icon="king")])
        text = ("%s <b>%s \u2014 MY VPS</b>\n%s\n<blockquote>you own <b>%d</b> / %s</blockquote>") % (
            self.pe("robot", "\U0001f916"), BRAND_NAME, self.RULE, len(recs),
            self.st("max_vps_per_user"))
        return await self.show(chat_id, mid, text, rows)

    async def user_buyvps(self, chat_id, uid, mid=None):
        limit = int(_num(self.st("max_vps_per_user", "1")))
        have = self.q("SELECT COUNT(*) c FROM vps WHERE assigned_to=?",
                      (uid,), fetch=True)[0]["c"]
        price = _num(self.st("points_per_vps", "5"))
        if have >= limit:
            await self.b.send(chat_id, "%s <b>LIMIT REACHED</b>\n<blockquote>"
                                       "You already hold <b>%d</b> VPS.</blockquote>" % (
                self.pe("alert", "\u2757"), have),
                [[self.B("My VPS", "u:myvps", icon="robot")]])
            return
        if self.bal(uid) < price:
            await self.b.send(chat_id, "%s <b>NOT ENOUGH POINTS</b>\n<blockquote>"
                                       "Need <b>%s</b>, you have <b>%s</b>.</blockquote>" % (
                self.pe("alert", "\u2757"), _fmt(price), _fmt(self.bal(uid))),
                [[self.B("Points", "u:points", icon="money")]])
            return
        rec = self.q("SELECT * FROM vps WHERE assigned_to=0 ORDER BY id LIMIT 1",
                     fetch=True)
        if not rec:
            await self.b.send(chat_id, "%s <b>OUT OF STOCK</b>\n<blockquote>"
                                       "No free VPS right now.</blockquote>" % (
                self.pe("alert", "\u2757"),),
                [[self.B("My VPS", "u:myvps", icon="robot")]])
            return
        v = rec[0]
        self.q("UPDATE vps SET assigned_to=?, assigned_at=?, status='active' WHERE id=?",
               (uid, _now(), v["id"]))
        self.add_bal(uid, -price)
        await self.b.send(chat_id,
                          "%s <b>%s \u2014 VPS DELIVERED</b>\n%s\n<blockquote>host <code>%s</code>\n"
                          "port <code>%s</code>\nuser <code>%s</code>\n"
                          "pass <code>%s</code>\n\npoints left <b>%s</b></blockquote>" % (
                              self.pe("rocket", "\U0001f680"), BRAND_NAME, self.RULE,
                              E(v["host"]), E(v["port"] or "22"),
                              E(v["user"] or "root"), E(v["pass"] or "-"),
                              _fmt(self.bal(uid))),
                          [[self.B("Copy SSH", copy="ssh %s@%s -p %s" % (
                              v["user"] or "root", v["host"], v["port"] or "22"),
                              icon="key2")],
                           [self.B("My VPS", "u:myvps", icon="robot")]])
        self.logact(uid, "buy_vps", v["host"])

    async def user_payout(self, chat_id, uid, mid=None):
        self.wait[uid] = ("u_payout", None)
        text = ("%s <b>PAYOUT REQUEST</b>\n%s\n<blockquote>Format:\n"
                "<code>points|method|address</code>\n\nMinimum <b>%s</b> points."
                "</blockquote>") % (self.pe("moneyout", "\U0001f4b8"), self.RULE,
                                    self.st("payout_min"))
        rows = [[self.B("Cancel", "u:points", icon="cross", tone="danger")]]
        return await self.show(chat_id, mid, text, rows)

    async def user_support(self, chat_id, uid, mid=None):
        text = ("%s <b>%s \u2014 SUPPORT</b>\n%s\n<blockquote>Owner    <b>%s</b>\n"
                "Contact  <b>%s</b>\nBuy      <b>%s</b>\n\nSend your user id with every message: "
                "<code>%d</code></blockquote>") % (
            self.pe("chat", "\U0001f4ac"), BRAND_NAME, self.RULE, BRAND_OWNER,
            E(self.st("support")), E(self.st("buy_contact")), uid)
        rows = [[self.B("Copy My ID", copy=str(uid), icon="key2")],
                [self.B("Home", "home", icon="king")]]
        return await self.show(chat_id, mid, text, rows)

    async def user_source(self, chat_id, uid, mid=None):
        price = int(_num(self.st("src_price", "800")))
        low = int(_num(self.st("src_min", "300")))
        text = ("%s <b>%s \u2014 SOURCE CODE</b>\n%s\n<blockquote>Full price  <b>%s\u2b50</b>\n"
                "Custom from <b>%s\u2b50</b>\n\n"
                "Pay with Telegram Stars \u2014 the file is delivered the second "
                "the payment clears, no waiting for approval.\n\n"
                "Inside: <code>app.py</code>, <code>admin_ext.py</code>, "
                "<code>otp_ext.py</code>, the mini app and the run guide. "
                "Your token is stripped.</blockquote>") % (
            self.pe("gem", "\U0001f48e"), BRAND_NAME, self.RULE, _fmt(price), _fmt(low))
        rows = [[self.B("Buy Now \u2014 %s Stars" % _fmt(price),
                        "u:src:%d" % price, icon="gem")],
                [self.B("Custom Amount", "u:src:custom", icon="money")],
                [self.B("Home", "home", icon="king")]]
        return await self.show(chat_id, mid, text, rows)

    async def buy_source(self, chat_id, uid, stars, mid=None):
        """Fire a Telegram Stars invoice on the spot. Payment == delivery."""
        stars = int(stars or 0)
        low = int(_num(self.st("src_min", "300")))
        price = int(_num(self.st("src_price", "800")))
        if stars <= 0:
            stars = price
        if stars < low:
            return await self.show(
                chat_id, mid,
                "%s <b>TOO LOW</b>\n<blockquote>Minimum <b>%s Stars</b>."
                "</blockquote>" % (self.pe("alert", "\u2757"), _fmt(low)),
                [[self.B("Try Again", "u:src", icon="sync")]])
        payload = "src:%d:%d" % (int(uid), stars)
        inv = self.c.get("invoice")
        if not callable(inv):
            return await self.show(
                chat_id, mid,
                "%s <b>PAYMENTS OFF</b>\n<blockquote>Invoice engine not "
                "wired.</blockquote>" % self.pe("alert", "\u2757"),
                [[self.B("Home", "home", icon="king")]])
        res = await inv(chat_id, uid, stars, "%s Source Code" % BRAND_NAME,
                        "Complete bot source: app.py, admin_ext.py, otp_ext.py, "
                        "the mini app and the run guide. Token stripped, ready "
                        "to deploy. Delivered instantly after payment.",
                        payload)
        if not res.get("ok"):
            return await self.show(
                chat_id, mid,
                "%s <b>INVOICE FAILED</b>\n<blockquote>%s</blockquote>" % (
                    self.pe("alert", "\u2757"),
                    E(str(res.get("description"))[:200])),
                [[self.B("Retry", "u:src", icon="sync")]])
        self.logact(uid, "src_invoice", "%s stars" % stars)
        return await self.show(
            chat_id, mid,
            "%s <b>INVOICE SENT</b>\n%s\n<blockquote>amount <b>%s Stars</b>\n\n"
            "Tap <b>Pay</b> on the invoice above. The moment Telegram confirms "
            "the payment the source zip lands in this chat \u2014 automatically."
            "</blockquote>" % (self.pe("gem", "\U0001f48e"), self.RULE, _fmt(stars)),
            [[self.B("Home", "home", icon="king")]])

    # ======================================================================
    #  DISPATCH
    # ======================================================================
    async def dispatch(self, data, chat_id, uid, mid, qid=None) -> bool:
        """Entry point.  One broken screen must not kill the console, so any
        unexpected error is logged and answered instead of bubbling up."""
        try:
            return await self._dispatch(data, chat_id, uid, mid, qid)
        except Exception as exc:
            self.logact(uid, "dispatch_error",
                        "%s: %s" % (str(data)[:40], str(exc)[:120]))
            try:
                if qid:
                    await self.b.answer(qid, "Something went wrong \u2014 try again",
                                        alert=True)
            except Exception:
                pass
            return True

    async def _dispatch(self, data, chat_id, uid, mid, qid=None) -> bool:
        # ---------- user side (no admin gate)
        if data.startswith("u:"):
            if data == "u:points":
                await self.user_points(chat_id, uid, mid)
            elif data == "u:redeem":
                await self.user_redeem(chat_id, uid, mid)
            elif data == "u:bonus":
                await self.user_bonus(chat_id, uid, mid)
            elif data == "u:lb":
                await self.user_lb(chat_id, uid, mid)
            elif data == "u:payout":
                await self.user_payout(chat_id, uid, mid)
            elif data == "u:support":
                await self.user_support(chat_id, uid, mid)
            elif data == "u:src":
                await self.user_source(chat_id, uid, mid)
            elif data.startswith("u:src:"):
                amt = data[6:]
                if amt == "custom":
                    self.wait[uid] = ("u_src_custom", None)
                    await self.show(chat_id, mid,
                                    "%s <b>CUSTOM AMOUNT</b>\n<blockquote>Send the "
                                    "star amount (min %s\u2b50).</blockquote>" % (
                                        self.pe("money", "\U0001f4b0"),
                                        self.st("src_min")),
                                    [[self.B("Cancel", "u:src", icon="cross")]])
                else:
                    await self.buy_source(chat_id, uid, _num(amt), mid)
            else:
                return await self.otp.dispatch(data, chat_id, uid, mid, qid)
            return True

        if data.startswith("gv:"):
            parts = data.split(":")
            if len(parts) == 3 and parts[1] == "join":
                gid = int(parts[2] or 0)
                rec = self.q("SELECT * FROM giveaway WHERE id=?", (gid,), fetch=True)
                if not rec or rec[0]["status"] != "open":
                    if qid:
                        await self.b.answer(qid, "Giveaway closed", alert=True)
                    return True
                self.q("INSERT OR IGNORE INTO gv_join(gid,uid) VALUES(?,?)", (gid, uid))
                n = self.q("SELECT COUNT(*) c FROM gv_join WHERE gid=?",
                           (gid,), fetch=True)[0]["c"]
                if qid:
                    await self.b.answer(qid, "Joined \u2014 %d entries" % n)
            return True

        # ---------- back to the bot's user home
        if data in ("menu", "home"):
            return await self.b.home(chat_id, uid, "", mid)

        # ---------- admin gate
        if not self.is_admin(uid):
            if qid:
                await self.b.answer(qid, "Not an admin", alert=True)
            return True

        # ---------- OTP-native suite
        if await self.otp.dispatch(data, chat_id, uid, mid, qid):
            return True

        p = data.split(":")

        # owner-only surfaces: a limited admin may run the console, but not
        # hand out roles, approve paid source orders or mint built-in rows
        if not self.is_owner(uid) and data.startswith(("adm:staff", "adm:src",
                                                       "adm:bi")):
            if qid:
                await self.b.answer(qid, "Owner only", alert=True)
            return True

        if data == "adm":
            await self.home(chat_id, uid, mid)
        elif data == "adm:core":
            await self.core(chat_id, uid, mid)
        elif data == "adm:ui":
            await self.ui_mode(chat_id, uid, mid)
        elif data == "adm:add":
            await self.add_vps(chat_id, uid, mid)
        elif data.startswith("adm:stockdel:"):
            self.q("DELETE FROM vps WHERE id=?", (int(p[2]),))
            await self.stock(chat_id, uid, 0, mid)
        elif data.startswith("adm:stock:"):
            await self.stock(chat_id, uid, int(p[2] or 0), mid)
        elif data == "adm:stock":
            await self.stock(chat_id, uid, 0, mid)
        elif data == "adm:auto":
            await self.auto_add(chat_id, uid, mid)
        elif data == "adm:bi":
            await self.builtin(chat_id, uid, mid)
        elif data == "adm:bi:new":
            await self.builtin_new(chat_id, uid, mid)
        elif data == "adm:users":
            await self.users(chat_id, uid, 0, mid)
        elif data.startswith("adm:users:"):
            await self.users(chat_id, uid, int(p[2] or 0), mid)
        elif data == "adm:ufind":
            self.wait[uid] = ("ufind", None)
            await self.show(chat_id, mid,
                            "%s <b>FIND USER</b>\n<blockquote>Send the numeric "
                            "Telegram id.</blockquote>" % self.pe("look", "\U0001f50d"),
                            [[self.B("Cancel", "adm:users:0", icon="cross",
                                     tone="danger")]])
        elif data.startswith("adm:u:"):
            await self.user_card(chat_id, uid, int(p[2]), mid)
        elif data.startswith("adm:ub:"):
            t = int(p[2])
            self.set_ban(t, not self.banned(t))
            await self.user_card(chat_id, uid, t, mid)
        elif data.startswith("adm:ureset:"):
            t = int(p[2])
            self.c["reset_user"](t)
            await self.user_card(chat_id, uid, t, mid)
        elif data.startswith("adm:up:"):
            t, delta = int(p[2]), _num(p[3])
            self.add_bal(t, delta)
            await self.user_card(chat_id, uid, t, mid)
        elif data.startswith("adm:uext:"):
            t = int(p[2])
            self.c["extend_user"](t, 60)
            await self.user_card(chat_id, uid, t, mid)
        elif data.startswith("adm:ukey:"):
            t = int(p[2])
            rec = self.c["make_custom_key"](self.c["FREE_HOURS"], note="admin %d" % t,
                                            bound_uid=t)
            await self.b.send(chat_id, "%s <b>NEW KEY FOR %d</b>\n<blockquote>"
                                       "<code>%s</code></blockquote>" % (
                self.pe("key", "\U0001f511"), t, rec["key"]),
                [[self.B("Copy Key", copy=rec["key"], icon="key2")],
                 [self.B("Back", "adm:u:%d" % t, icon="top")]])
        elif data.startswith("adm:umsg:"):
            t = int(p[2])
            self.wait[uid] = ("umsg", t)
            await self.show(chat_id, mid,
                            "%s <b>MESSAGE %d</b>\n<blockquote>Send the text."
                            "</blockquote>" % (self.pe("chat", "\U0001f4ac"), t),
                            [[self.B("Cancel", "adm:u:%d" % t, icon="cross",
                                     tone="danger")]])
        elif data == "adm:points":
            await self.points_menu(chat_id, uid, mid)
        elif data.startswith("adm:set:"):
            await self.ask_set(chat_id, uid, p[2], mid)
        elif data == "adm:ch":
            await self.channels(chat_id, uid, mid)
        elif data == "adm:chadd":
            self.wait[uid] = ("chadd", None)
            await self.show(chat_id, mid,
                            "%s <b>ADD CHANNEL</b>\n<blockquote>Send "
                            "<code>@username</code> or <code>-100...</code> id."
                            "</blockquote>" % self.pe("link", "\U0001f517"),
                            [[self.B("Cancel", "adm:ch", icon="cross", tone="danger")]])
        elif data.startswith("adm:chdel:"):
            self.q("DELETE FROM channels WHERE cid=?", (p[2],))
            await self.channels(chat_id, uid, mid)
        elif data == "adm:redeem":
            await self.redeem_new(chat_id, uid, mid)
        elif data == "adm:codes":
            await self.codes(chat_id, uid, 0, mid)
        elif data.startswith("adm:codes:"):
            await self.codes(chat_id, uid, int(p[2] or 0), mid)
        elif data.startswith("adm:codedel:"):
            self.q("DELETE FROM redeem WHERE code=?", (p[2],))
            await self.codes(chat_id, uid, 0, mid)
        elif data == "adm:payout":
            await self.payout(chat_id, uid, mid)
        elif data.startswith("adm:payok:"):
            rec = self.q("SELECT * FROM payouts WHERE id=?", (int(p[2]),), fetch=True)
            if rec:
                r = rec[0]
                self.q("UPDATE payouts SET status='paid' WHERE id=?", (r["id"],))
                self.add_bal(r["uid"], -_num(r["points"]))
                await self.b.send(r["uid"],
                                  "%s <b>%s \u2014 PAYOUT PAID</b>\n<blockquote>%s points "
                                  "sent via %s.</blockquote>" % (
                                      self.pe("check", "\u2705"), BRAND_NAME,
                                      _fmt(r["points"]), E(r["method"] or "-")),
                                  [[self.B("Home", "home", icon="king")]])
            await self.payout(chat_id, uid, mid)
        elif data.startswith("adm:payno:"):
            self.q("UPDATE payouts SET status='rejected' WHERE id=?", (int(p[2]),))
            await self.payout(chat_id, uid, mid)
        elif data == "adm:delvps":
            await self.manage_vps(chat_id, uid, 0, mid)
        elif data.startswith("adm:delvps:"):
            await self.manage_vps(chat_id, uid, int(p[2] or 0), mid)
        elif data.startswith("adm:vpsfree:"):
            self.q("UPDATE vps SET assigned_to=0, status='free', assigned_at=NULL "
                   "WHERE id=?", (int(p[2]),))
            await self.manage_vps(chat_id, uid, 0, mid)
        elif data == "adm:stats":
            await self.stats(chat_id, uid, mid)
        elif data == "adm:backup":
            await self.backup(chat_id, uid, mid)
        elif data == "adm:bk:now":
            await self.backup_now(chat_id, uid, mid)
        elif data == "adm:bk:send":
            await self.backup_owners(chat_id, uid, mid)
        elif data.startswith("adm:bk:h:"):
            try:
                hours = max(0.25, float(p[3] or 3))
            except (IndexError, ValueError):
                hours = 3.0
            self.c["backup_cfg_set"](hours=hours)
            self.logact(uid, "backup_interval", _fmt(hours))
            await self.backup(chat_id, uid, mid)
        elif data == "adm:bk:auto":
            cfg = self.c["backup_cfg"]()
            self.c["backup_cfg_set"](enabled=not bool(cfg.get("enabled", True)))
            await self.backup(chat_id, uid, mid)
        elif data == "adm:free":
            await self.free(chat_id, uid, mid)
        elif data == "adm:free:new":
            await self.free_new(chat_id, uid, mid)
        elif data.startswith("adm:free:del:"):
            self.q("DELETE FROM free_methods WHERE id=?", (int(p[3]),))
            await self.free(chat_id, uid, mid)
        elif data.startswith("adm:free:test:"):
            rec = self.q("SELECT * FROM free_methods WHERE id=?",
                         (int(p[3]),), fetch=True)
            name = rec[0]["name"] if rec else "?"
            await self.b.send(chat_id, "%s <b>METHOD OK</b>\n<blockquote>%s is "
                                       "registered and enabled.</blockquote>" % (
                self.pe("check", "\u2705"), E(name)),
                [[self.B("Free Methods", "adm:free", icon="free")]])
        elif data == "adm:ub":
            await self.premium_sender(chat_id, uid, mid)
        elif data == "adm:vault":
            await self.vault(chat_id, uid, mid)
        elif data == "adm:tw":
            await self.ui_mode(chat_id, uid, mid)
        elif data == "adm:src":
            await self.source(chat_id, uid, mid)
        elif data.startswith("adm:srcok:"):
            await self.src_approve(chat_id, uid, int(p[2]), mid)
        elif data.startswith("adm:srcno:"):
            self.q("UPDATE orders SET status='rejected' WHERE id=?", (int(p[2]),))
            await self.source(chat_id, uid, mid)
        elif data == "adm:keys":
            await self.provider_keys(chat_id, uid, mid)
        elif data == "adm:keycheck":
            await self.key_check(chat_id, uid, mid)
        elif data == "adm:keyadd":
            self.wait[uid] = ("keyadd", None)
            await self.show(chat_id, mid,
                            "%s <b>ADD PROVIDER KEY</b>\n<blockquote>Format:\n"
                            "<code>provider|key</code>\n\ne.g. "
                            "<code>daytona|dtn_xxxx</code></blockquote>" % (
                                self.pe("plug", "\U0001f50c"),),
                            [[self.B("Cancel", "adm:keys", icon="cross", tone="danger")]])
        elif data == "adm:keybulk":
            self.wait[uid] = ("keybulk", None)
            await self.show(chat_id, mid,
                            "%s <b>BULK IMPORT</b>\n<blockquote>Paste one key per "
                            "line, or <code>provider|key</code>.\n\nDuplicates are "
                            "skipped.</blockquote>" % self.pe("folder", "\U0001f4c1"),
                            [[self.B("Cancel", "adm:keys", icon="cross", tone="danger")]])
        elif data.startswith("adm:keydel:"):
            self.q("DELETE FROM provider_keys WHERE id=?", (int(p[2]),))
            await self.provider_keys(chat_id, uid, mid)
        elif data == "adm:clean":
            await self.clean(chat_id, uid, mid)
        elif data == "adm:cleandead":
            nodes = self.c["load_nodes"]()
            cache = self.c["_cache"]["nodes"] or {}
            dead = [n for n in nodes if not cache.get(n)]
            for n in dead:
                self.c["remove_node"](n)
            await self.b.send(chat_id, "%s <b>CLEANED</b>\n<blockquote>removed "
                                       "<b>%d</b> dead nodes</blockquote>" % (
                self.pe("check", "\u2705"), len(dead)),
                [[self.B("Admin", "adm", icon="gear")]])
        elif data == "adm:staff":
            await self.staff(chat_id, uid, mid)
        elif data == "adm:staffadd" or data.startswith("adm:staffadd:"):
            role = "admin"
            if data.startswith("adm:staffadd:"):
                role = data.split(":", 2)[2].strip().lower() or "admin"
            if role not in ("owner", "admin"):
                role = "admin"
            self.wait[uid] = ("staffadd", role)
            full = role == "owner"
            await self.show(chat_id, mid,
                            "%s <b>ADD %s</b>\n<blockquote>Send the numeric "
                            "Telegram id.\n\n%s</blockquote>" % (
                                self.pe("crown" if full else "person",
                                        "\U0001f451"),
                                "FULL ADMIN" if full else "LIMITED ADMIN",
                                "This id gets <b>owner power</b> \u2014 admins, "
                                "source store, built-in VPS, everything."
                                if full else
                                "This id can open the console but cannot touch "
                                "admins, source store or built-in VPS."),
                            [[self.B("Cancel", "adm:staff", icon="cross",
                                     tone="danger")]])
        elif data.startswith("adm:staffrole:"):
            try:
                target = int(p[2])
            except (IndexError, ValueError):
                target = 0
            if target:
                cur = self.q("SELECT role FROM staff WHERE uid=?", (target,),
                             fetch=True)
                cur_role = str((cur[0].get("role") if cur else "admin") or "admin").lower()
                new_role = "admin" if cur_role in ("owner", "full", "super", "root") else "owner"
                self.q("UPDATE staff SET role=? WHERE uid=?", (new_role, target))
            await self.staff(chat_id, uid, mid)
        elif data.startswith("adm:staffdel:"):
            self.q("DELETE FROM staff WHERE uid=?", (int(p[2]),))
            await self.staff(chat_id, uid, mid)
        elif data == "adm:giveaway":
            await self.giveaway(chat_id, uid, mid)
        elif data == "adm:gvnew":
            await self.gv_new(chat_id, uid, mid)
        elif data.startswith("adm:gvpick:"):
            await self.gv_pick(chat_id, uid, int(p[2]), mid)
        elif data == "adm:scan":
            if qid:
                await self.b.answer(qid, "Scanning\u2026")
            try:
                # refresh_cache() is a blocking network sweep: run it in a
                # worker thread, otherwise the whole bot stops answering for
                # the length of the scan.
                await asyncio.to_thread(self.c["refresh_cache"], True)
            except Exception as exc:
                self.logact(uid, "scan_error", str(exc)[:120])
            await self.home(chat_id, uid, mid)
        elif data == "adm:nodes:add":
            self.b.state[uid] = "add"
            await self.b.send(chat_id,
                              "%s <b>ADD PANELS</b>\n\n<blockquote>Send one or many "
                              "firebase urls.</blockquote>" % self.pe("folder", "\U0001f4c1"),
                              [[self.B("Cancel", "adm:core", icon="cross", tone="danger")]])
        elif data.startswith("adm:nodes:"):
            await self.b.admin_nodes(chat_id, uid, int(p[2] or 0), edit_id=mid)
        elif data.startswith("adm:del:"):
            i = int(p[2] or 0)
            nodes = self.c["load_nodes"]()
            if 0 <= i < len(nodes):
                self.c["remove_node"](nodes[i])
            await self.b.admin_nodes(chat_id, uid, 0, edit_id=mid)
        elif data == "adm:keynew":
            await self.b.admin_keys(chat_id, uid, edit_id=mid)
        elif data.startswith("adm:key:"):
            await self.b.admin_key_new(chat_id, uid, float(p[2] or self.c["FREE_HOURS"]),
                                       edit_id=mid)
        elif data == "adm:keylist":
            await self.b.admin_key_list(chat_id, uid, edit_id=mid)
        elif data.startswith("adm:rev:"):
            ok = self.c["revoke_key"](data[8:])
            await self.b.answer(qid, "Revoked" if ok else "Not found", alert=True)
            await self.b.admin_key_list(chat_id, uid, edit_id=mid)
        elif data == "adm:bc" or data.startswith("adm:bc"):
            try:
                return await self.otp.dispatch_bc(data, chat_id, uid, mid) or True
            except Exception as exc:
                self.logact(uid, "bc_error", str(exc)[:120])
                await self.b.send(
                    chat_id,
                    "%s <b>BROADCAST</b>\n\n<blockquote>Send the exact message "
                    "you want every user to get \u2014 it is copied as-is."
                    "</blockquote>" % self.pe("mega", "\U0001f4e3"),
                    [[self.B("Cancel", "adm", icon="cross", tone="danger")]])
                self.b.state[uid] = "bc"
        else:
            if qid:
                await self.b.answer(qid, "Unknown action")
        return True

    # ======================================================================
    #  TEXT INPUT
    # ======================================================================
    async def catch_media(self, uid, chat_id, msg) -> bool:
        """Broadcast media capture lives in the OTP suite."""
        try:
            return await self.otp.catch_media(uid, chat_id, msg)
        except Exception as exc:
            self.logact(uid, "media_error", str(exc)[:120])
            return False

    async def catch_text(self, uid, chat_id, text) -> bool:
        try:
            return await self._catch_text(uid, chat_id, text)
        except Exception as exc:
            self.logact(uid, "text_error", str(exc)[:160])
            return False

    async def _catch_text(self, uid, chat_id, text) -> bool:
        modes = getattr(otp_ext, "OTP_MODES", ())
        if uid in self.wait and self.wait[uid][0] in modes:
            return await self.otp.catch_text(uid, chat_id, text)
        if uid not in self.wait:
            return False
        mode, meta = self.wait[uid]
        low = (text or "").strip()
        if not low:
            return False

        if mode == "vps_add":
            self.wait.pop(uid, None)
            made = skip = 0
            for line in low.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                note = ""
                if "|" in line:
                    line, note = line.split("|", 1)
                parts = [x.strip() for x in line.split(":")]
                if len(parts) < 2:
                    skip += 1
                    continue
                host = parts[0]
                port = parts[1] or "22"
                user = parts[2] if len(parts) > 2 else "root"
                pw = ":".join(parts[3:]) if len(parts) > 3 else "-"
                self.q("INSERT INTO vps(host,port,user,pass,note,kind,created) "
                       "VALUES(?,?,?,?,?,?,?)",
                       (host, port, user, pw, note[:60], "stock", _now()))
                made += 1
            await self.b.send(chat_id,
                              "%s <b>VPS ADDED</b>\n%s\n<blockquote>added <b>%d</b>\n"
                              "skipped <b>%d</b>\nstock <b>%d</b></blockquote>" % (
                                  self.pe("check", "\u2705"), self.RULE, made, skip,
                                  self.q("SELECT COUNT(*) c FROM vps WHERE "
                                         "assigned_to=0", fetch=True)[0]["c"]),
                              [[self.B("Stock", "adm:stock", icon="dir"),
                                self.B("Admin", "adm", icon="gear")]])
            return True

        if mode == "set":
            self.wait.pop(uid, None)
            self.set_st(meta, low)
            self.logact(uid, "set", "%s=%s" % (meta, low))
            await self.b.send(chat_id, "%s <b>SAVED</b>\n<blockquote>%s = <b>%s</b>"
                                       "</blockquote>" % (
                self.pe("check", "\u2705"), meta.replace("_", " "), E(low)),
                [[self.B("Back", "adm:points" if meta in (
                    "ref_points", "daily_bonus", "points_per_vps",
                    "max_vps_per_user", "payout_min") else "adm", icon="top")]])
            return True

        if mode == "redeem":
            self.wait.pop(uid, None)
            pts = _num(low)
            if pts <= 0:
                await self.b.send(chat_id, "%s <b>BAD VALUE</b>" % self.pe("alert", "\u2757"),
                                  [[self.B("Retry", "adm:redeem", icon="sync")]])
                return True
            code = _code("PX")
            self.q("INSERT INTO redeem(code,points,note,created) VALUES(?,?,?,?)",
                   (code, pts, "admin", _now()))
            await self.b.send(chat_id,
                              "%s <b>CODE CREATED</b>\n%s\n<blockquote><code>%s</code>\n"
                              "worth <b>%s</b> points</blockquote>" % (
                                  self.pe("key", "\U0001f511"), self.RULE, code,
                                  _fmt(pts)),
                              [[self.B("Copy Code", copy=code, icon="key2")],
                               [self.B("All Codes", "adm:codes", icon="abc"),
                                self.B("Admin", "adm", icon="gear")]])
            return True

        if mode == "chadd":
            self.wait.pop(uid, None)
            cid = low
            title = cid
            try:
                res = await self.c["tg"]("getChat", chat_id=cid)
                if res.get("ok"):
                    title = res["result"].get("title") or cid
                    cid = str(res["result"].get("id"))
            except Exception:
                pass
            self.q("INSERT INTO channels(cid,title,added) VALUES(?,?,?) "
                   "ON CONFLICT(cid) DO UPDATE SET title=excluded.title",
                   (cid, title, _now()))
            await self.channels(chat_id, uid, None)
            return True

        if mode == "ufind":
            self.wait.pop(uid, None)
            try:
                t = int(re.sub(r"[^0-9]", "", low))
            except Exception:
                t = 0
            if not t:
                await self.b.send(chat_id, "%s <b>BAD ID</b>" % self.pe("alert", "\u2757"),
                                  [[self.B("Retry", "adm:ufind", icon="sync")]])
                return True
            await self.user_card(chat_id, uid, t, None)
            return True

        if mode == "umsg":
            self.wait.pop(uid, None)
            res = await self.b.send(meta, low)
            await self.b.send(chat_id, "%s <b>DELIVERED</b>\n<blockquote>to %d \u2014 %s"
                                       "</blockquote>" % (
                self.pe("check", "\u2705"), meta,
                "ok" if res.get("ok") else E(str(res.get("description"))[:120])),
                [[self.B("Back", "adm:u:%d" % meta, icon="top")]])
            return True

        if mode == "ub":
            self.wait.pop(uid, None)
            if "|" not in low:
                await self.b.send(chat_id, "%s <b>FORMAT</b>\n<blockquote>"
                                           "<code>uid|message</code></blockquote>" % (
                    self.pe("alert", "\u2757"),),
                    [[self.B("Retry", "adm:ub", icon="sync")]])
                return True
            raw_uid, body = low.split("|", 1)
            try:
                t = int(re.sub(r"[^0-9]", "", raw_uid))
            except Exception:
                t = 0
            if not t:
                await self.b.send(chat_id, "%s <b>BAD ID</b>\n<blockquote>"
                                           "<code>uid|message</code> \u2014 the uid "
                                           "has to be numeric.</blockquote>" % (
                    self.pe("alert", "\u2757"),),
                    [[self.B("Retry", "adm:ub", icon="sync"),
                      self.B("Admin", "adm", icon="gear")]])
                return True
            res = await self.b.send(t, body.strip())
            await self.b.send(chat_id, "%s <b>SENT</b>\n<blockquote>to %d \u2014 %s"
                                       "</blockquote>" % (
                self.pe("star", "\u2b50"), t,
                "ok" if res.get("ok") else E(str(res.get("description"))[:120])),
                [[self.B("Admin", "adm", icon="gear")]])
            return True

        if mode == "keyadd":
            self.wait.pop(uid, None)
            if "|" in low:
                prov, key = low.split("|", 1)
            else:
                prov, key = "daytona", low
            try:
                self.q("INSERT INTO provider_keys(provider,key,state,added) "
                       "VALUES(?,?,?,?)", (prov.strip()[:20], key.strip(), "unknown",
                                           _now()))
                note = "added"
            except sqlite3.IntegrityError:
                note = "duplicate"
            await self.b.send(chat_id, "%s <b>KEY %s</b>" % (
                self.pe("plug", "\U0001f50c"), note.upper()),
                [[self.B("Keys", "adm:keys", icon="plug")]])
            return True

        if mode == "keybulk":
            self.wait.pop(uid, None)
            made = dup = 0
            for line in low.splitlines():
                line = line.strip()
                if not line:
                    continue
                if "|" in line:
                    prov, key = line.split("|", 1)
                else:
                    prov, key = "daytona", line
                try:
                    self.q("INSERT INTO provider_keys(provider,key,state,added) "
                           "VALUES(?,?,?,?)",
                           (prov.strip()[:20], key.strip(), "unknown", _now()))
                    made += 1
                except sqlite3.IntegrityError:
                    dup += 1
            await self.b.send(chat_id,
                              "%s <b>BULK IMPORT</b>\n<blockquote>added <b>%d</b>\n"
                              "duplicates <b>%d</b></blockquote>" % (
                                  self.pe("check", "\u2705"), made, dup),
                              [[self.B("Keys", "adm:keys", icon="plug")]])
            return True

        if mode == "staffadd":
            self.wait.pop(uid, None)
            if not self.is_owner(uid):
                return True
            role = "admin"
            if isinstance(meta, str) and meta.strip().lower() in ("owner", "admin"):
                role = meta.strip().lower()
            try:
                t = int(re.sub(r"[^0-9]", "", low))
            except Exception:
                t = 0
            if not t:
                await self.b.send(chat_id, "%s <b>BAD ID</b>" % self.pe("alert", "\u2757"),
                                  [[self.B("Retry", "adm:staffadd:%s" % role,
                                           icon="sync")]])
                return True
            self.q("INSERT INTO staff(uid,role,added_by,added) VALUES(?,?,?,?) "
                   "ON CONFLICT(uid) DO UPDATE SET role=excluded.role",
                   (t, role, uid, _now()))
            self.logact(uid, "staff_add", "%s=%s" % (t, role))
            await self.b.send(
                chat_id,
                "%s <b>%s ADDED</b>\n<blockquote><code>%s</code>\n\n%s</blockquote>" % (
                    self.pe("crown" if role == "owner" else "check",
                            "\U0001f451"),
                    "FULL ADMIN" if role == "owner" else "LIMITED ADMIN",
                    t,
                    "Owner power granted \u2014 same as you." if role == "owner"
                    else "Console access only."),
                [[self.B("Admins", "adm:staff", icon="crown")]])
            await self.staff(chat_id, uid, None)
            return True

        if mode == "gv_new":
            self.wait.pop(uid, None)
            if "|" in low:
                title, pts = low.split("|", 1)
            else:
                title, pts = low, "1"
            await self.gv_post(chat_id, uid, title.strip()[:40], _num(pts) or 1)
            return True

        if mode == "u_redeem":
            self.wait.pop(uid, None)
            code = low.strip().upper()
            rec = self.q("SELECT * FROM redeem WHERE code=?", (code,), fetch=True)
            if not rec:
                await self.b.send(chat_id, "%s <b>INVALID CODE</b>\n<blockquote>"
                                           "Check the spelling.</blockquote>" % (
                    self.pe("cross", "\u274c"),),
                    [[self.B("Retry", "u:redeem", icon="sync")]])
                return True
            r = rec[0]
            if r["used_by"]:
                await self.b.send(chat_id, "%s <b>ALREADY USED</b>\n<blockquote>"
                                           "This code was redeemed by %s.</blockquote>" % (
                    self.pe("cross", "\u274c"), r["used_by"]),
                    [[self.B("Points", "u:points", icon="money")]])
                return True
            self.q("UPDATE redeem SET used_by=?, used_at=? WHERE code=?",
                   (uid, _now(), code))
            bal = self.add_bal(uid, _num(r["points"]))
            await self.b.send(chat_id, "%s <b>CODE REDEEMED</b>\n<blockquote>+%s point\n"
                                       "balance <b>%s</b></blockquote>" % (
                self.pe("check", "\u2705"), _fmt(r["points"]), _fmt(bal)),
                [[self.B("Points", "u:points", icon="money")]])
            return True

        if mode == "u_payout":
            self.wait.pop(uid, None)
            parts = [x.strip() for x in low.split("|")]
            if len(parts) < 3:
                await self.b.send(chat_id, "%s <b>FORMAT</b>\n<blockquote>"
                                           "<code>points|method|address</code>"
                                           "</blockquote>" % (self.pe("alert", "\u2757"),),
                    [[self.B("Retry", "u:payout", icon="sync")]])
                return True
            pts = _num(parts[0])
            if pts < _num(self.st("payout_min", "10")):
                await self.b.send(chat_id, "%s <b>TOO LOW</b>\n<blockquote>Minimum "
                                           "%s points.</blockquote>" % (
                    self.pe("alert", "\u2757"), self.st("payout_min")),
                    [[self.B("Points", "u:points", icon="money")]])
                return True
            if self.bal(uid) < pts:
                await self.b.send(chat_id, "%s <b>NOT ENOUGH</b>\n<blockquote>You have "
                                           "%s.</blockquote>" % (
                    self.pe("alert", "\u2757"), _fmt(self.bal(uid))),
                    [[self.B("Points", "u:points", icon="money")]])
                return True
            pid = self.q("INSERT INTO payouts(uid,points,method,address,status,created) "
                         "VALUES(?,?,?,?,?,?)",
                         (uid, pts, parts[1][:20], parts[2][:80], "pending", _now()))
            await self.b.send(chat_id, "%s <b>REQUEST #%d SENT</b>\n<blockquote>"
                                       "%s points via %s\nStatus pending</blockquote>" % (
                self.pe("moneyout", "\U0001f4b8"), pid, _fmt(pts), E(parts[1])),
                [[self.B("Points", "u:points", icon="money")]])
            try:
                await self.b.send(self.c["OWNER_ID"],
                                  "%s <b>PAYOUT #%d</b>\n<blockquote>uid %s\n%s points"
                                  "\n%s</blockquote>" % (
                                      self.pe("money", "\U0001f4b0"), pid, uid,
                                      _fmt(pts), E(parts[2])),
                                  [[self.B("Payouts", "adm:payout", icon="moneyout")]])
            except Exception:
                pass
            return True

        if mode == "u_src_custom":
            self.wait.pop(uid, None)
            amt = _num(low)
            low_min = _num(self.st("src_min", "300"))
            if amt < low_min:
                await self.b.send(chat_id, "%s <b>TOO LOW</b>\n<blockquote>Minimum "
                                           "%s\u2b50.</blockquote>" % (
                    self.pe("alert", "\u2757"), _fmt(low_min)),
                    [[self.B("Retry", "u:src:custom", icon="sync")]])
                return True
            await self.buy_source(chat_id, uid, amt)
            return True

        if mode == "free_new":
            self.wait.pop(uid, None)
            parts = [x.strip() for x in low.split("|")]
            key = parts[0][:20] if parts else "custom"
            name = parts[1][:40] if len(parts) > 1 else key
            target = parts[2] if len(parts) > 2 else ""
            self.q("INSERT INTO free_methods(key,name,token,extra,enabled,created) "
                   "VALUES(?,?,?,?,?,?)",
                   (key, name, "", json.dumps({"repo": target}), 1, _now()))
            await self.free(chat_id, uid, None)
            return True

        self.wait.pop(uid, None)
        return False
