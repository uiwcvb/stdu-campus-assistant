from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.config import get_settings
from ..dependencies import client_from_openid


router = APIRouter()
settings = get_settings()


@router.get("/")
def index() -> dict:
    return {"name": settings.app_name, "status": "ok"}


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@router.get("/grade/all")
def grade_all(openid: str, db: Session = Depends(get_db)):
    client = client_from_openid(db, openid)
    return {"items": client.get_all_grades()}


@router.get("/schedule/today-tomorrow")
def schedule_today_tomorrow(openid: str, db: Session = Depends(get_db)):
    client = client_from_openid(db, openid)
    return {"items": client.get_today_tomorrow_schedule(settings.timezone)}
