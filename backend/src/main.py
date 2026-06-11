from __future__ import annotations

from urllib.parse import urlencode

import requests
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect
from wechatpy.exceptions import InvalidSignatureException

from .core.config import get_settings
from .core.database import Base, engine, get_db
from .schemas import BindRequest, BindResponse
from .services.bindings import get_binding, get_plaintext_password, upsert_binding
from .services.stdu_client import STDUClient
from .wechat.service import (
    bind_page_html,
    binding_url,
    format_grades_text,
    format_schedule_text,
    make_text_reply,
    normalize_command,
    oauth_url,
    parse_incoming_message,
    verify_signature,
    welcome_text,
    get_chat_menu,
)


settings = get_settings()
app = FastAPI(title=settings.app_name)
Base.metadata.create_all(bind=engine)


def client_from_openid(db: Session, openid: str) -> STDUClient:
    binding = get_binding(db, openid)
    if binding is None:
        raise HTTPException(status_code=404, detail="Binding not found")
    return STDUClient(binding.student_id, get_plaintext_password(binding))


def resolve_command(message) -> str:
    message_type = str(getattr(message, "type", "") or "").strip()
    if message_type == "text":
        return normalize_command(str(getattr(message, "content", "") or ""))
    if message_type == "event":
        event_key = str(getattr(message, "key", "") or getattr(message, "event_key", "") or "").strip().lower()
        aliases = {
            "grade": "成绩",
            "grades": "成绩",
            "menu_grade": "成绩",
            "schedule": "课表",
            "menu_schedule": "课表",
            "bind": "绑定",
            "menu_bind": "绑定",
        }
        return aliases.get(event_key, "")
    return ""


@app.get("/")
def index() -> dict:
    return {"name": settings.app_name, "status": "ok"}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/wechat/callback")
def verify_wechat(
    signature: str = Query(default=""),
    timestamp: str = Query(default=""),
    nonce: str = Query(default=""),
    echostr: str = Query(default=""),
):
    if not verify_signature(signature, timestamp, nonce):
        raise HTTPException(status_code=403, detail="invalid signature")
    return PlainTextResponse(echostr)


@app.post("/wechat/callback")
async def wechat_callback(
    request: Request,
    signature: str = Query(default=""),
    timestamp: str = Query(default=""),
    nonce: str = Query(default=""),
    db: Session = Depends(get_db),
):
    if not verify_signature(signature, timestamp, nonce):
        raise HTTPException(status_code=403, detail="invalid signature")

    try:
        body = (await request.body()).decode("utf-8")
    except ClientDisconnect:
        return PlainTextResponse("success")
    try:
        message = parse_incoming_message(body)
    except InvalidSignatureException as exc:
        raise HTTPException(status_code=400, detail="invalid message") from exc

    message_type = str(getattr(message, "type", "") or "").strip()
    event = str(getattr(message, "event", "") or "").strip().lower()
    command = resolve_command(message)

    if message_type == "event":
        if event == "subscribe":
            return PlainTextResponse(make_text_reply(message, welcome_text()), media_type="application/xml")
        if event == "click" and not command:
            return PlainTextResponse(make_text_reply(message, welcome_text()), media_type="application/xml")
        if event != "click":
            return PlainTextResponse("success")

    if message_type not in {"text", "event"}:
        return PlainTextResponse(make_text_reply(message, welcome_text()), media_type="application/xml")

    content = command
    openid = str(getattr(message, "source", "") or "").strip()
    binding = get_binding(db, openid)

    if binding is None and content != "绑定":
        bind_link = binding_url(openid)
        reply = f"你还没有绑定学号。点击绑定：{bind_link}" + get_chat_menu()
        return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")

    if content == "绑定":
        reply = f"绑定入口：{binding_url(openid)}" + get_chat_menu()
        return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")

    client = client_from_openid(db, openid)
    if content == "成绩":
        try:
            grades = client.get_all_grades()
        except Exception:
            return PlainTextResponse(make_text_reply(message, "成绩查询失败，请稍后重试。" + get_chat_menu()), media_type="application/xml")
        return PlainTextResponse(make_text_reply(message, format_grades_text(grades) + get_chat_menu()), media_type="application/xml")
    if content == "课表":
        try:
            schedule = client.get_today_tomorrow_schedule(settings.timezone)
        except Exception:
            return PlainTextResponse(make_text_reply(message, "课表查询失败，请稍后重试。" + get_chat_menu()), media_type="application/xml")
        return PlainTextResponse(make_text_reply(message, format_schedule_text(schedule, settings.timezone) + get_chat_menu()), media_type="application/xml")

    return PlainTextResponse(make_text_reply(message, "未知指令。" + get_chat_menu()), media_type="application/xml")


@app.get("/wechat/oauth/start")
def wechat_oauth_start(state: str = "bind"):
    return RedirectResponse(oauth_url(state=state))


@app.get("/wechat/oauth/callback")
def wechat_oauth_callback(code: str = Query(default=""), state: str = Query(default="bind")):
    if not code:
        raise HTTPException(status_code=400, detail="missing code")
    response = requests.get(
        "https://api.weixin.qq.com/sns/oauth2/access_token",
        params={
            "appid": settings.wechat_appid,
            "secret": settings.wechat_appsecret,
            "code": code,
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    payload = response.json()
    openid = payload.get("openid")
    if not openid:
        raise HTTPException(status_code=400, detail=payload)
    query = urlencode({"openid": openid})
    if state == "grade":
        return RedirectResponse(f"/grade-page?{query}")
    if state == "schedule":
        return RedirectResponse(f"/schedule-page?{query}")
    if state == "h5":
        return RedirectResponse(f"/h5-page?{query}")
    return RedirectResponse(f"/bind-page?{query}&state={state}")


@app.get("/grade-page", response_class=HTMLResponse)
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
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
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


@app.get("/schedule-page", response_class=HTMLResponse)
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
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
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


@app.get("/h5-page", response_class=HTMLResponse)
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


@app.get("/bind-page", response_class=HTMLResponse)
def bind_page(openid: str = Query(default=""), error: str = Query(default="")):
    return HTMLResponse(bind_page_html(openid=openid, error_message=error))


@app.post("/bind")
def bind_account(payload: BindRequest, db: Session = Depends(get_db)) -> BindResponse:
    client = STDUClient(payload.student_id, payload.password)
    if not client.login():
        raise HTTPException(status_code=400, detail="school login failed")
    upsert_binding(db, payload.openid, payload.student_id, payload.password)
    return BindResponse(success=True, message="binding successful")


@app.post("/bind-form", response_class=HTMLResponse)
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


@app.get("/grade/all")
def grade_all(openid: str, db: Session = Depends(get_db)):
    client = client_from_openid(db, openid)
    return {"items": client.get_all_grades()}


@app.get("/schedule/today-tomorrow")
def schedule_today_tomorrow(openid: str, db: Session = Depends(get_db)):
    client = client_from_openid(db, openid)
    return {"items": client.get_today_tomorrow_schedule(settings.timezone)}
