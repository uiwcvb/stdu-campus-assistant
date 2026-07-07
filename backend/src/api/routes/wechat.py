from __future__ import annotations

from collections import defaultdict, deque
from time import monotonic, sleep
from urllib.parse import urlencode

import requests
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from wechatpy.exceptions import InvalidSignatureException

from ...core.config import get_settings
from ...core.database import get_db
from ...services.bindings import delete_binding, get_binding
from ...services.feedback import create_feedback
from ...wechat.service import (
    binding_url,
    format_credit_summary_text,
    format_empty_classroom_text,
    format_exam_text,
    format_grades_text,
    format_jrrp_text,
    format_schedule_text,
    get_chat_menu,
    is_empty_classroom_command,
    make_image_reply,
    make_text_reply,
    normalize_command,
    oauth_url,
    parse_empty_classroom_request,
    parse_incoming_message,
    upload_wechat_image_media,
    verify_signature,
    welcome_text,
)
from ..dependencies import client_from_openid


router = APIRouter(prefix="/wechat", tags=["wechat"])
settings = get_settings()
QUERY_RATE_WINDOW_SECONDS = 60
QUERY_RATE_MAX_REQUESTS = 6
QUERY_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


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
            "exam": "考试",
            "credit": "学分",
        }
        return aliases.get(event_key, "")
    return ""


def enforce_query_rate_limit(openid: str) -> bool:
    now = monotonic()
    bucket = QUERY_RATE_BUCKETS[openid]
    while bucket and now - bucket[0] > QUERY_RATE_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= QUERY_RATE_MAX_REQUESTS:
        return False
    bucket.append(now)
    return True


def with_retries(action, attempts: int = 2):
    last_error = None
    for attempt in range(attempts + 1):
        try:
            return action()
        except Exception as exc:
            last_error = exc
            if attempt >= attempts:
                raise
            sleep(0.6 * (attempt + 1))
    raise last_error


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
    raw_content = str(getattr(message, "content", "") or "").strip()
    empty_classroom_request = parse_empty_classroom_request(raw_content) if is_empty_classroom_command(raw_content) else None
    if empty_classroom_request is not None:
        content = "空教室"
    binding = get_binding(db, openid)

    if binding is None and content != "绑定":
        reply = f"你还没有绑定学号。点击绑定：{binding_url(openid)}" + get_chat_menu()
        return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")

    if content == "绑定":
        reply = f"绑定入口：{binding_url(openid)}" + get_chat_menu()
        return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")

    if content == "解绑":
        removed = delete_binding(db, openid)
        reply = "已解除当前微信号与学号的绑定。" if removed else "当前微信号还没有绑定记录。"
        return PlainTextResponse(make_text_reply(message, reply + get_chat_menu()), media_type="application/xml")

    if raw_content.startswith("反馈"):
        feedback_text = raw_content.removeprefix("反馈").strip(" ：:")
        if not feedback_text:
            reply = "反馈用法：发送“反馈 这里填写你的建议或问题”。" + get_chat_menu()
            return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")
        create_feedback(db, openid, feedback_text)
        reply = "反馈已收到，我们会按目标表继续处理。" + get_chat_menu()
        return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")

    if content in {"成绩", "课表", "考试", "空教室", "学分", "jrrp"} and not enforce_query_rate_limit(openid):
        reply = "查询太频繁了，请稍等一分钟再试。" + get_chat_menu()
        return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")

    client = client_from_openid(db, openid)
    if content == "成绩":
        try:
            grades = await run_in_threadpool(lambda: with_retries(client.get_all_grades))
        except Exception:
            reply = "成绩查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。" + get_chat_menu()
            return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")
        return PlainTextResponse(make_text_reply(message, format_grades_text(grades) + get_chat_menu()), media_type="application/xml")

    if content == "课表":
        try:
            schedule = await run_in_threadpool(lambda: with_retries(lambda: client.get_today_tomorrow_schedule(settings.timezone)))
        except Exception:
            reply = "课表查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。" + get_chat_menu()
            return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")
        return PlainTextResponse(make_text_reply(message, format_schedule_text(schedule, settings.timezone) + get_chat_menu()), media_type="application/xml")

    if content == "考试":
        try:
            exams = await run_in_threadpool(lambda: with_retries(client.get_exam_schedule))
        except Exception:
            reply = "考试查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。" + get_chat_menu()
            return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")
        return PlainTextResponse(make_text_reply(message, format_exam_text(exams) + get_chat_menu()), media_type="application/xml")

    if content == "空教室":
        try:
            payload = await run_in_threadpool(
                lambda: with_retries(lambda: client.get_empty_classroom_hint(**(empty_classroom_request or {})))
            )
        except Exception:
            reply = "空闲教室查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。" + get_chat_menu()
            return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")
        return PlainTextResponse(make_text_reply(message, format_empty_classroom_text(payload) + get_chat_menu()), media_type="application/xml")

    if content == "学分":
        try:
            summary = await run_in_threadpool(lambda: with_retries(client.get_credit_summary))
        except Exception:
            reply = "学分分析失败，可能是成绩数据暂时不可用，请稍后再试。" + get_chat_menu()
            return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")
        return PlainTextResponse(make_text_reply(message, format_credit_summary_text(summary) + get_chat_menu()), media_type="application/xml")

    if content == "jrrp":
        try:
            media_id = await run_in_threadpool(lambda: upload_wechat_image_media(openid, settings.timezone))
        except Exception:
            reply = format_jrrp_text(openid, settings.timezone) + get_chat_menu()
            return PlainTextResponse(make_text_reply(message, reply), media_type="application/xml")
        return PlainTextResponse(make_image_reply(message, media_id), media_type="application/xml")

    return PlainTextResponse(make_text_reply(message, "暂不支持这个指令，可直接发送“绑定”“成绩”“课表”“jrrp”或“空教室 本部 明天 第3-4节”。" + get_chat_menu()), media_type="application/xml")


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
