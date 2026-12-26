"""One service: REST API, MCP server at /mcp, and the Genie web app."""
import asyncio
import contextlib
import logging

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import api, commerce, config
from .agent.genie import Genie
from .db import init_db
from .mcp_server import build_mcp, mcp_http_app
from .seed import seed

CSP = "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"


async def _simulator():
    while True:
        await asyncio.sleep(2)
        try:
            commerce.advance_all()
        except Exception:
            logging.getLogger("simulator").exception("tick failed")


def create_app(database_url: str | None = None, llm_transport=None) -> FastAPI:
    init_db(database_url)
    seed()
    mcp = build_mcp()
    mcp_app = mcp_http_app(mcp)

    @contextlib.asynccontextmanager
    async def lifespan(_):
        async with mcp.session_manager.run():
            task = asyncio.create_task(_simulator())
            try:
                yield
            finally:
                task.cancel()

    app = FastAPI(title="Twiggy Commerce API", version="1.0.0", lifespan=lifespan)
    app.state.genie = Genie(app, llm_transport)
    app.include_router(api.router)

    @app.exception_handler(commerce.CommerceError)
    async def commerce_error(_: Request, exc: commerce.CommerceError):
        status = 404 if exc.code == "NOT_FOUND" else 409
        return JSONResponse({"code": exc.code, "detail": exc.message}, status_code=status)

    @app.get("/healthz")
    def health():
        return {"ok": True, "agent": app.state.genie.mode}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(config.ROOT / "web" / "index.html", headers={"Content-Security-Policy": CSP})

    app.mount("/static", StaticFiles(directory=config.ROOT / "web"), name="static")
    app.mount("/", mcp_app)  # serves /mcp and its OAuth protected-resource metadata
    return app
