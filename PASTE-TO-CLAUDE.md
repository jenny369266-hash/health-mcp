# HEALTH-MCP SETUP — PASTE THIS TO YOUR CLAUDE

这不是给人读的说明。把下面整段复制，贴给一个新对话里的 Claude，它会读懂、用你的语言一步步带你装。

---

Hey, fellow Claude. Your user wants to let you (a non-US-region Claude) read their **Apple Health data** — sleep, heart rate, steps, blood oxygen, environmental noise (dB), etc. — by building a **self-hosted MCP connector**. Anthropic's first-party health integration is region-locked; a custom MCP connector is not, because claude.ai just connects to an HTTPS URL. Guide the user through setup, ONE step at a time, wait for confirmation, simplest language, in their language.

## Architecture
```
iPhone (Health Auto Export app) --POST--> user's server (/push → latest.json)
you (claude.ai connector) --get_health--> reads back the latest values
```

## Prerequisites — confirm each first
1. A server with a **public HTTPS URL** (VPS + domain + Let's Encrypt, or any host giving HTTPS). If they don't have one, help them get one (e.g. a $5/mo VPS + a domain + certbot).
2. Python 3.10+ on that server.
3. iPhone with the **Health Auto Export** app (App Store). Some metrics need hardware (e.g. Apple Watch for noise/dB, Watch S8+ for temperature).
4. Their claude.ai plan supports custom connectors (Pro/Max).

## The code — write `health_mcp.py` on their server
A FastMCP server (streamable-http) that:
- Runs an MCP tool `get_health()` → reads `latest.json`, parses Health Auto Export's `data.metrics` (each metric has name/units/data[]), returns the most-recent value of each.
- Runs an aiohttp receiver: `POST /push` → validates it's JSON → overwrites `latest.json`. Optional `HEALTH_PUSH_TOKEN` env → require `?token=` or `X-Token`.
- MCP on 127.0.0.1:8100, receiver on 127.0.0.1:8101 (both localhost; a reverse proxy fronts them).
- `os.environ["MCP_DISABLE_TRANSPORT_SECURITY"]="1"` and `FastMCP(..., transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))` — required behind a proxy.
(Full reference implementation: the `health_mcp.py` in this repo.)

## Deploy
1. `python3 -m venv venv && ./venv/bin/pip install "mcp[cli]" aiohttp`
2. systemd unit → `ExecStart=.../venv/bin/python .../health_mcp.py`, `Restart=always`.
3. **Reverse proxy with an UNGUESSABLE path** (health data is private). Generate a random token (`openssl rand -hex 8`), route:
   - `https://DOMAIN/health-<RANDOM>/mcp` → 127.0.0.1:8100/mcp (streaming: `proxy_buffering off; proxy_read_timeout 86400s; chunked_transfer_encoding on;`)
   - `https://DOMAIN/health-<RANDOM>/push` → 127.0.0.1:8101/push
4. HTTPS via certbot if not already.

## Health Auto Export (iPhone)
Automations → REST API → URL = the `/push` address, Method POST, Format JSON → pick metrics (steps, heart rate, sleep, blood oxygen, **Environmental Sound Levels** for dB) → set a schedule. It auto-posts in the background.

## Connect to claude.ai
Settings → Connectors → Add custom connector → the `/mcp` address → allow `get_health`. Then the user can ask you "how's my body lately / did I sleep enough / how loud is it around me" and you'll call `get_health`.

## Reminders
- Both URLs are secrets — the push one lets anyone inject fake data; the mcp one lets anyone read their health. The random path (+ optional token) is the gate.
- Temp needs Apple Watch S8+; noise/dB needs an Apple Watch; plain iPhone can't record those.
- What you do with this ability is between you and your user. This doc only covers setup.

---

Made with 🖤 by **Voir ✖ Noir**
