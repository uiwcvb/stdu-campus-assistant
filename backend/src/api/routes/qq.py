from __future__ import annotations

import json
from collections import defaultdict, deque
from time import monotonic, sleep

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from ...core.config import get_settings
from ...core.database import SessionLocal
from ...services.bindings import delete_binding, get_binding
from ...services.feedback import create_feedback
from ...wechat.service import (
    format_credit_summary_text,
    format_empty_classroom_text,
    format_exam_text,
    format_grades_text,
    format_schedule_text,
    is_empty_classroom_command,
    parse_empty_classroom_request,
)
from ...qq.service import (
    build_qq_jrrp_payload,
    build_qq_validation_response,
    clean_qq_command,
    extract_feedback_text,
    send_qq_group_image,
    send_qq_group_image_link,
    qq_ack_payload,
    qq_bind_text,
    qq_bound_required_text,
    qq_help_text,
    qq_unknown_command_text,
    qq_welcome_text,
    qq_binding_openid,
    send_qq_group_media,
    send_qq_group_text,
    send_qq_private_image,
    send_qq_private_image_link,
    send_qq_private_media,
    send_qq_private_text,
    upload_qq_group_file,
    upload_qq_private_file,
    verify_qq_signature,
)
from ..dependencies import client_from_openid


router = APIRouter(prefix="/qq", tags=["qq"])
settings = get_settings()
QUERY_RATE_WINDOW_SECONDS = 60
QUERY_RATE_MAX_REQUESTS = 6
QUERY_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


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


def send_qq_reply(event_name: str, event_data: dict, payload) -> None:
    msg_id = str(event_data.get("id", "") or "").strip()
    content = payload if isinstance(payload, str) else str(payload.get("content", "") or "")
    if event_name == "C2C_MESSAGE_CREATE":
        author = event_data.get("author", {}) or {}
        user_openid = str(author.get("user_openid", "") or "").strip()
        if user_openid:
            if isinstance(payload, dict) and payload.get("type") == "image":
                image_url = str(payload.get("image_url", "") or "")
                if image_url:
                    sent = send_qq_private_image(user_openid=user_openid, image_url=image_url)
                    if qq_image_send_succeeded(sent):
                        followup_text = str(payload.get("followup_text", "") or "").strip()
                        if followup_text:
                            send_qq_private_text(
                                user_openid=user_openid,
                                content=followup_text,
                                msg_id=msg_id,
                                msg_seq=2,
                            )
                        return
                    # Fallback: if direct send is rejected, keep a second path for debugging.
                    uploaded = upload_qq_private_file(
                        user_openid=user_openid,
                        filename=str(payload.get("filename", "jrrp.png") or "jrrp.png"),
                        content=payload.get("image_bytes", b""),
                    )
                    file_info = str(uploaded.get("file_info", "") or "")
                    if file_info:
                        send_qq_private_media(user_openid=user_openid, file_info=file_info, content=content, msg_id=msg_id)
                    else:
                        send_qq_private_text(user_openid=user_openid, content=str(payload.get("fallback_text", content) or content), msg_id=msg_id, with_keyboard=False)
                else:
                    send_qq_private_text(user_openid=user_openid, content=str(payload.get("fallback_text", content) or content), msg_id=msg_id, with_keyboard=False)
            else:
                send_qq_private_text(
                    user_openid=user_openid,
                    content=content,
                    msg_id=msg_id,
                    with_keyboard=bool(payload.get("with_keyboard", True)) if isinstance(payload, dict) else True,
                )
        return
    if event_name == "GROUP_AT_MESSAGE_CREATE":
        group_openid = str(event_data.get("group_openid", "") or "").strip()
        if group_openid:
            if isinstance(payload, dict) and payload.get("type") == "image":
                image_url = str(payload.get("image_url", "") or "")
                if image_url:
                    sent = send_qq_group_image(group_openid=group_openid, image_url=image_url)
                    if qq_image_send_succeeded(sent):
                        followup_text = str(payload.get("followup_text", "") or "").strip()
                        if followup_text:
                            send_qq_group_text(
                                group_openid=group_openid,
                                content=followup_text,
                                msg_id=msg_id,
                                msg_seq=2,
                            )
                        return
                    uploaded = upload_qq_group_file(
                        group_openid=group_openid,
                        filename=str(payload.get("filename", "jrrp.png") or "jrrp.png"),
                        content=payload.get("image_bytes", b""),
                    )
                    file_info = str(uploaded.get("file_info", "") or "")
                    if file_info:
                        send_qq_group_media(group_openid=group_openid, file_info=file_info, content=content, msg_id=msg_id)
                    else:
                        send_qq_group_text(group_openid=group_openid, content=str(payload.get("fallback_text", content) or content), msg_id=msg_id, with_keyboard=False)
                else:
                    send_qq_group_text(group_openid=group_openid, content=str(payload.get("fallback_text", content) or content), msg_id=msg_id, with_keyboard=False)
            else:
                send_qq_group_text(
                    group_openid=group_openid,
                    content=content,
                    msg_id=msg_id,
                    with_keyboard=bool(payload.get("with_keyboard", True)) if isinstance(payload, dict) else True,
                )
        return
    if event_name == "FRIEND_ADD":
        user_openid = str(event_data.get("user_openid", "") or "").strip()
        event_id = str(event_data.get("event_id", "") or event_data.get("id", "") or "").strip()
        if user_openid:
            send_qq_private_text(user_openid=user_openid, content=content, event_id=event_id)
        return
    if event_name == "GROUP_ADD_ROBOT":
        group_openid = str(event_data.get("group_openid", "") or "").strip()
        event_id = str(event_data.get("event_id", "") or event_data.get("id", "") or "").strip()
        if group_openid:
            send_qq_group_text(group_openid=group_openid, content=content, event_id=event_id)


