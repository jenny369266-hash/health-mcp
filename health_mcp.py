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
        last = data[-1]  # 最近一个采样点
        date = last.get("date", "")
        if "qty" in last:
            val = str(last["qty"])
        else:
            parts = [f"{k} {last[k]}" for k in ("Avg", "Min", "Max") if k in last]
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


def make_receiver() -> web.Application:
    app = web.Application(client_max_size=20 * 1024 * 1024)
    app.router.add_post("/push", handle_push)
    app.router.add_post("/", handle_push)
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
