# PagaLxOTP Ai — Premium v12

Telegram bot + Mini App for OTP / SMS node access, with a licence-key engine,
a full admin console and automatic database backups.

- Project Name: **PagaLxOTP Ai**
- Bot Username: **@PagaLOtpAi**
- Owner Name: **𝙏𝙃𝙀 𝙀𝙍𝙀𝙉 𝙀𝙍𝘼**
- Owner Username: **@TheErenEra**
- Primary Owner ID: **8174936562**

---

## 1. What is in this package

| File | What it does |
|---|---|
| `app.py` | Bot (raw Bot API over HTTP), Flask REST API, key engine, node scanner, premium emoji layer, automatic backup + restore |
| `admin_ext.py` | Full admin console (users, keys, broadcast, force-join, backup, panels, redeem codes, settings, logs, extra admins) |
| `otp_ext.py` | OTP suite (user cards, key cards, sessions, SMS logs, force-join channels, tickets, audit) |
| `fleet_ext.py` | Fleet engine — sweeps the harvested panel directory and mirrors the catalogue to the Mini App |
| `rich_ui.py` | Native rich messages (`sendRichMessage`): headings, tables, `<details>`, photo banner — with a plain-HTML fallback tier |
| `rich_ext.py` | The `/rich` tutorial tour |
| `index.html` | The Mini App — single file, no build step |
| `requirements.txt` | `flask`, `aiohttp` — that is the whole dependency list |

Everything else the modules use is Python standard library
(`asyncio`, `sqlite3`, `urllib`, `zipfile`, `hashlib`, `hmac`, `html`, `re`, …).

---

## 2. Run it

```bash
python3 -m pip install -r requirements.txt
export BOT_TOKEN="123456:ABC..."      # required, nothing runs without it
PORT=8081 python3 app.py
```

`PORT` defaults to **8080**. `main()` then:

1. loads the bot username, applies a pending factory reset, seeds built-in nodes,
2. starts the scanner, the fleet engine, the mirror backfill, the node-mirror
   worker and the backup worker — each its own daemon thread,
3. starts the Flask web server (Mini App + `/api/*`) in a background thread,
4. blocks on the bot's polling loop.

One failing worker does not take the bot down. `fleet_init()` failing only
disables fleet mode, and a missing `index.html` is logged as a warning rather
than a crash.

Command-line flags:

```bash
python3 app.py --web              # Mini App + API only, no bot polling
python3 app.py --bot              # bot only, no web server
python3 app.py --nodes dump.txt   # import nodes from a text dump, then exit
```

---

## 3. Configuration

All configuration is environment variables. Defaults are the ones baked into the
code; anything you leave out falls back to them.

| Variable | Default | Meaning |
|---|---|---|
| `BOT_TOKEN` | `YOUR_BOT_TOKEN_HERE` | Bot token. Must be set. |
| `PORT` | `8080` | Flask listen port (Mini App + REST API). |
| `OWNER_ID` | `8174936562` | Primary owner Telegram ID. |
| `OWNER_IDS` | *(empty)* | Extra owner IDs, comma-separated. |
| `BOT_USERNAME` | `PagaLOtpAi` | Username without `@`, used in links. |
| `SUPPORT_USER` | `@TheErenEra` | Support contact shown on the support screen. |
| `DATA_DIR` | `./data` | SQLite DB, JSON stores, `ui.json`, backup zips. |
| `MINIAPP_URL` | *(empty)* | Public URL of the Mini App, also `…/banner.jpg`. |
| `WEBAPP_URL` | *(empty)* | Web App URL used in `web_app` buttons. |
| `OPEN_APP_URL` | *(empty)* | Custom "open app" deep link. |
| `PUBLIC_URL` | *(empty)* | Public base URL of this service. |
| `APP_FALLBACK_URL` | *(empty)* | Fallback Mini App URL. |
| `BANNER_URL` | `MINIAPP_URL/banner.jpg`, else `https://banner8174936562.web.zaka.live/` | Top-of-message banner picture. |
| `BACKUP_HOURS` | `3` | Hours between automatic backups (minimum `0.25`). |
| `SCAN_INTERVAL` | `600` | Seconds between node sweep rounds. |
| `SCAN_CONCURRENCY` | `6` | Parallel node scans. |
| `NODE_TIMEOUT` | `9` | Per-node timeout, seconds. |
| `NODE_SYNC_SECONDS` | `20` | Node mirror sync period. |
| `MAX_NODES` | `30000` | Hard cap on stored nodes. |
| `MAX_SCAN_NODES` | `600` | Nodes scanned per round. |
| `MAX_PER_NODE` | `400` | Numbers kept per node. |
| `MAX_DEVICES` | `12000` | Device cap. |
| `SMS_LIMIT` | `60` | Messages pulled per SMS fetch. |
| `FREE_HOURS` | `3` | Trial window for new users. |
| `REF_BONUS_MINUTES` | `30` | Referral bonus time. |
| `FORCE_JOIN_TTL` | `900` | Force-join verification cache, seconds. |
| `FORCE_JOIN_RECHECK` | `30` | Re-check interval for force-join. |
| `VERIFY_TTL` | `21600` | Verification token lifetime, seconds. |
| `VERIFY_CONCURRENCY` | `16` | Parallel verifications. |
| `KEY_MIRROR` | *(empty)* | Remote key-mirror endpoint. |
| `NODE_MIRROR` | *(empty)* | Remote node-mirror endpoint. |
| `FIREBASE_ROOT` | *(empty)* | Firebase mirror root. |
| `FLEET_NS` | `qx7f3a` | Fleet namespace. |
| `FLEET_SWEEP` | `1` | `0` disables the fleet sweep. |
| `FLEET_WATCH` | `1` | `0` disables the fleet watcher. |
| `FLEET_PUBLISH` | `0` | `1` enables publishing the fleet catalogue. |

