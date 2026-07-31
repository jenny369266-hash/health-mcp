"""
health-mcp — 把 Apple 健康数据接给 Claude（不限地区）的自建 MCP 连接器。

数据流：iPhone(Health Auto Export App) --POST--> 本服务(/push 收下存成 latest.json)
        Claude(claude.ai 连接器) --get_health--> 读回最近一次的各项数值

绕开 Anthropic 官方健康功能的地区限制：这是你自己的 MCP 连接器，claude.ai 只是连一个
HTTPS 网址，不管你在哪个区。代码里没有任何硬编码密钥；请用「不可猜的反代路径」+（可选）
HEALTH_PUSH_TOKEN 保护端点（见 README）。
"""
import os
import json
import asyncio
import datetime
from pathlib import Path

os.environ["MCP_DISABLE_TRANSPORT_SECURITY"] = "1"

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from aiohttp import web

BASE = Path(__file__).parent
STORE = BASE / "latest.json"
# 可选：设了它，则 /push 必须带 ?token=... 或 X-Token 头，多一层防护
PUSH_TOKEN = os.environ.get("HEALTH_PUSH_TOKEN", "")
MCP_PORT = int(os.environ.get("HEALTH_MCP_PORT", "8100"))
RECV_PORT = int(os.environ.get("HEALTH_RECV_PORT", "8101"))

mcp = FastMCP(
    "health-mcp",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


# 累积型指标：取「当天所有采样之和」＝今天总数，而不是最近一小段的增量
CUMULATIVE = {
    "step_count", "walking_running_distance", "running_distance", "active_energy",
    "basal_energy_burned", "apple_exercise_time", "apple_stand_time", "flights_climbed",
    "push_count", "time_in_daylight", "apple_stand_hour", "dietary_water",
    "distance_cycling", "distance_swimming", "swimming_stroke_count", "dietary_energy",
}


def _num(x):
    try:
        f = float(x)
    except Exception:
        return x
    return int(round(f)) if abs(f) >= 10 else round(f, 2)


def _day_sum(data):
    """把与「最近一天」同日的采样 qty 加总 = 当天总数"""
    day = str(data[-1].get("date", ""))[:10]
    tot = 0.0
    for p in data:
        if str(p.get("date", ""))[:10] == day and "qty" in p:
            try:
                tot += float(p["qty"])
            except Exception:
                pass
    return tot, day


def _fmt(raw: dict):
    """Health Auto Export 格式：{"data":{"metrics":[{name,units,data:[{date,qty|Avg|Min|Max}]}]}}"""
    try:
        metrics = raw["data"]["metrics"]
    except Exception:
        return None
    lines = []
    for m in metrics:
        name = m.get("name", "?")
        units = m.get("units", "")
        data = m.get("data") or []
        if not data:
            continue
        last = data[-1]
        date = last.get("date", "")

        # 睡眠：格式化成人话
        if name == "sleep_analysis" and isinstance(last, dict) and "totalSleep" in last:
            parts = [f"{label}{round(float(last[k]), 1)}"
                     for k, label in (("deep", "深睡"), ("core", "核心"), ("rem", "REM"), ("awake", "清醒"))
                     if k in last]
            lines.append(f"· 睡眠: 共 {round(float(last['totalSleep']), 1)} 小时"
                         f"（{' '.join(parts)}）  ({str(last.get('sleepEnd', date))[:10]})")
            continue

        # 累积型：当天总数
        if name in CUMULATIVE:
            tot, day = _day_sum(data)
            lines.append(f"· {name}: {_num(tot)} {units}（{day} 当日累计）")
            continue

        # 当下型：取最近一个采样
        if "qty" in last:
            val = _num(last["qty"])
        else:
            parts = [f"{k} {_num(last[k])}" for k in ("Avg", "Min", "Max") if k in last]
            val = " / ".join(parts) if parts else json.dumps(
                {k: v for k, v in last.items() if k != "date"}, ensure_ascii=False)
        lines.append(f"· {name}: {val} {units}  ({date})")
    return lines


@mcp.tool(
    name="get_health",
    description="读取用户 iPhone/Apple Watch 最近推送的健康数据（睡眠、心率、步数、血氧、环境噪音分贝等），返回每项最近一次的值。",
)
async def get_health() -> str:
    if not STORE.exists():
        return "还没收到健康数据——请确认 Health Auto Export 已配置推送地址并至少跑过一次。"
    try:
        raw = json.loads(STORE.read_text(encoding="utf-8"))
    except Exception as e:
        return f"读取失败: {e}"
    lines = _fmt(raw)
    mtime = datetime.datetime.fromtimestamp(STORE.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    if not lines:
        return f"收到数据（{mtime}）但非标准格式，原始前 1500 字：\n" + json.dumps(raw, ensure_ascii=False)[:1500]
    return f"最近健康数据（更新于 {mtime}）：\n" + "\n".join(lines)


async def handle_push(request: web.Request):
    if PUSH_TOKEN and request.query.get("token") != PUSH_TOKEN and request.headers.get("X-Token") != PUSH_TOKEN:
        return web.Response(text="unauthorized", status=401)
    try:
        body = await request.read()
        json.loads(body.decode("utf-8"))  # 校验是合法 JSON
        STORE.write_bytes(body)
        return web.json_response({"status": "ok", "bytes": len(body)})
    except Exception as e:
        return web.Response(text=str(e), status=400)


async def handle_summary(request: web.Request):
    """只读 REST：把 get_health 的同一份摘要给别的服务用（例如你自己的后端）。"""
    if PUSH_TOKEN and request.query.get("token") != PUSH_TOKEN and request.headers.get("X-Token") != PUSH_TOKEN:
        return web.Response(text="unauthorized", status=401)
    if not STORE.exists():
        return web.json_response({"ok": False, "text": "", "reason": "no data yet"})
    try:
        raw = json.loads(STORE.read_text(encoding="utf-8"))
    except Exception as e:
        return web.json_response({"ok": False, "text": "", "reason": str(e)})
    lines = _fmt(raw) or []
    updated = datetime.datetime.fromtimestamp(STORE.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    return web.json_response({"ok": True, "updated": updated, "text": "\n".join(lines)})


def make_receiver() -> web.Application:
    app = web.Application(client_max_size=20 * 1024 * 1024)
    app.router.add_post("/push", handle_push)
    app.router.add_post("/", handle_push)
    app.router.add_get("/summary", handle_summary)
    return app


if __name__ == "__main__":
    import threading

    def run_recv():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        runner = web.AppRunner(make_receiver())
        loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, "127.0.0.1", RECV_PORT)
        loop.run_until_complete(site.start())
        print(f"health receiver on 127.0.0.1:{RECV_PORT}", flush=True)
        loop.run_forever()

    threading.Thread(target=run_recv, daemon=True).start()
    mcp.settings.host = "127.0.0.1"
    mcp.settings.port = MCP_PORT
    print(f"health-mcp on 127.0.0.1:{MCP_PORT}/mcp", flush=True)
    mcp.run(transport="streamable-http")
