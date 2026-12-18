"""FastAPI entrypoint mounting REST APIs, native MCP server, and static Web UI."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from app import config, db
from app.routers import publish
from app.mcp_server import McpBearerAuthApp, mcp_http_app, mcp_server
from app.routers import files, memory, nodes, sync, system, webdav_gateway, workspace
from app.services import discovery, monitor, sync_engine


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    await publish.recover()
    db.auto_register_fnos_volumes()

    monitor_task = asyncio.create_task(monitor.monitor_loop())
    scheduler_task = asyncio.create_task(sync_engine.scheduler_loop())
    try:
        async with mcp_server.session_manager.run():
            yield
    finally:
        for task in (monitor_task, scheduler_task):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="LAN NAS Hub",
    description="飞牛 fnOS 与局域网存储管理 & AI MCP 文件中枢",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(system.router)
app.include_router(nodes.router)
app.include_router(files.router)
app.include_router(publish.router)
app.include_router(sync.router)
app.include_router(memory.router)
app.include_router(workspace.router)
app.include_router(webdav_gateway.api_router)
app.include_router(webdav_gateway.dav_router)

mcp_asgi = McpBearerAuthApp(mcp_http_app)
app.router.routes.append(Route("/mcp", mcp_asgi, include_in_schema=False))
app.mount("/mcp", mcp_asgi)
app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(config.STATIC_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn

    ips = discovery.get_lan_ips()
    print("=" * 56)
    print("LAN NAS Hub 正在启动...")
    print(f"本机访问: http://127.0.0.1:{config.PORT}")
    for ip in ips:
        print(f"局域网访问: http://{ip}:{config.PORT}")
        print(f"MCP 地址:   http://{ip}:{config.PORT}/mcp")
    print("=" * 56)
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, reload=False)
