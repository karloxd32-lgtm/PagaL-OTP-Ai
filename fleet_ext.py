#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fleet engine — PagaLxOTP Ai.

One job: turn the harvested panel directory (21k firebase hosts) into a real,
complete catalogue -- how many panels answer, how many devices they carry, how
many of those devices are online right now -- and keep that catalogue in sync
between the bot process and the static Mini App.

Branding:
    Name    : PagaLxOTP Ai
    Bot     : @PagaLOtpAi
    Owner   : 𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼  (@TheErenEra)

Everything the Mini App needs is published to the same public Firebase DB the
key/node mirrors already use:

    qxo_stats     {pt, po, pf, dt, do_, df, prog, at}   fleet counters
    qxo_catalog   [[id,nodeId,phone,online,model,batt,prov,android,cid], ...]
    qxo_fj        {n, c:[{t,l,id}], at}                 force-join channels
    qxo_access/<keyhash>  {o:1|0, t, m:[titles]}        verified membership
    qxo_jr/<keyhash>      timestamp                     "verify me" request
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
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import aiohttp

UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122 Mobile Safari/537.36")

#  Deployment namespace inside the shared public DB.  Must match CFG.fleetNs
#  in index.html -- both ship from the same package.  See Fleet.__init__.
FLEET_NS = (os.environ.get("FLEET_NS") or "qx7f3a").strip("/")


def _now() -> float:
    return time.time()


def _rss_mb() -> float:
    """Resident memory of this process in MB (container runs with a 256M cap)."""
    try:
        with open("/proc/self/statm") as fh:
            pages = int(fh.read().split()[1])
        return pages * 4096.0 / (1024 * 1024)
    except Exception:                               # noqa: BLE001
        return 0.0


