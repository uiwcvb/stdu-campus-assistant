from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ...core.config import get_settings
from ...core.database import get_db
from ...schemas import BindRequest, BindResponse
from ...services.bindings import get_binding, upsert_binding
from ...services.stdu_client import STDUClient
from ...wechat.service import bind_page_html, format_grades_text, format_schedule_text
from ..dependencies import client_from_openid


router = APIRouter(tags=["pages"])
settings = get_settings()


@router.get("/grade-page", response_class=HTMLResponse)
def grade_page(openid: str = Query(default=""), db: Session = Depends(get_db)):
    binding = get_binding(db, openid)
    if not binding:
        return RedirectResponse(f"/bind-page?openid={openid}&state=grade")
    client = client_from_openid(db, openid)
    try:
        grades = client.get_all_grades()
        text = format_grades_text(grades)
    except Exception:
        text = "查询失败"

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset=\"utf-8\">
        <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
        <title>成绩查询</title>
        <style>body {{ font-family: sans-serif; padding: 20px; }} pre {{ white-space: pre-wrap; word-wrap: break-word; }}</style>
    </head>
    <body>
        <h2>成绩查询</h2>
        <pre>{text}</pre>
    </body>
    </html>
    """
    return HTMLResponse(html)


@router.get("/schedule-page", response_class=HTMLResponse)
def schedule_page(openid: str = Query(default=""), db: Session = Depends(get_db)):
    binding = get_binding(db, openid)
    if not binding:
        return RedirectResponse(f"/bind-page?openid={openid}&state=schedule")
    client = client_from_openid(db, openid)
    try:
        schedule = client.get_today_tomorrow_schedule(settings.timezone)
        text = format_schedule_text(schedule, settings.timezone)
    except Exception:
        text = "查询失败"

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset=\"utf-8\">
        <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
        <title>课表查询</title>
        <style>body {{ font-family: sans-serif; padding: 20px; }} pre {{ white-space: pre-wrap; word-wrap: break-word; }}</style>
    </head>
    <body>
        <h2>课表查询</h2>
        <pre>{text}</pre>
    </body>
    </html>
    """
    return HTMLResponse(html)


@router.get("/h5-page", response_class=HTMLResponse)
def h5_page():
    html = """
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>综合大厅</title>
        <style>body { font-family: sans-serif; padding: 20px; text-align: center; margin-top: 50px; }</style>
    </head>
    <body>
        <h2>综合大厅</h2>
        <p>H5 请假、离校等常用功能正在开发中...</p>
    </body>
    </html>
    """
    return HTMLResponse(html)


@router.get("/bind-page", response_class=HTMLResponse)
def bind_page(openid: str = Query(default=""), error: str = Query(default="")):
    return HTMLResponse(bind_page_html(openid=openid, error_message=error))


@router.post("/bind")
def bind_account(payload: BindRequest, db: Session = Depends(get_db)) -> BindResponse:
    client = STDUClient(payload.student_id, payload.password)
    if not client.login():
        raise HTTPException(status_code=400, detail="school login failed")
    upsert_binding(db, payload.openid, payload.student_id, payload.password)
    return BindResponse(success=True, message="binding successful")


@router.post("/bind-form", response_class=HTMLResponse)
async def bind_form(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    payload = BindRequest(
        openid=str(form.get("openid", "")).strip(),
        student_id=str(form.get("student_id", "")).strip(),
        password=str(form.get("password", "")).strip(),
    )
    try:
        bind_account(payload, db)
    except HTTPException:
        return HTMLResponse(bind_page_html(openid=payload.openid, error_message="学校账号或密码验证失败，请重新输入。"), status_code=400)
    return HTMLResponse("<h1>绑定成功</h1><p>现在回到公众号，点击底部“成绩”或“课表”菜单即可使用。</p>")
