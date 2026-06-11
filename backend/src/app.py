from fastapi import FastAPI

from .api.router import router
from .core.config import get_settings
from .core.database import Base, engine


settings = get_settings()
Base.metadata.create_all(bind=engine)


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name)
    app.include_router(router)
    return app


app = create_app()