Every mirror target is optional: with none set, the bot runs fully local and all
mirror workers idle.

---

## 4. Data and backups

Everything lives under `DATA_DIR` (`./data` by default):

- `panel.db` — SQLite database (users, keys, sessions, SMS, tickets, audit).
- `nodes.json`, `keys.json`, `users.json` — fast JSON stores.
- `ui.json` — premium-emoji support flags, learned at runtime.
- `backups/` — snapshots, named `PagaLxOTP-DB-<label>-<YYYYmmdd-HHMMSS>.zip`.

`build_backup_zip()` packages every member of `BACKUP_MEMBERS` plus a small
manifest. The backup worker runs every `BACKUP_HOURS` (default 3h, minimum 15 min)
and sends the zip to the configured owner IDs with a caption block;
`run_backup_now()` does the same on demand from the admin console.

Restore does not need shell access: the owner sends a snapshot `.zip` to the bot,
`restore_backup()` unpacks it into `DATA_DIR` and rebuilds the JSON stores. Only
owners are accepted, and anything that is not a `.zip` is ignored.

---

## 5. Mini App and REST API

`index.html` is served by Flask and needs no build step. Routes:

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness probe. |
| `GET` | `/api/nodes` | Node catalogue for the Mini App. |
| `POST` | `/api/verify` | Verify a key / session. |
| `GET` | `/api/me` | Current user profile, quota, devices. |
| `GET` | `/api/stats` | Aggregate counters. |
| `GET` | `/api/devices` | Device list. |
| `POST` | `/api/generate` | Issue a key / number. |
| `GET` | `/api/sms` | SMS log, paged by `SMS_LIMIT`. |
| `POST` | `/api/refresh` | Force a refresh / resync. |

`OPTIONS /api/<path>` answers CORS preflight for all of the above.

---

## 6. Rich messages

`rich_ui.py` sends through `sendRichMessage` with `<h1>`–`<h5>`, `<table>`,
`<details>`, `<blockquote>`, `<mark>`, `<footer>` and an `<img>` banner.

It runs in tiers so a message is never lost:

1. **Rich** — `sendRichMessage`, full blocks, real inline buttons.
2. **Plain HTML** — `sendMessage` with `parse_mode=HTML`. `<details>` becomes a
   bold summary line plus its body, `<blockquote>` becomes italics, tables turn
   into bullet lines, headings into bold.
3. **Text** — no entities at all, guaranteed delivery (OTP codes land even if
   every markup path fails).

A missing method or a permanent API error drops the transport one tier for good;
a transient failure does not. `editMessageText` is used when a panel is updated,
and `sendRichMessage` otherwise.

---

## 7. Notes

- Custom emoji in **message text** require a bot with a Fragment username; in
  **inline buttons** they render for any bot. Entity offsets are computed in
  UTF-16 code units, so a fallback to plain unicode drops in without shifting
  later entities.
- SQLite connections are opened per call with a short `timeout=` and closed again;
  nothing holds a global connection across the asyncio loop.
- `app.py` imports `rich_ext`, `rich_ui`, `admin_ext`, `fleet_ext` inside
  `try/except` — a missing module disables that feature instead of crashing the
  bot, but the feature really will be off.