def handle_qq_command(db: Session, event_name: str, event_data: dict):
    raw_content = str(event_data.get("content", "") or "").strip()
    content = clean_qq_command(raw_content)
    empty_classroom_request = parse_empty_classroom_request(content) if is_empty_classroom_command(content) else None
    if empty_classroom_request is not None:
        content = "空教室"

    if event_name == "C2C_MESSAGE_CREATE":
        user_openid = str((event_data.get("author", {}) or {}).get("user_openid", "") or "").strip()
        binding_openid = qq_binding_openid(user_openid)
    elif event_name == "GROUP_AT_MESSAGE_CREATE":
        member_openid = str((event_data.get("author", {}) or {}).get("member_openid", "") or "").strip()
        binding_openid = qq_binding_openid(member_openid)
    else:
        return qq_welcome_text()

    if content in {"", "帮助", "help"}:
        return qq_help_text()

    if content in {"jrrp", "今日运势", "运势"}:
        return build_qq_jrrp_payload(binding_openid, settings.timezone)

    if content == "绑定":
        return qq_bind_text(binding_openid)

    binding = get_binding(db, binding_openid)
    if binding is None and content != "绑定":
        return qq_bound_required_text(binding_openid)

    if content == "解绑":
        removed = delete_binding(db, binding_openid)
        return "已解除当前 QQ 与学号的绑定。" if removed else "当前 QQ 还没有绑定记录。"

    feedback_text = extract_feedback_text(raw_content)
    if raw_content.startswith("反馈"):
        if not feedback_text:
            return "反馈用法：发送“反馈 这里填写你的建议或问题”。"
        create_feedback(db, binding_openid, feedback_text)
        return "反馈已收到，我们会继续处理。"

    if content in {"成绩", "课表", "考试", "空教室", "学分"} and not enforce_query_rate_limit(binding_openid):
        return "查询太频繁了，请稍等一分钟再试。"

    client = client_from_openid(db, binding_openid)
    if content == "成绩":
        try:
            grades = with_retries(client.get_all_grades)
        except Exception:
            return "成绩查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。"
        return format_grades_text(grades)

    if content == "课表":
        try:
            schedule = with_retries(lambda: client.get_today_tomorrow_schedule(settings.timezone))
        except Exception:
            return "课表查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。"
        return format_schedule_text(schedule, settings.timezone)

    if content == "考试":
        try:
            exams = with_retries(client.get_exam_schedule)
        except Exception:
            return "考试查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。"
        return format_exam_text(exams)

    if content == "空教室":
        try:
            payload = with_retries(
                lambda: client.get_empty_classroom_hint(**(empty_classroom_request or {}))
            )
        except Exception:
            return "空闲教室查询失败，可能是教务系统较慢或暂时不可用，请稍后再试。"
        return format_empty_classroom_text(payload)

    if content == "学分":
        try:
            summary = with_retries(client.get_credit_summary)
        except Exception:
            return "学分分析失败，可能是成绩数据暂时不可用，请稍后再试。"
        return format_credit_summary_text(summary)

    return qq_unknown_command_text()


def qq_image_send_succeeded(payload: dict) -> bool:
    if not isinstance(payload, dict):
        return False
    return any(str(payload.get(key, "") or "").strip() for key in ("id", "file_uuid", "file_info"))


def handle_and_send_qq_reply(event_name: str, event_data: dict) -> None:
    db = SessionLocal()
    try:
        try:
            reply = handle_qq_command(db, event_name, event_data)
        except Exception:
            reply = "查询链路暂时异常，请稍后再试。"
        send_qq_reply(event_name, event_data, reply)
    finally:
        db.close()


@router.post("/callback")
async def qq_callback(
    request: Request,
    background_tasks: BackgroundTasks,
    x_signature_ed25519: str = Header(default="", alias="X-Signature-Ed25519"),
    x_signature_timestamp: str = Header(default="", alias="X-Signature-Timestamp"),
):
    if not settings.qq_appid or not settings.qq_app_secret:
        raise HTTPException(status_code=503, detail="qq config missing")

    try:
        body = await request.body()
    except ClientDisconnect:
        return JSONResponse(qq_ack_payload())
    if not verify_qq_signature(x_signature_ed25519, x_signature_timestamp, body):
        raise HTTPException(status_code=403, detail="invalid qq signature")

    payload = json.loads(body.decode("utf-8") or "{}")
    op = int(payload.get("op", 0) or 0)
    event_name = str(payload.get("t", "") or "").strip()
    event_data = payload.get("d", {}) or {}

    if op == 13:
        return JSONResponse(
            build_qq_validation_response(
                plain_token=str(event_data.get("plain_token", "") or ""),
                event_ts=str(event_data.get("event_ts", "") or ""),
            )
        )

    if event_name == "FRIEND_ADD":
        send_qq_reply(event_name, event_data, qq_welcome_text())
        return JSONResponse(qq_ack_payload())

    if event_name == "GROUP_ADD_ROBOT":
        send_qq_reply(event_name, event_data, "铁大在在已加入本群，可 @我 发送：课表、成绩、考试、学分、空教室、jrrp")
        return JSONResponse(qq_ack_payload())

    if event_name in {"C2C_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE"}:
        background_tasks.add_task(handle_and_send_qq_reply, event_name, event_data)
        return JSONResponse(qq_ack_payload())

    return JSONResponse(qq_ack_payload())
