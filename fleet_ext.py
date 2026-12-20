#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fleet engine 鈥� PagaLxOTP Ai.

One job: turn the harvested panel directory (21k firebase hosts) into a real,
complete catalogue -- how many panels answer, how many devices they carry, how
many of those devices are online right now -- and keep that catalogue in sync
between the bot process and the static Mini App.

Branding:
    Name    : PagaLxOTP Ai
    Bot     : @PagaLOtpAi
    Owner   : 饾檹饾檭饾檧 饾檧饾檷饾檧饾檳 饾檧饾檷饾樇  (@TheErenEra)

Everything the Mini App needs is published to the same public Firebase DB the
key/node mirrors already use:

    qxo_stats     {pt, po, pf, dt, do, df, prog, at, ...}   fleet counters
    qxo_catalog   {v:2, at, n:[nodeUrl...], d:[[...], ...]} device catalogue
    qxo_fj        {n, c:[{t,l,id}], at}                     force-join channels
    qxo_access/<keyhash>  {o:1|0, t, m:[titles]}            verified membership
    qxo_jr/<keyhash>      timestamp                         "verify me" request

2026-12 revision notes (all bug fixes, no behaviour change for callers):
  * force-join now reads the real table (`channels`), not the non-existent
    `force_ch`; the old query raised on every call and force-join was dead.
  * t.me/c/<internal> links map to -100<internal> instead of a bogus +id.
  * numeric chat ids no longer crash publish_fj (AttributeError on int).
  * unverifiable membership fails OPEN (like app.py's _fj_check), not closed.
  * oversized /clients.json probes are counted instead of parsed-and-dropped.
  * a dead panel zeroes its devices' online flags (stats used to stay inflated).
  * state file is serialised under the lock (no more "dictionary changed size").
  * join-request queue is deleted after handling (was replayed on reconnect).
  * firebase poll loop no longer hammers at 0.4s when the stream is down.
"""

from __future__ import annotations

import asyncio
import gc
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import aiohttp

UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122 Mobile Safari/537.36")

#  Deployment namespace inside the shared public DB.  Must match CFG.fleetNs
#  in index.html -- both ship from the same package.  See Fleet.__init__.
FLEET_NS = (os.environ.get("FLEET_NS") or "qx7f3a").strip("/")

#  getChatMember states that count as "inside the chat".
_JOINED = ("creator", "administrator", "member")

#  Error text that means "ask again later", never "this user is out".
_TRANSIENT = ("too many requests", "flood", "timed out", "timeout",
              "connection", "getaddrinfo", "reset", "temporarily",
              "bad gateway", "internal server error", "service unavailable",
              "eof", "network", "unreachable")

#  Error text that is a real "not a member" answer.
_NOT_MEMBER = ("user not found", "participant_id_invalid", "user_id_invalid",
               "user is not a member", "not a member", "user_not_participant",
               "participant not found")

#  Error text that means "the bot cannot see this chat" -> cannot verify.
_UNVERIFIABLE = ("chat not found", "bot is not a member", "not enough rights",
                 "chat_admin_required", "have no rights", "bot was kicked",
                 "member list is inaccessible", "peer_id_invalid",
                 "chat_write_forbidden", "not a member of the chat")


def _now() -> float:
    return time.time()


def _envf(name: str, default) -> float:
    """Env float with a sane floor -- a typo in the .env must not kill a sweep."""
    try:
        val = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)
    return val if val > 0 else float(default)


def _envi(name: str, default) -> int:
    try:
        val = int(float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        val = int(default)
    return max(1, val)


def _rss_mb() -> float:
    """Resident memory of this process in MB (container runs with a 256M cap)."""
    try:
        with open("/proc/self/statm") as fh:
            pages = int(fh.read().split()[1])
        return pages * 4096.0 / (1024 * 1024)
    except Exception:                               # noqa: BLE001
        return 0.0


def _chat_ref(cid):
    """t.me/name / @name / t.me/c/123 / -100123 / 123 -> a chat id getChatMember
    accepts.  t.me/c/<internal> is the private form of -100<internal>; the old
    version handed the bare positive id to Telegram, which answers
    "chat not found" and the channel was silently skipped."""
    s = str(cid or "").strip()
    for pre in ("https://t.me/", "http://t.me/", "t.me/", "telegram.me/",
                "https://telegram.me/"):
        if s.lower().startswith(pre):
            s = s[len(pre):]
            break
    s = s.split("?")[0].split("#")[0].rstrip("/")
    if s.startswith("c/"):
        inner = s[2:].strip()
        if inner.isdigit():
            return int("-100" + inner)
        s = inner
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if s.startswith("+"):
        return s
    return "@" + s.lstrip("@")


def _chat_link(ref) -> str:
    """Public https link for a chat ref, or "" when there is no safe guess."""
    s = str(ref or "").strip()
    if not s:
        return ""
    if s.startswith("@"):
        return "https://t.me/" + s[1:]
    if re.fullmatch(r"-\d+", s):
        #  lstrip("-100") used to eat leading digits: -1001234567890 -> 234567890
        return "https://t.me/c/" + re.sub(r"^-100", "", s)
    return ""


class Fleet:
    # ------------------------------------------------------------------ setup
    def __init__(self, ctx: dict):
        self.c = ctx
        self.data_dir = ctx["DATA_DIR"]
        self.brand = ctx.get("BRAND", "PagaLxOTP Ai")
        self.token = ctx["BOT_TOKEN"]
        base = (ctx.get("KEY_MIRROR") or "").rstrip("/")
        root = base.rsplit("/", 1)[0] if base else ""
        ns = (ctx.get("FLEET_NS") or os.environ.get("FLEET_NS") or FLEET_NS).strip("/")
        self.base = (root + "/" + ns) if root else ""
        self.stats_url = (self.base + "/stats.json") if self.base else ""
        self.catalog_url = (self.base + "/catalog.json") if self.base else ""
        self.fj_url = (self.base + "/fj.json") if self.base else ""
        self.access_url = (self.base + "/access") if self.base else ""
        self.jr_url = (self.base + "/jr") if self.base else ""
        self._stream_ok = False
        self.db_path = os.path.join(self.data_dir, "panel.db")

        self.state_file = os.path.join(self.data_dir, "fleet_state.json")
        self.cat_file = os.path.join(self.data_dir, "fleet_catalog.json")

        self.lock = threading.RLock()
        self._pub_lock = threading.Lock()
        self.health: dict[str, list] = {}
        self.dead: dict[str, float] = {}
        self.detail_at: dict[str, float] = {}
        self._fj_ok: dict[str, tuple] = {}
        self.devices: list[list] = []
        self.stats: dict = {"pt": 0, "po": 0, "pf": 0, "dt": 0, "do": 0,
                            "df": 0, "prog": 0, "at": 0}
        self.running = True
        self.pause = 0.0
        self.proxy = self._proxy()
        self.log = ctx.get("log") or (lambda *a: None)
        #  Mirror writes are opt-in: the shared public DB answers 423 Locked,
        #  so publishing only spams the log.  Set FLEET_PUBLISH=1 (or
        #  MIRROR_PUBLISH=1 in app.py) once the mirror is writable again.
        self.publish_on = os.environ.get("FLEET_PUBLISH", "0") == "1"

        #  Sweep bookkeeping -- every one of these used to be created lazily by
        #  getattr(self, ..., default) deep inside the loops.  Declaring them
        #  here keeps the first cycle identical to the thousandth.
        self.cursor = 0
        self.phase = "idle"
        self.phase_done = 0
        self.phase_total = 0
        self.node_total = 0
        self.net = None
        self.abort_reason = ""

        #  Publish bookkeeping
        self._pub_at = 0.0
        self._pub_after = 0.0
        self._pub_fail = 0
        self._pub_busy: set = set()
        self._cat_sig = ""
        self._cat_at = 0.0
        self._cat_ok_at = 0.0

        #  Caches
        self._ch_cache = None
        self._ch_at = 0.0
        self._keys_idx = None
        self._keys_at = 0.0
        self._watch_cur = 0
        self._watch_at: dict[str, float] = {}
        self._started = False
        self._load()

    @staticmethod
    def _proxy():
        for k in ("FLEET_PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY",
                  "all_proxy", "HTTP_PROXY", "http_proxy"):
            v = os.environ.get(k)
            if v:
                return v
        return None

    def _load(self):
        try:
            with open(self.state_file, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                health = data.get("health")
                if isinstance(health, dict):
                    self.health = {}
                    for k, v in health.items():
                        if isinstance(v, (list, tuple)):
                            self.health[str(k)] = list(v[:3])
                        elif isinstance(v, dict):       # legacy {"n": n, "at": t}
                            self.health[str(k)] = [int(v.get("n") or 0), 0,
                                                   float(v.get("at") or 0)]
                dead = data.get("dead")
                if isinstance(dead, dict):
                    self.dead = {str(k): float(v or 0) for k, v in dead.items()}
                detail = data.get("detail")
                if isinstance(detail, dict):
                    self.detail_at = {str(k): float(v or 0)
                                      for k, v in detail.items()}
                stats = data.get("stats")
                if isinstance(stats, dict):
                    self.stats.update(stats)
        except Exception:                           # noqa: BLE001
            pass
        try:
            with open(self.cat_file, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list):
                self.devices = [r for r in data if isinstance(r, list) and r]
        except Exception:                           # noqa: BLE001
            pass

    def _save(self):
        """Serialise under the lock.  The old version captured the *live* dicts
        and dumped them outside the lock: the sweep thread mutating self.health
        while json.dump iterated raised "dictionary changed size during
        iteration", the except swallowed it, and the state file silently
        stopped being written for the rest of the process's life."""
        with self.lock:
            try:
                state = {"health": {k: list(v) for k, v in self.health.items()},
                         "stats": dict(self.stats),
                         "dead": dict(self.dead),
                         "detail": dict(self.detail_at)}
                blob = json.dumps(state)
            except Exception:                       # noqa: BLE001
                blob = None
            try:
                blob_cat = json.dumps([list(r) for r in self.devices])
            except Exception:                       # noqa: BLE001
                blob_cat = None
        for path, payload in ((self.state_file, blob), (self.cat_file, blob_cat)):
            if payload is None:
                continue
            try:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                os.replace(tmp, path)
            except Exception:                       # noqa: BLE001
                pass

    # -------------------------------------------------------------- counters
    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.stats)

    def recount(self):
        with self.lock:
            n_total = int(getattr(self, "node_total", 0) or len(self.health))
            po = sum(1 for rec in self.health.values()
                     if int((rec or [0])[0] or 0))
            #  Only devices on panels that answered this sweep can be "online".
            #  Without this a panel that died kept its phones counted online
            #  forever, so `do` only ever went up.
            alive = {u for u, rec in self.health.items()
                     if rec and int((rec or [0])[0] or 0)}
            dt = len(self.devices)
            do_ = sum(1 for r in self.devices
                      if len(r) > 3 and int(r[3] or 0)
                      and (not r[1] or r[1] in alive))
            self.stats = {
                "pt": int(n_total or len(self.health)),
                "po": po,
                "pf": max(0, int(n_total or len(self.health)) - po),
                "dt": dt,
                "do": do_,
                "df": max(0, dt - do_),
                "prog": round(100.0 * len(self.health) /
                              max(1, int(n_total or len(self.health))), 1),
                "ph": self.phase,
                "net": self.net,
                "err": self.abort_reason,
                "pb": self.phase_done,
                "pt2": self.phase_total,
                "at": int(_now()),
            }
            return dict(self.stats)

    # ---------------------------------------------------------------- probe
    async def _probe(self, urls, timeout=None, conc=None):
        timeout = float(timeout or _envf("FLEET_PROBE_TIMEOUT", 5))
        conc = int(conc or _envi("FLEET_PROBE_CONC", 70))
        #  A shallow firebase map is ~40 bytes per device; a big panel blows
        #  past 400KB easily.  The old fixed 400KB read cut the JSON in half,
        #  the parse failed and the panel was filed as DEAD for 6 hours.
        max_bytes = int(_envi("FLEET_PROBE_MAX", 4000000))
        sem = asyncio.Semaphore(conc)
        out = {}
        conn = aiohttp.TCPConnector(limit=conc + 10, ttl_dns_cache=600,
                                    force_close=True)
        to = aiohttp.ClientTimeout(total=timeout, connect=timeout)
        proxy = self.proxy

        async with aiohttp.ClientSession(connector=conn, timeout=to) as sess:
            async def one(u):
                async with sem:
                    raw = b""
                    cut = False
                    try:
                        async with sess.get(
                                u.rstrip("/") + "/clients.json?shallow=true",
                                proxy=proxy) as r:
                            status = r.status
                            if status == 423:
                                out[u] = ("locked", 0)
                                return
                            if status in (401, 403, 404):
                                out[u] = ("dead", 0)
                                return
                            if status != 200:
                                out[u] = ("busy", 0)
                                return
                            buf = bytearray()
                            async for chunk in r.content.iter_chunked(65536):
                                buf += chunk
                                if len(buf) >= max_bytes:
                                    cut = True
                                    break
                            raw = bytes(buf)
                    except Exception:               # noqa: BLE001
                        out[u] = ("busy", 0)
                        return
                if not raw:
                    out[u] = ("dead", 0)
                    return
                try:
                    j = json.loads(raw)
                except Exception:                   # noqa: BLE001
                    if cut:
                        #  Truncated but the panel answered: count what we have
                        #  instead of pretending the node is gone.
                        out[u] = ("ok", raw.count(b"true") or 1)
                    else:
                        out[u] = ("dead", 0)
                    return
                if isinstance(j, dict) and j.get("error"):
                    out[u] = ("dead", 0)
                    return
                out[u] = ("ok", len(j) if isinstance(j, dict) else 0)

            await asyncio.gather(*[one(u) for u in urls])
        return out

    def _merge_scan(self, data, part):
        if not data:
            return 0
        found = data.get("devices") or {}
        per = data.get("per_node") or {}
        now = _now()
        online_by_node = {}
        for d in found.values():
            if isinstance(d, dict) and d.get("online"):
                nid = d.get("node")
                online_by_node[nid] = online_by_node.get(nid, 0) + 1
        byid = {self.c["node_id"](u): u for u in part}
        rows = []
        for d in found.values():
            if not isinstance(d, dict):
                continue
            cid = str(d.get("cid") or "")
            rows.append([cid, byid.get(d.get("node"), ""), d.get("number") or "",
                         1 if d.get("online") else 0,
                         str(d.get("model") or "")[:24],
                         int(d.get("battery") or 0),
                         str(d.get("network") or "")[:16],
                         str(d.get("android") or "")[:8], cid])
        with self.lock:
            for url, n in per.items():
                self.health[url] = [int(n or 0),
                                    online_by_node.get(self.c["node_id"](url), 0),
                                    now]
                self.detail_at[url] = now
                self.dead.pop(url, None)            # it just answered
            keep = {tuple(r[:2]): r for r in self.devices}
            for r in rows:
                keep[(r[0], r[1])] = r
            merged = list(keep.values())
        merged.sort(key=lambda r: (-int(r[3] or 0), str(r[0])))
        with self.lock:
            self.devices = merged[:int(_envi("FLEET_CATALOG", 8000))]
        return len(rows)

    def cycle(self):
        budget = _envf("FLEET_MEM_CAP", 165)
        for _ in range(30):
            if _rss_mb() < budget:
                break
            gc.collect()
            time.sleep(6)
        nodes = self.c["load_nodes"]()
        if not nodes:
            return 0
        now = _now()
        ttl_dead = _envf("FLEET_DEAD_TTL", 21600)
        alive_known = [u for u in nodes if (self.health.get(u) or [0])[0]]
        queue = [u for u in nodes if now - self.dead.get(u, 0) > ttl_dead]
        if not queue:
            queue = list(nodes)
        batch = _envi("FLEET_PROBE_BATCH", 800)
        i = int(self.cursor or 0) % max(1, len(queue))
        part = queue[i:i + batch]
        if len(part) < batch:
            part = part + queue[:batch - len(part)]
        self.cursor = (i + batch) % max(1, len(queue))
        part = list(dict.fromkeys(
            alive_known[:_envi("FLEET_ALWAYS", 2200)] + part))

        self.abort_reason = ""                      # a stale error used to stick
        self.phase = "probe"
        self.phase_total = len(part)
        self.phase_done = 0
        self.node_total = len(nodes)
        try:
            res = self.c["run_coro"](self._probe(part), max(180, len(part) // 6))
        except Exception as exc:                    # noqa: BLE001
            self.abort_reason = ("probe: " + str(exc))[:160]
            self.log("fleet probe failed: %s" % str(exc)[:120])
            self.pub_async(self.publish_stats, True)
            return 0
        if not isinstance(res, dict):
            return 0

        alive = []
        dead_now = []
        park_locked = _envf("FLEET_LOCKED_TTL", 1800)
        park_busy = _envf("FLEET_BUSY_TTL", 600)
        for url, val in res.items():
            status, n = val if isinstance(val, (tuple, list)) else ("ok", val)
            old = self.health.get(url) or [0, 0, 0]
            prev_on = old[1] if len(old) > 1 else 0
            if status == "dead":
                self.dead[url] = now
                self.health[url] = [0, 0, now]
                dead_now.append(url)                # its phones are not online
                continue
            if status == "locked":
                self.dead[url] = now - ttl_dead + park_locked
                self.health[url] = [0, prev_on, now]
                continue
            if status == "busy":
                self.dead[url] = now - ttl_dead + park_busy
                self.health[url] = [int(old[0] or 0), prev_on, now]
                continue
            self.dead.pop(url, None)
            self.health[url] = [int(n or 0), prev_on, now]
            if n:
                alive.append(url)
        if dead_now:
            dset = set(dead_now)
            with self.lock:
                for r in self.devices:
                    if len(r) > 3 and r[3] and r[1] in dset:
                        r[3] = 0
        self.phase_done = len(part)
        self.recount()
        self._save()
        self.pub_async(self.publish_stats, True)
        self.pub_async(self.publish_catalog)

        ttl_detail = _envf("FLEET_DETAIL_TTL", 300)
        fresh = [u for u in alive if now - self.detail_at.get(u, 0) > ttl_detail]
        deep = fresh[:_envi("FLEET_DEEP", 1500)]
        if deep:
            self.phase = "detail"
            self.phase_total = len(deep)
            self.phase_done = 0
            conc = _envi("FLEET_DEEP_CONC", 60)
            step = _envi("FLEET_DEEP_CHUNK", 300)
            for k in range(0, len(deep), step):
                if not self.running:
                    break
                part2 = deep[k:k + step]
                data = None
                try:
                    data = self.c["run_coro"](
                        self.c["scan_all"](part2, True, conc), 150)
                except Exception as exc:            # noqa: BLE001
                    self.abort_reason = ("detail: " + str(exc))[:160]
                    self.log("fleet detail chunk failed: %s" % str(exc)[:120])
                if data:
                    self._merge_scan(data, part2)
                    self.recount()
                    self._save()
                    self.pub_async(self.publish_stats, True)
                    self.pub_async(self.publish_catalog)
                data = None
                gc.collect()
                self.phase_done = min(len(deep), k + len(part2))
        self.phase = "idle"
        self.recount()
        self.log("fleet pass 路 probed %d 路 alive %d 路 devices %d online %d" % (
            len(part), self.stats["po"], self.stats["dt"], self.stats["do"]))
        return len(part)

    # ------------------------------------------------------------- publisher
    def _put(self, url, payload, timeout=25):
        if not url or not self.publish_on:
            return False
        body = payload if isinstance(payload, (bytes, bytearray)) else \
            json.dumps(payload, separators=(",", ":")).encode()
        req = urllib.request.Request(url, data=body, method="PUT",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                r.read()
            return True
        except Exception as exc:                    # noqa: BLE001
            self.log("fleet publish %s: %s" % (url.rsplit("/", 1)[-1],
                                               str(exc)[:90]))
            return False

    def pub_async(self, fn, *args, **kw):
        key = getattr(fn, "__name__", "pub")
        with self._pub_lock:                        # used to race across threads
            if key in self._pub_busy:
                return False
            self._pub_busy.add(key)

        def _run():
            try:
                fn(*args, **kw)
            except Exception:                       # noqa: BLE001
                pass
            finally:
                with self._pub_lock:
                    self._pub_busy.discard(key)

        threading.Thread(target=_run, name="fleet-" + key, daemon=True).start()
        return True

    def _publish_ok(self):
        self._pub_fail = 0
        self._pub_after = 0.0

    def publish_stats(self, force=False):
        if not self.stats_url or not self.publish_on:
            return False
        snap = self.snapshot()
        if not snap.get("pt"):
            snap["pt"] = int(getattr(self, "node_total", 0) or len(self.health))
            if not snap["pt"]:
                return False
        now = _now()
        #  Backoff applies to forced publishes too: a locked mirror used to be
        #  re-hammered on every 6-second sweep forever.
        if now < getattr(self, "_pub_after", 0):
            return False
        if not force and now - getattr(self, "_pub_at", 0) < 20:
            return False
        self._pub_at = now
        ok = self._put(self.stats_url, snap)
        if ok:
            self._publish_ok()
        else:
            self._pub_fail = getattr(self, "_pub_fail", 0) + 1
            self._pub_after = now + min(600, 15 * (2 ** min(6, self._pub_fail)))
        return ok

    def publish_catalog(self, rows=None, force=False):
        if not self.catalog_url or not self.publish_on:
            return False
        with self.lock:
            data = rows if rows is not None else list(self.devices)
        now = _now()
        if not force and now - self._cat_at < _envf("FLEET_CAT_EVERY", 60):
            return False
        ttl_dead = _envf("FLEET_DEAD_TTL", 21600)
        data = [r for r in data
                if not (len(r) > 1 and r[1]
                        and now - self.dead.get(str(r[1]), 0) < ttl_dead)]
        cap = _envi("FLEET_CATALOG", 8000)
        data = sorted(data, key=lambda r: (-int(r[3] or 0),
                                          0 if r[2] else 1,
                                          str(r[2] or "")))[:cap]
        if not data:
            return False
        nodes: list = []
        index: dict = {}
        devs = []
        for r in data:
            url = r[1] or ""
            if url not in index:
                index[url] = len(nodes)
                nodes.append(url)
            devs.append([index[url], r[0] or "", r[2] or "", int(r[3] or 0),
                         r[4] or "", int(r[5] or 0), r[6] or "", r[7] or ""])
        blob = json.dumps({"v": 2, "at": int(_now()), "n": nodes, "d": devs},
                          separators=(",", ":")).encode()
        #  Same catalogue, same bytes: don't re-upload ~0.5MB every sweep.
        sig = hashlib.sha1(blob).hexdigest()
        fresh = now - self._cat_ok_at < _envf("FLEET_CAT_REFRESH", 900)
        if not force and sig == self._cat_sig and fresh:
            self._cat_at = now
            return False
        ok = self._put(self.catalog_url, blob, timeout=40)
        if ok:
            self._cat_sig = sig
            self._cat_ok_at = now
        self._cat_at = now
        return ok

    # ------------------------------------------------------------ force join
    def _read_channels(self):
        """Force-join chats live in panel.db `channels(cid, title, added)` --
        created by admin_ext.  This module used to query `force_ch`, a table
        that does not exist: every call raised "no such table", was logged and
        returned [], so force-join was never enforced and nothing was ever
        published to qxo_fj."""
        rows = []
        try:
            con = sqlite3.connect(self.db_path, timeout=10)
            try:
                for sql in ("SELECT cid, title FROM channels",
                            "SELECT cid, title FROM force_ch"):
                    try:
                        rows = list(con.execute(sql))
                        break
                    except sqlite3.Error:
                        continue
            finally:
                con.close()
        except Exception as exc:                    # noqa: BLE001
            self.log("fleet channels: %s" % str(exc)[:90])
            return None
        out = []
        seen = set()
        for row in rows:
            try:
                cid = row[0]
                title = row[1] if len(row) > 1 else ""
            except (TypeError, IndexError):
                continue
            if not cid:
                continue
            ref = _chat_ref(cid)
            key = str(ref)
            if not key or key in seen:
                continue
            seen.add(key)
            out.append((ref, str(title or ""), _chat_link(ref)))
        #  Optional: let app.py hand over its own list (built-ins + db).
        extra = self.c.get("force_targets")
        if callable(extra):
            try:
                for t in extra() or []:
                    if not isinstance(t, dict):
                        continue
                    raw = t.get("id") or t.get("name") or ""
                    ref = _chat_ref(raw)
                    key = str(ref)
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    out.append((ref, str(t.get("title") or t.get("label")
                                         or t.get("name") or ""),
                                str(t.get("link") or _chat_link(ref))))
            except Exception as exc:                # noqa: BLE001
                self.log("fleet force_targets: %s" % str(exc)[:90])
        return out

    def channels(self):
        now = _now()
        with self.lock:
            if self._ch_cache is not None and now - self._ch_at < 60:
                return list(self._ch_cache)
        out = self._read_channels()
        if out is None:                             # db hiccup: don't cache
            with self.lock:
                return list(self._ch_cache or [])
        with self.lock:
            self._ch_cache = out
            self._ch_at = now
        return list(out)

    def publish_fj(self):
        if not self.fj_url or not self.publish_on:
            return False
        chans = self.channels()
        payload = {"n": 0, "at": int(_now()), "c": []}
        for cid, title, link in chans:
            try:
                if not self._resolvable(cid):
                    continue
                link = link or _chat_link(cid)
                payload["c"].append({"t": title or str(cid), "l": link,
                                     "id": cid})
            except Exception as exc:                # noqa: BLE001
                self.log("fleet fj row %s: %s" % (cid, str(exc)[:70]))
        payload["n"] = len(payload["c"])
        return self._put(self.fj_url, payload)

    def _resolvable(self, cid) -> bool:
        key = str(cid)
        hit = self._fj_ok.get(key)
        now = _now()
        if hit and now - hit[0] < 600:
            return hit[1]
        res = self.tg("getChat", chat_id=_chat_ref(cid))
        ok = bool(res.get("ok"))
        if not ok:
            desc = str(res.get("description") or "").lower()
            if any(k in desc for k in _TRANSIENT) or not desc:
                #  Rate limit / network: assume reachable, but don't hammer
                #  getChat for every user in the meantime.
                self._fj_ok[key] = (now - 480, True)
                return True
        self._fj_ok[key] = (now, ok)
        return ok

    def publish_one(self, aid: str, ok: bool, missing=None, uid=None):
        if not self.access_url or not self.publish_on or not aid:
            return False
        payload = {"o": 1 if ok else 0, "t": int(_now()),
                   "m": [str(m)[:40] for m in (missing or [])][:8]}
        if uid:
            payload["u"] = int(uid)
        return self._put("%s/%s.json" % (self.access_url, aid), payload)

    def publish_access(self, key: str, ok: bool, missing=None, uid=None):
        if not self.access_url or not self.publish_on:
            return False
        ids = []
        h = self.c["access_id"](key, int(uid or 0))
        if h:
            ids.append(h)
        u = int(uid or self.c["access_uid"](h or "") or 0)
        if u:
            if "u%d" % u not in ids:
                ids.append("u%d" % u)
            try:
                dk = self.c["display_key"](u)
                dh = self.c["_key_hash"](dk) if dk else ""
                if dh and dh not in ids:
                    ids.append(dh)
            except Exception:                       # noqa: BLE001
                pass
        if not ids:
            return False
        payload = {"o": 1 if ok else 0, "t": int(_now()),
                   "m": [str(m)[:40] for m in (missing or [])][:8]}
        if u:
            payload["u"] = u
        done = False
        for aid in ids:
            done = self._put("%s/%s.json" % (self.access_url, aid), payload) or done
        return done

    # -------------------------------------------------------- tg helpers
    def tg(self, method, **params):
        url = "https://api.telegram.org/bot%s/%s" % (self.token, method)
        body = json.dumps(params).encode()
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"https": self.proxy,
                                             "http": self.proxy})
                if self.proxy and "127.0.0.1" in (self.proxy or "") else
                urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=20) as r:
                return json.loads(r.read() or b"{}")
        except Exception as exc:                    # noqa: BLE001
            return {"ok": False, "description": str(exc)[:120]}

    def _join_req(self, cid, uid):
        rows = []
        try:
            con = sqlite3.connect(self.db_path, timeout=10)
            try:
                rows = [dict(r) for r in con.execute(
                    "SELECT cid FROM join_req WHERE uid=?", (int(uid),))]
            finally:
                con.close()
        except Exception:                           # noqa: BLE001
            return False
        want = str(cid).strip().lstrip("@").lower()
        for r in rows:
            got = str(r.get("cid") or "").strip()
            if got.startswith("100") and len(got) > 3:
                got = got[3:]
            if got.lstrip("@").lower() == want:
                return True
        return False

    def member(self, cid, uid):
        """True = in the chat.  Unverifiable answers open the door -- app.py's
        _fj_check returns None for the same cases and never blocks.  Returning
        False here (the old behaviour) locked every user out of the bot on a
        single Telegram timeout."""
        ref = _chat_ref(cid)
        uid = int(uid or 0)
        if not uid:
            return False
        res = self.tg("getChatMember", chat_id=ref, user_id=uid)
        if not res.get("ok"):
            desc = str(res.get("description") or "").lower()
            if not desc or any(k in desc for k in _TRANSIENT):
                time.sleep(0.7)
                res = self.tg("getChatMember", chat_id=ref, user_id=uid)
        if res.get("ok"):
            r = res.get("result") or {}
            if not isinstance(r, dict):
                return True
            st = str(r.get("status") or "").lower()
            ok = (st in _JOINED
                  or (st == "restricted" and bool(r.get("is_member"))))
            if not ok and self._join_req(cid, uid):
                ok = True                             # join request pending
            return ok
        desc = str(res.get("description") or "").lower()
        if any(k in desc for k in _NOT_MEMBER):
            return self._join_req(cid, uid)         # a join request may be pending
        if any(k in desc for k in _UNVERIFIABLE) or not desc:
            self.log("force-join cannot verify %s: %s (skipped)" % (cid, desc[:70]))
            return True
        #  Unknown error (proxy, DNS, TLS, 5xx): never lock people out on it.
        self.log("force-join unknown error %s: %s (skipped)" % (cid, desc[:70]))
        return True

    def check_user(self, uid) -> tuple:
        chans = self.channels()
        if not chans:
            return True, []
        uid = int(uid or 0)
        seen, live = set(), []
        for cid, title, _link in chans:
            c = _chat_ref(cid)
            if str(c) in seen:
                continue
            seen.add(str(c))
            if not self._resolvable(c):
                continue
            live.append((c, title or str(c)))
        if not live:
            return True, []
        if not uid:
            return False, [t for _c, t in live]
        if len(live) == 1:
            cid, title = live[0]
            ok = self.member(cid, uid)
            return ok, ([] if ok else [title])
        try:
            with ThreadPoolExecutor(max_workers=min(8, len(live))) as pool:
                answers = list(pool.map(lambda c: self.member(c[0], uid), live))
        except Exception:                           # noqa: BLE001
            answers = [self.member(c[0], uid) for c in live]
        missing = [t for (_c, t), ok in zip(live, answers) if not ok]
        return (not missing), missing

    # -------------------------------------------------------------- workers
    def _loop_sweep(self):
        if os.environ.get("FLEET_SWEEP", "1") == "0":
            self.log("fleet: sweep disabled (FLEET_SWEEP=0)")
            return
        gap = _envf("FLEET_GAP", 6)
        while self.running:
            try:
                n = self.cycle()
                if not n:
                    time.sleep(60)
                    continue
            except Exception as exc:                # noqa: BLE001
                self.log("fleet cycle crashed: %s" % str(exc)[:160])
                self.abort_reason = ("cycle: " + str(exc))[:160]
                try:
                    self.publish_stats(force=True)
                except Exception:                   # noqa: BLE001
                    pass
                time.sleep(30)
            time.sleep(gap)

    def _loop_publish(self):
        last_cat = 0.0
        while self.running:
            try:
                if self.publish_on:
                    self.publish_fj()
                    self.publish_stats()
                    if _now() - last_cat > 300:
                        last_cat = _now()
                        self.publish_catalog()
            except Exception:                       # noqa: BLE001
                pass
            time.sleep(60)

    # ----------------------------------------------------------- jr handling
    def _key_index(self):
        """access id -> key record.  Was rebuilt from keys.json for *every*
        join request (and once per sub-key of a full snapshot)."""
        now = _now()
        with self.lock:
            if self._keys_idx is not None and now - self._keys_at < 30:
                return self._keys_idx
        idx = {}
        try:
            keys = self.c["load_keys"]() or {}
        except Exception:                           # noqa: BLE001
            keys = {}
        for k, rec in keys.items():
            if not isinstance(rec, dict):
                continue
            try:
                aid = self.c["access_id"](rec.get("key") or k,
                                          int(rec.get("user_id") or 0))
            except Exception:                       # noqa: BLE001
                continue
            if aid:
                idx[aid] = rec
        with self.lock:
            self._keys_idx = idx
            self._keys_at = now
        return idx

    def _handle_jr(self, h: str, body=None):
        h = str(h or "").strip().strip("/")
        if h.endswith(".json"):
            h = h[:-5]
        if not h:
            return
        uid = 0
        try:
            uid = int(self.c["access_uid"](h) or 0)
        except Exception:                           # noqa: BLE001
            uid = 0
        if not uid and isinstance(body, dict):
            for k in ("u", "uid", "user_id"):
                try:
                    uid = int(body.get(k) or 0)
                except (TypeError, ValueError):
                    uid = 0
                if uid:
                    break
        if uid:
            ok, missing = self.check_user(uid)
            self.publish_one("u%d" % uid, ok, missing, uid)
            #  Caller deletes the request key (stream + poll both do).
            return
        rec = self._key_index().get(h)
        if not rec:
            if self.publish_on and self.access_url:
                self._put("%s/%s.json" % (self.access_url, h),
                          {"o": 0, "t": int(_now()), "m": ["__reopen__"]})
            return
        try:
            uid = int(rec.get("user_id") or 0)
            ok, missing = self.check_user(uid)
            self.publish_access(rec.get("key"), ok, missing, uid)
        except Exception as exc:                    # noqa: BLE001
            self.log("fleet jr %s: %s" % (h[:12], str(exc)[:80]))

    def _stream_join(self):
        if not self.publish_on or not self.jr_url:
            return
        url = self.jr_url + ".json"
        while self.running:
            try:
                req = urllib.request.Request(
                    url, headers={"Accept": "text/event-stream", "User-Agent": UA})
                with urllib.request.urlopen(req, timeout=300) as r:
                    self._stream_ok = True
                    for raw in r:
                        if not self.running:
                            return
                        line = raw.decode("utf-8", "ignore").strip()
                        if not line.startswith("data:"):
                            continue
                        body = line[5:].strip()
                        if not body or body in ("null", "{}"):
                            continue
                        try:
                            ev = json.loads(body)
                        except Exception:           # noqa: BLE001
                            continue
                        if not isinstance(ev, dict):
                            continue
                        path = str(ev.get("path") or "/")
                        data = ev.get("data")
                        if data in (None, {}):
                            continue
                        if path in ("/", ""):
                            for k in list(data if isinstance(data, dict) else ()):
                                try:
                                    self._handle_jr(k, data.get(k))
                                except Exception as exc:    # noqa: BLE001
                                    self.log("fleet jr stream %s: %s"
                                             % (str(k)[:12], str(exc)[:70]))
                                #  Consume the request.  The stream had no
                                #  delete, so every reconnect replayed the
                                #  whole queue into getChatMember.
                                self._del(k)
                        else:
                            try:
                                self._handle_jr(path, data)
                            except Exception as exc:        # noqa: BLE001
                                self.log("fleet jr stream %s: %s"
                                         % (path[:12], str(exc)[:70]))
                            self._del(path.strip("/"))
                time.sleep(2)
            except Exception as exc:                    # noqa: BLE001
                self._stream_ok = False
                self.log("join stream: %s (falling back to poll)"
                         % str(exc)[:80])
                time.sleep(3)

    def _loop_join(self):
        last_poll = 0.0
        last_reconcile = 0.0
        gap = _envf("FLEET_JOIN_POLL", 3)
        while self.running:
            try:
                if self.publish_on and self.jr_url:
                    now = _now()
                    #  The old condition was `... or not self._stream_ok`,
                    #  so with the stream down it polled firebase every 0.4s
                    #  (2.5 req/s) until the DB answered 423 Locked.
                    due = (not self._stream_ok) and now - last_poll > gap
                    reconcile = now - last_reconcile > 120
                    if due or reconcile:
                        last_poll = now
                        if reconcile:
                            last_reconcile = now
                        req = self._get(self.jr_url + ".json")
                        if isinstance(req, dict):
                            for h in list(req.keys()):
                                try:
                                    self._handle_jr(h, req.get(h))
                                except Exception as exc:    # noqa: BLE001
                                    self.log("fleet jr poll %s: %s"
                                             % (str(h)[:12], str(exc)[:70]))
                                self._del(h)
            except Exception as exc:                    # noqa: BLE001
                self.log("fleet join loop: %s" % str(exc)[:120])
            time.sleep(0.4)

    def _del(self, h):
        if not self.publish_on or not self.jr_url:
            return
        h = str(h or "").strip().strip("/")
        if h.endswith(".json"):
            h = h[:-5]
        if not h:
            return
        try:
            req = urllib.request.Request(
                "%s/%s.json" % (self.jr_url, h), data=b"null", method="PUT",
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8) as r:
                r.read()
        except Exception:                           # noqa: BLE001
            pass

    def _get(self, url):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=12) as r:
                return json.loads(r.read() or b"null")
        except Exception:                           # noqa: BLE001
            return None

    def _loop_watch(self):
        """Re-verify active users in the background.

        This used to run inline in the join-request thread, sequentially, over
        *every* user in users.json -- one sqlite open and N getChatMember calls
        each.  With a few thousand users the join queue stopped being served
        entirely.  Now: own thread, capped batch, rotating cursor, and a
        per-user cooldown."""
        if os.environ.get("FLEET_WATCH", "1") == "0":
            return
        every = _envf("FLEET_WATCH_EVERY", 300)
        while self.running:
            try:
                self._watch_round()
            except Exception as exc:                # noqa: BLE001
                self.log("fleet watch: %s" % str(exc)[:120])
            for _ in range(int(every)):
                if not self.running:
                    return
                time.sleep(1)

    def _watch_round(self):
        users = self.c["load_users"]()
        if not isinstance(users, dict) or not users:
            return
        keys = list(users.keys())
        limit = _envi("FLEET_WATCH_MAX", 120)
        start = int(self._watch_cur or 0) % max(1, len(keys))
        batch = keys[start:start + limit]
        if len(batch) < limit:
            batch += keys[:limit - len(batch)]
        self._watch_cur = (start + limit) % max(1, len(keys))
        cutoff = _now() - 3 * 86400
        cool = _now() - _envf("FLEET_WATCH_TTL", 900)
        n = 0
        for key in batch:
            if not self.running:
                return
            rec = users.get(key)
            if not isinstance(rec, dict):
                continue
            try:
                last = float(rec.get("last_seen") or rec.get("access_started_at")
                             or 0)
            except (TypeError, ValueError):
                last = 0.0
            if last and last < cutoff:
                continue
            if float(self._watch_at.get(key) or 0) > cool:
                continue
            try:
                uid = int(rec.get("user_id") or rec.get("uid") or key)
            except (TypeError, ValueError):
                try:
                    uid = int(rec.get("user_id") or 0)
                except (TypeError, ValueError):
                    uid = 0
            if not uid:
                continue
            self._watch_at[key] = _now()
            ok, missing = self.check_user(uid)
            try:
                k = self.c["current_key"](uid)
            except Exception:                       # noqa: BLE001
                k = ""
            if k:
                self.publish_access(k, ok, missing, uid)
            if not ok:
                try:
                    self.c["upsert_user"](uid, join_ok=False,
                                          join_missing=missing[:6])
                except Exception:                   # noqa: BLE001
                    pass
                panel = self.c.get("panel")
                if panel is not None:
                    try:
                        panel.otp.forget(uid)
                    except Exception:               # noqa: BLE001
                        pass
            else:
                try:
                    self.c["upsert_user"](uid, join_ok=True, join_missing=[])
                except Exception:                   # noqa: BLE001
                    pass
            n += 1
        if n:
            self.log("join watch: %d users re-checked" % n)
        if len(self._watch_at) > 40000:             # keep the cooldown map bounded
            self._watch_at.clear()

    def start(self):
        """Idempotent: fleet_init().start() called twice used to spawn two of
        every loop -- double probing, double publishing."""
        if self._started:
            return self
        self._started = True
        self.running = True
        self.log("fleet: starting 路 health %d 路 proxy %s 路 publish %s" % (
            len(self.health), "yes" if self.proxy else "no",
            "on" if self.publish_on else "off"))
        for target, name in ((self._loop_sweep, "fleet"),
                             (self._loop_publish, "fleet-pub"),
                             (self._loop_join, "fleet-join"),
                             (self._loop_watch, "fleet-watch")):
            threading.Thread(target=target, name=name, daemon=True).start()
        if self.publish_on and self.jr_url:
            threading.Thread(target=self._stream_join, name="fleet-jrstream",
                             daemon=True).start()
        return self

    def stop(self):
        self.running = False
        self._started = False
        return self
