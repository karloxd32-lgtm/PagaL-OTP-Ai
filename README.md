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
| `rich_ui.py` | Native rich messages (`sendRichMessage`): headings, tables, `<details>`, photo banner |
| `rich_ext.py` | The `/rich` tutorial tour |
| `index.html` | The Mini App — single file, no build step |
| `assets/banner.jpg` | Banner picture used by the rich message layer (top of every message) |
| `requirements.txt` | `flask`, `aiohttp` — that is the whole dependency list |

---

## 2. Run it

```bash
python3 -m pip install -r requirements.txt
PORT=8081 python3 app.py