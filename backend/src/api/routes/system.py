from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.config import get_settings
from ...qq.service import get_qq_share_url
from ...services.feedback import create_feedback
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


@router.get("/exam/all")
def exam_all(openid: str, db: Session = Depends(get_db)):
    client = client_from_openid(db, openid)
    return {"items": client.get_exam_schedule()}


@router.get("/credit/summary")
def credit_summary(openid: str, db: Session = Depends(get_db)):
    client = client_from_openid(db, openid)
    return client.get_credit_summary()


@router.get("/classroom/empty")
def empty_classroom(
    openid: str,
    campus: str = Query(default=""),
    day_offset: int = Query(default=0, ge=0, le=1),
    section: str = Query(default=""),
    db: Session = Depends(get_db),
):
    client = client_from_openid(db, openid)
    section_codes = None
    section_label = ""
    if section:
        from ...wechat.service import format_empty_classroom_section_label, parse_section_codes

        section_codes = parse_section_codes(section)
        section_label = format_empty_classroom_section_label(section_codes)
    return client.get_empty_classroom_hint(
        campus=campus,
        day_offset=day_offset,
        section_codes=section_codes,
        section_label=section_label,
    )


@router.post("/feedback")
def submit_feedback(openid: str, content: str, db: Session = Depends(get_db)):
    entry = create_feedback(db, openid=openid, content=content.strip())
    return {"ok": True, "id": entry.id}


@router.get("/qq/share-link")
def qq_share_link(source: str = ""):
    return get_qq_share_url(callback_data=source)
