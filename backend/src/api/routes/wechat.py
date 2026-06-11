from __future__ import annotations

from urllib.parse import urlencode

import requests
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect
from wechatpy.exceptions import InvalidSignatureException

from ...core.config import get_settings
from ...core.database import get_db
from ...services.bindings import get_binding
from ...wechat.service import (
    binding_url,
    format_grades_text,
    format_schedule_text,
    get_chat_menu,
    make_text_reply,
    normalize_command,
    oauth_url,
    parse_incoming_message,
    verify_signature,
    welcome_text,
)
from ..dependencies import client_from_openid


router = APIRouter(prefix="/wechat", tags=["wechat"])
settings = get_settings()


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


@router.get("/callback")
def verify_wechat(
    signature: str = Query(default=""),
    timestamp: str = Query(default=""),
    nonce: str = Query(default=""),
    echostr: str = Query(default=""),
):
    if not verify_signature(signature, timestamp, nonce):
        raise HTTPException(status_code=403, detail="invalid signature")
    return PlainTextResponse(echostr)


@router.post("/callback")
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
        reply = f"你还没有绑定学号。点击绑定：{binding_url(openid)}" + get_chat_menu()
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


@router.get("/oauth/start")
def wechat_oauth_start(state: str = "bind"):
    return RedirectResponse(oauth_url(state=state))


@router.get("/oauth/callback")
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
