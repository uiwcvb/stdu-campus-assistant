from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from threading import Thread
from pathlib import Path

from .api.router import router
from .core.config import get_settings
from .core.database import Base, engine
from .services.warmup import warmup_recent_bindings


settings = get_settings()
Base.metadata.create_all(bind=engine)


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name)

    @app.middleware("http")
    async def block_sensitive_probe_paths(request, call_next):
        path = request.url.path.lower()
        if (
            path.endswith("/.env")
            or "/.env" in path
            or path.endswith("/.git/config")
            or path.endswith("/wp-config.php")
            or path.endswith("/phpinfo.php")
        ):
            return PlainTextResponse("not found", status_code=404)
        return await call_next(request)

    app.include_router(router)
    static_dir = Path(__file__).resolve().parents[1] / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.on_event("startup")
    def start_background_warmup() -> None:
        Thread(target=warmup_recent_bindings, daemon=True).start()

    return app


app = create_app()