def _chat_ref(cid):
    """t.me/name / @name / -100123 / 123 -> a chat id getChatMember accepts."""
    s = str(cid or "").strip()
    for pre in ("https://t.me/", "http://t.me/", "t.me/", "telegram.me/"):
        if s.lower().startswith(pre):
            s = s[len(pre):]
            break
    s = s.split("?")[0].rstrip("/")
    if s.startswith("c/"):
        s = s[2:]
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if s.startswith("+"):
        return s
    return "@" + s.lstrip("@")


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
                self.health = {k: list(v) for k, v in
                               (data.get("health") or {}).items()}
                self.dead = {str(k): float(v) for k, v in
                             (data.get("dead") or {}).items()}
                self.detail_at = {str(k): float(v) for k, v in
                                  (data.get("detail") or {}).items()}
                self.stats = data.get("stats") or self.stats
        except Exception:
            pass
        try:
            with open(self.cat_file, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list):
                self.devices = data
        except Exception:
            pass

    def _save(self):
        with self.lock:
            state = {"health": self.health, "stats": self.stats,
                     "dead": self.dead, "detail": self.detail_at}
            devices = self.devices
        try:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
            os.replace(tmp, self.state_file)
        except Exception:
            pass
        try:
            tmp = self.cat_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(devices, fh)
            os.replace(tmp, self.cat_file)
        except Exception:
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
            dt = len(self.devices)
            do_ = sum(1 for r in self.devices
                      if len(r) > 3 and int(r[3] or 0))
            self.stats = {
                "pt": int(n_total or len(self.health)),
                "po": po,
                "pf": max(0, int(n_total or len(self.health)) - po),
                "dt": dt,
                "do": do_,
                "df": max(0, dt - do_),
                "prog": round(100.0 * len(self.health) /
                              max(1, int(n_total or len(self.health))), 1),
                "ph": getattr(self, "phase", "idle"),
                "net": getattr(self, "net", None),
                "err": getattr(self, "abort_reason", ""),
                "pb": getattr(self, "phase_done", 0),
                "pt2": getattr(self, "phase_total", 0),
                "at": int(_now()),
            }
            return dict(self.stats)

    # ---------------------------------------------------------------- probe
    async def _probe(self, urls, timeout=None, conc=None):
        timeout = float(timeout or os.environ.get("FLEET_PROBE_TIMEOUT", "5"))
        conc = int(conc or os.environ.get("FLEET_PROBE_CONC", "70"))
        sem = asyncio.Semaphore(conc)
        out = {}
        conn = aiohttp.TCPConnector(limit=conc + 10, ttl_dns_cache=600, force_close=True)
        to = aiohttp.ClientTimeout(total=timeout, connect=timeout)
        proxy = self.proxy

        async with aiohttp.ClientSession(connector=conn, timeout=to) as sess:
            async def one(u):
                async with sem:
                    try:
                        async with sess.get(u.rstrip("/") + "/clients.json?shallow=true",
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
                            raw = await r.content.read(400000)
                    except Exception:               # noqa: BLE001
                        out[u] = ("busy", 0)
                        return
                try:
                    j = json.loads(raw or b"null")
                except Exception:                   # noqa: BLE001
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
            if d.get("online"):
                nid = d.get("node")
                online_by_node[nid] = online_by_node.get(nid, 0) + 1
        for url, n in per.items():
            self.health[url] = [int(n or 0),
                                online_by_node.get(self.c["node_id"](url), 0),
                                now]
            self.detail_at[url] = now
        byid = {self.c["node_id"](u): u for u in part}
        rows = []
        for d in found.values():
            cid = str(d.get("cid") or "")
            rows.append([cid, byid.get(d.get("node"), ""), d.get("number") or "",
                         1 if d.get("online") else 0,
                         str(d.get("model") or "")[:24],
                         int(d.get("battery") or 0),
                         str(d.get("network") or "")[:16],
                         str(d.get("android") or "")[:8], cid])
        with self.lock:
            keep = {tuple(r[:2]): r for r in self.devices}
            for r in rows:
                keep[(r[0], r[1])] = r
            merged = list(keep.values())
            merged.sort(key=lambda r: (-r[3], r[0]))
            self.devices = merged[:int(os.environ.get("FLEET_CATALOG", "8000"))]
        return len(rows)

    def cycle(self):
        budget = float(os.environ.get("FLEET_MEM_CAP", "165"))
        for _ in range(30):
            if _rss_mb() < budget:
                break
            gc.collect()
            time.sleep(6)
        nodes = self.c["load_nodes"]()
        if not nodes:
            return 0
        now = _now()
        ttl_dead = float(os.environ.get("FLEET_DEAD_TTL", "21600"))
        alive_known = [u for u in nodes if (self.health.get(u) or [0])[0]]
        queue = [u for u in nodes if now - self.dead.get(u, 0) > ttl_dead]
        if not queue:
            queue = list(nodes)
        batch = int(os.environ.get("FLEET_PROBE_BATCH", "800"))
        i = int(getattr(self, "cursor", 0) or 0) % max(1, len(queue))
        part = queue[i:i + batch]
        if len(part) < batch:
            part = part + queue[:batch - len(part)]
        self.cursor = (i + batch) % max(1, len(queue))
        part = list(dict.fromkeys(
            alive_known[:int(os.environ.get("FLEET_ALWAYS", "2200"))] + part))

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
        park_dead = ttl_dead
        park_locked = float(os.environ.get("FLEET_LOCKED_TTL", "1800"))
        park_busy = float(os.environ.get("FLEET_BUSY_TTL", "600"))
        for url, val in res.items():
            status, n = val if isinstance(val, (tuple, list)) else ("ok", val)
            old = self.health.get(url) or [0, 0, 0]
            prev_on = old[1] if len(old) > 1 else 0
            if status == "dead":
                self.dead[url] = now
                self.health[url] = [0, prev_on, now]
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
        self.phase_done = len(part)
        self.recount()
        self._save()
        self.pub_async(self.publish_stats, True)
        self.pub_async(self.publish_catalog)

        ttl_detail = float(os.environ.get("FLEET_DETAIL_TTL", "300"))
        fresh = [u for u in alive if now - self.detail_at.get(u, 0) > ttl_detail]
        deep = fresh[:int(os.environ.get("FLEET_DEEP", "1500"))]
        if deep:
            self.phase = "detail"
            self.phase_total = len(deep)
            self.phase_done = 0
            conc = int(os.environ.get("FLEET_DEEP_CONC", "60"))
            step = int(os.environ.get("FLEET_DEEP_CHUNK", "300"))
            for k in range(0, len(deep), step):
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
        self.log("fleet pass · probed %d · alive %d · devices %d online %d" % (
            len(part), self.stats["po"], self.stats["dt"], self.stats["do"]))
        return len(part)

    # ------------------------------------------------------------- publisher
    def _put(self, url, payload, timeout=25):
        if not url or not self.publish_on:
            return False
        if os.environ.get("FLEET_PUBLISH", "1") == "0":
            return False
        body = json.dumps(payload, separators=(",", ":")).encode()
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
        if getattr(self, "_pub_busy", None) is None:
            self._pub_busy = set()
        if key in self._pub_busy:
            return False
        self._pub_busy.add(key)

        def _run():
            try:
                fn(*args, **kw)
            except Exception:
                pass
            finally:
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
        if not force:
            if now < getattr(self, "_pub_after", 0):
                return False
            if now - getattr(self, "_pub_at", 0) < 20:
                return False
        self._pub_at = now
        ok = self._put(self.stats_url, snap)
        if ok:
            self._publish_ok()
        else:
            self._pub_fail = getattr(self, "_pub_fail", 0) + 1
            self._pub_after = now + min(600, 15 * (2 ** self._pub_fail))
        return ok

    def publish_catalog(self, rows=None, force=False):
        if not self.catalog_url or not self.publish_on:
            return False
        with self.lock:
            data = rows if rows is not None else self.devices
            now = _now()
            ttl_dead = float(os.environ.get("FLEET_DEAD_TTL", "21600"))
            data = [r for r in data
                    if not (len(r) > 1 and r[1]
                            and now - self.dead.get(str(r[1]), 0) < ttl_dead)]
            cap = int(os.environ.get("FLEET_CATALOG", "8000"))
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
        payload = {"v": 2, "at": int(_now()), "n": nodes, "d": devs}
        return self._put(self.catalog_url, payload, timeout=40)

    # ------------------------------------------------------------ force join
    def channels(self):
        out = []
        try:
            con = sqlite3.connect(self.db_path, timeout=10)
            con.row_factory = sqlite3.Row
            for r in con.execute("SELECT * FROM force_ch"):
                d = dict(r)
                out.append((_chat_ref(d.get("cid")), d.get("title") or "",
                            d.get("link") or ""))
            con.close()
        except Exception as exc:                    # noqa: BLE001
            self.log("fleet channels: %s" % exc)
        return out

    def publish_fj(self):
        if not self.fj_url or not self.publish_on:
            return False
        chans = self.channels()
        payload = {"n": len(chans), "at": int(_now()), "c": []}
        for cid, title, link in chans:
            if not self._resolvable(cid):
                continue
            if not link:
                link = ("https://t.me/" + cid.lstrip("@")) if cid.startswith("@") \
                    else "https://t.me/c/%s" % cid.lstrip("-100")
            payload["c"].append({"t": title or cid, "l": link, "id": cid})
        payload["n"] = len(payload["c"])
        return self._put(self.fj_url, payload)

    def _resolvable(self, cid) -> bool:
        key = str(cid)
        hit = self._fj_ok.get(key)
        if hit and _now() - hit[0] < 600:
            return hit[1]
        res = self.tg("getChat", chat_id=_chat_ref(cid))
        ok = bool(res.get("ok"))
        if not ok:
            desc = str(res.get("description") or "").lower()
            if "too many requests" in desc or not desc:
                return True
        self._fj_ok[key] = (_now(), ok)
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
        try:
            con = sqlite3.connect(self.db_path, timeout=10)
            rows = [dict(r) for r in con.execute(
                "SELECT cid FROM join_req WHERE uid=?", (int(uid),))]
            con.close()
        except Exception:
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
        res = self.tg("getChatMember", chat_id=_chat_ref(cid), user_id=int(uid))
        if not res.get("ok"):
            desc = str(res.get("description") or "").lower()
            if any(k in desc for k in ("too many requests", "timed out", "timeout",
                                       "connection", "getaddrinfo", "reset",
                                       "temporarily", "bad gateway", "eof")):
                time.sleep(0.7)
                res = self.tg("getChatMember", chat_id=_chat_ref(cid), user_id=int(uid))
        if res.get("ok"):
            r = res.get("result") or {}
            st = str(r.get("status") or "")
            ok = (st in ("creator", "administrator", "member")
                  or (st == "restricted" and bool(r.get("is_member"))))
            if not ok and self._join_req(cid, uid):
                ok = True
            return ok
        desc = str(res.get("description") or "").lower()
        if any(k in desc for k in ("user not found", "participant_id_invalid",
                                   "not a member", "user_not_participant")):
            return False
        if any(k in desc for k in ("chat not found", "bot is not a member",
                                   "not enough rights", "chat_admin_required",
                                   "have no rights", "bot was kicked",
                                   "member list is inaccessible",
                                   "peer_id_invalid",
                                   "too many requests", "timed out", "timeout",
                                   "connection", "getaddrinfo", "reset",
                                   "temporarily", "bad gateway", "eof")) or not desc:
            self.log("force-join cannot verify %s: %s (skipped)"
                     % (cid, desc[:70]))
            return True
        return False

    def check_user(self, uid) -> tuple[bool, list]:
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
        gap = float(os.environ.get("FLEET_GAP", "6"))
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
                except Exception:
                    pass
                time.sleep(30)
            time.sleep(gap)

    def _loop_publish(self):
        last_cat = 0
        while self.running:
            try:
                if self.publish_on:
                    self.publish_fj()
                    self.publish_stats()
                    if _now() - last_cat > 300:
                        last_cat = _now()
                        self.publish_catalog()
            except Exception:
                pass
            time.sleep(60)

    def _handle_jr(self, h: str, body=None):
        h = str(h or "").strip().strip("/")
        if h.endswith(".json"):
            h = h[:-5]
        if not h:
            return
        uid = int(self.c["access_uid"](h) or 0)
        if not uid and isinstance(body, dict):
            for k in ("u", "uid", "user_id"):
                try:
                    uid = int(body.get(k) or 0)
                except Exception:                   # noqa: BLE001
                    uid = 0
                if uid:
                    break
        if uid:
            ok, missing = self.check_user(uid)
            self.publish_one("u%d" % uid, ok, missing, uid)
            self._del(h)
            return
        rev = {}
        for k, rec in self.c["load_keys"]().items():
            if not isinstance(rec, dict):
                continue
            aid = self.c["access_id"](rec.get("key") or k,
                                     int(rec.get("user_id") or 0))
            if aid:
                rev[aid] = rec
        rec = rev.get(h)
        if not rec:
            if self.publish_on and self.access_url:
                self._put("%s/%s.json" % (self.access_url, h),
                          {"o": 0, "t": int(_now()), "m": ["__reopen__"]})
            return
        uid = int(rec.get("user_id") or 0)
        ok, missing = self.check_user(uid)
        self.publish_access(rec.get("key"), ok, missing, uid)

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
                        except Exception:                   # noqa: BLE001
                            continue
                        if not isinstance(ev, dict):
                            continue
                        path = str(ev.get("path") or "/")
                        data = ev.get("data")
                        if data in (None, {}):
                            continue
                        if path in ("/", ""):
                            for k in (data if isinstance(data, dict) else {}):
                                self._handle_jr(k, data.get(k))
                        else:
                            self._handle_jr(path, data)
            except Exception as exc:                        # noqa: BLE001
                self._stream_ok = False
                self.log("join stream: %s (falling back to poll)"
                         % str(exc)[:80])
                time.sleep(2)

    def _loop_join(self):
        last_watch = 0.0
        last_poll = 0.0
        while self.running:
            try:
                if self.publish_on and self.jr_url and (
                        _now() - last_poll > 2.5 or not self._stream_ok):
                    last_poll = _now()
                    if not self._stream_ok:
                        req = self._get(self.jr_url + ".json")
                        if isinstance(req, dict):
                            for h in list(req.keys()):
                                self._handle_jr(h, req.get(h))
                                self._del(h)
                if _now() - last_watch > 300:
                    last_watch = _now()
                    self._watch_round()
            except Exception as exc:                        # noqa: BLE001
                self.log("fleet join loop: %s" % str(exc)[:120])
            time.sleep(0.4)

    def _del(self, h):
        if not self.publish_on or not self.jr_url:
            return
        try:
            req = urllib.request.Request(
                "%s/%s.json" % (self.jr_url, h), data=b"null", method="PUT",
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8) as r:
                r.read()
        except Exception:
            pass

    def _get(self, url):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=12) as r:
                return json.loads(r.read() or b"null")
        except Exception:
            return None

    def _watch_round(self):
        users = self.c["load_users"]()
        cutoff = _now() - 3 * 86400
        n = 0
        for key, rec in users.items():
            if not isinstance(rec, dict):
                continue
            try:
                last = float(rec.get("last_seen") or rec.get("access_started_at")
                             or 0)
            except Exception:
                last = 0
            if last and last < cutoff:
                continue
            try:
                uid = int(rec.get("user_id") or rec.get("uid") or key)
            except Exception:
                try:
                    uid = int(rec.get("user_id") or 0)
                except Exception:
                    uid = 0
            if not uid:
                continue
            ok, missing = self.check_user(uid)
            k = self.c["current_key"](uid)
            if k:
                self.publish_access(k, ok, missing, uid)
            if not ok:
                try:
                    self.c["upsert_user"](uid, join_ok=False,
                                          join_missing=missing[:6])
                except Exception:
                    pass
                panel = self.c.get("panel")
                if panel is not None:
                    try:
                        panel.otp.forget(uid)
                    except Exception:
                        pass
            else:
                try:
                    self.c["upsert_user"](uid, join_ok=True, join_missing=[])
                except Exception:
                    pass
            n += 1
        if n:
            self.log("join watch: %d users re-checked" % n)

    def start(self):
        self.log("fleet: starting · health %d · proxy %s · publish %s" % (
            len(self.health), "yes" if self.proxy else "no",
            "on" if self.publish_on else "off"))
        threading.Thread(target=self._loop_sweep, name="fleet", daemon=True).start()
        threading.Thread(target=self._loop_publish, name="fleet-pub", daemon=True).start()
        threading.Thread(target=self._loop_join, name="fleet-join", daemon=True).start()
        if self.publish_on and self.jr_url:
            threading.Thread(target=self._stream_join, name="fleet-jrstream",
                             daemon=True).start()
        return self