from __future__ import annotations

from datetime import datetime
import io
import json
from html import escape
from time import monotonic
from typing import Any

import requests
from Crypto.PublicKey import ECC
from Crypto.Signature import eddsa
from requests.adapters import HTTPAdapter

from ..core.config import get_settings
from ..services.jrrp_image import format_jrrp_text as format_jrrp_fallback_text
from ..services.jrrp_image import generate_jrrp_card
from ..wechat.service import (
    binding_url,
    format_credit_summary_text,
    format_empty_classroom_text,
    format_exam_text,
    format_grades_text,
    format_schedule_text,
    normalize_command,
)


settings = get_settings()
QQ_API_BASE = "https://api.sgroup.qq.com"
QQ_TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"

HTTP_SESSION = requests.Session()
HTTP_ADAPTER = HTTPAdapter(pool_connections=8, pool_maxsize=8)
HTTP_SESSION.mount("http://", HTTP_ADAPTER)
HTTP_SESSION.mount("https://", HTTP_ADAPTER)

_TOKEN_CACHE: dict[str, Any] = {"value": "", "expires_at": 0.0}


def qq_binding_openid(user_openid: str) -> str:
    return f"qq:{str(user_openid or '').strip()}"


def seed_from_secret(secret: str) -> bytes:
    repeated = secret or ""
    while len(repeated) < 32:
        repeated += repeated or "0"
    return repeated[:32].encode("utf-8")


def get_qq_signing_keypair():
    seed = seed_from_secret(settings.qq_app_secret)
    private_key = ECC.construct(curve="Ed25519", seed=seed)
    return private_key, private_key.public_key()


def verify_qq_signature(signature_hex: str, timestamp: str, body: bytes) -> bool:
    if not settings.qq_app_secret or not signature_hex or not timestamp:
        return False
    try:
        _, public_key = get_qq_signing_keypair()
        signature = bytes.fromhex(signature_hex)
        verifier = eddsa.new(public_key, "rfc8032")
        verifier.verify(str(timestamp).encode("utf-8") + body, signature)
        return True
    except Exception:
        return False


def build_qq_validation_response(plain_token: str, event_ts: str) -> dict[str, str]:
    private_key, _ = get_qq_signing_keypair()
    signer = eddsa.new(private_key, "rfc8032")
    signature = signer.sign(f"{event_ts}{plain_token}".encode("utf-8")).hex()
    return {"plain_token": plain_token, "signature": signature}


def qq_ack_payload() -> dict[str, int]:
    return {"op": 12}


def get_qq_access_token() -> str:
    now = monotonic()
    cached_token = str(_TOKEN_CACHE.get("value", "") or "")
    expires_at = float(_TOKEN_CACHE.get("expires_at", 0.0) or 0.0)
    if cached_token and now < expires_at - 60:
        return cached_token
    response = HTTP_SESSION.post(
        QQ_TOKEN_URL,
        json={"appId": settings.qq_appid, "clientSecret": settings.qq_app_secret},
        timeout=20,
    )
    payload = response.json()
    token = str(payload.get("access_token", "") or "").strip()
    if not token:
        raise RuntimeError(f"failed to get qq access token: {payload}")
    expires_in = int(payload.get("expires_in", 7200) or 7200)
    _TOKEN_CACHE["value"] = token
    _TOKEN_CACHE["expires_at"] = now + expires_in
    return token


def qq_openapi_headers() -> dict[str, str]:
    return {
        "Authorization": f"QQBot {get_qq_access_token()}",
        "Content-Type": "application/json",
    }


def qq_openapi_upload_headers() -> dict[str, str]:
    return {
        "Authorization": f"QQBot {get_qq_access_token()}",
    }


def qq_markdown_content(content: str, with_footer: bool = True) -> dict[str, str]:
    if not with_footer:
        return {"content": content}
    return {"content": f"{content}\n\n---\n点击下方按钮可继续查询"}


def qq_default_keyboard(auto_send: bool) -> dict[str, Any]:
    return {
        "content": {
            "rows": [
                {"buttons": [
                    {"id": "k1", "render_data": {"label": "📅 课表", "visited_label": "📅 课表", "style": 1}, "action": {"type": 2, "permission": {"type": 2}, "data": "课表", "enter": auto_send, "unsupport_tips": "当前客户端不支持快捷按钮"}},
                    {"id": "k2", "render_data": {"label": "💯 成绩", "visited_label": "💯 成绩", "style": 1}, "action": {"type": 2, "permission": {"type": 2}, "data": "成绩", "enter": auto_send, "unsupport_tips": "当前客户端不支持快捷按钮"}},
                    {"id": "k3", "render_data": {"label": "📝 考试", "visited_label": "📝 考试", "style": 1}, "action": {"type": 2, "permission": {"type": 2}, "data": "考试", "enter": auto_send, "unsupport_tips": "当前客户端不支持快捷按钮"}}
                ]},
                {"buttons": [
                    {"id": "k4", "render_data": {"label": "📊 学分", "visited_label": "📊 学分", "style": 1}, "action": {"type": 2, "permission": {"type": 2}, "data": "学分", "enter": auto_send, "unsupport_tips": "当前客户端不支持快捷按钮"}},
                    {"id": "k5", "render_data": {"label": "🏫 空教室", "visited_label": "🏫 空教室", "style": 1}, "action": {"type": 2, "permission": {"type": 2}, "data": "空教室", "enter": auto_send, "unsupport_tips": "当前客户端不支持快捷按钮"}},
                    {"id": "k6", "render_data": {"label": "🎲 jrrp", "visited_label": "🎲 jrrp", "style": 1}, "action": {"type": 2, "permission": {"type": 2}, "data": "jrrp", "enter": auto_send, "unsupport_tips": "当前客户端不支持快捷按钮"}}
                ]}
            ]
        }
    }

def send_qq_private_text(user_openid: str, content: str, msg_id: str = "", event_id: str = "", msg_seq: int = 1, with_keyboard: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "msg_type": 2,
        "markdown": qq_markdown_content(content, with_footer=with_keyboard),
    }
    if with_keyboard:
        payload["keyboard"] = qq_default_keyboard(auto_send=True)
    if msg_id:
        payload["msg_id"] = msg_id
        payload["msg_seq"] = msg_seq
    if event_id and not msg_id:
        payload["event_id"] = event_id
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/users/{user_openid}/messages",
        headers=qq_openapi_headers(),
        json=payload,
        timeout=20,
    )
    return response.json()


def send_qq_group_text(group_openid: str, content: str, msg_id: str = "", event_id: str = "", msg_seq: int = 1, with_keyboard: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "msg_type": 2,
        "markdown": qq_markdown_content(content, with_footer=with_keyboard),
    }
    if with_keyboard:
        payload["keyboard"] = qq_default_keyboard(auto_send=False)
    if msg_id:
        payload["msg_id"] = msg_id
        payload["msg_seq"] = msg_seq
    if event_id and not msg_id:
        payload["event_id"] = event_id
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/groups/{group_openid}/messages",
        headers=qq_openapi_headers(),
        json=payload,
        timeout=20,
    )
    return response.json()


def send_qq_private_image_link(user_openid: str, image_url: str, caption: str, msg_id: str = "", event_id: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "content": caption,
        "image": image_url,
    }
    if msg_id:
        payload["msg_id"] = msg_id
        payload["msg_seq"] = 1
    if event_id and not msg_id:
        payload["event_id"] = event_id
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/users/{user_openid}/messages",
        headers=qq_openapi_headers(),
        json=payload,
        timeout=20,
    )
    return response.json()


def send_qq_group_image_link(group_openid: str, image_url: str, caption: str, msg_id: str = "", event_id: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "content": caption,
        "image": image_url,
    }
    if msg_id:
        payload["msg_id"] = msg_id
        payload["msg_seq"] = 1
    if event_id and not msg_id:
        payload["event_id"] = event_id
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/groups/{group_openid}/messages",
        headers=qq_openapi_headers(),
        json=payload,
        timeout=20,
    )
    return response.json()


def upload_qq_private_file(user_openid: str, filename: str, content: bytes) -> dict[str, Any]:
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/users/{user_openid}/files",
        headers=qq_openapi_headers(),
        json={
            "file_type": 1,
            "url": f"{settings.normalized_base_url}/static/jrrp/{filename}",
            "srv_send_msg": False,
        },
        timeout=30,
    )
    return response.json()


def upload_qq_group_file(group_openid: str, filename: str, content: bytes) -> dict[str, Any]:
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/groups/{group_openid}/files",
        headers=qq_openapi_headers(),
        json={
            "file_type": 1,
            "url": f"{settings.normalized_base_url}/static/jrrp/{filename}",
            "srv_send_msg": False,
        },
        timeout=30,
    )
    return response.json()


def send_qq_private_image(user_openid: str, image_url: str) -> dict[str, Any]:
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/users/{user_openid}/files",
        headers=qq_openapi_headers(),
        json={
            "file_type": 1,
            "url": image_url,
            "srv_send_msg": True,
        },
        timeout=30,
    )
    return response.json()


def send_qq_group_image(group_openid: str, image_url: str) -> dict[str, Any]:
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/groups/{group_openid}/files",
        headers=qq_openapi_headers(),
        json={
            "file_type": 1,
            "url": image_url,
            "srv_send_msg": True,
        },
        timeout=30,
    )
    return response.json()


def send_qq_private_media(user_openid: str, file_info: str, content: str = "", msg_id: str = "", event_id: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "msg_type": 7,
        "media": {"file_info": file_info},
    }
    if content:
        payload["content"] = content
    if msg_id:
        payload["msg_id"] = msg_id
        payload["msg_seq"] = 1
    if event_id and not msg_id:
        payload["event_id"] = event_id
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/users/{user_openid}/messages",
        headers=qq_openapi_headers(),
        json=payload,
        timeout=20,
    )
    return response.json()


def send_qq_group_media(group_openid: str, file_info: str, content: str = "", msg_id: str = "", event_id: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "msg_type": 7,
        "media": {"file_info": file_info},
    }
    if content:
        payload["content"] = content
    if msg_id:
        payload["msg_id"] = msg_id
        payload["msg_seq"] = 1
    if event_id and not msg_id:
        payload["event_id"] = event_id
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/groups/{group_openid}/messages",
        headers=qq_openapi_headers(),
        json=payload,
        timeout=20,
    )
    return response.json()


def get_qq_share_url(callback_data: str = "") -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if callback_data:
        payload["callback_data"] = callback_data[:32]
    response = HTTP_SESSION.post(
        f"{QQ_API_BASE}/v2/generate_url_link",
        headers=qq_openapi_headers(),
        json=payload,
        timeout=20,
    )
    return response.json()


def qq_welcome_text() -> str:
    return "欢迎使用铁大在在（QQ版）\n\n可直接发送：绑定 / 成绩 / 课表 / 考试 / 学分 / 空教室 / 解绑 / jrrp"


def qq_help_text() -> str:
    return "\n".join([
        "铁大在在（QQ版）可用指令：",
        "",
        "1. 绑定",
        "2. 成绩",
        "3. 课表",
        "4. 考试",
        "5. 学分",
        "6. 空教室",
        "7. 解绑",
        "8. 反馈 你的建议",
        "9. jrrp / 今日运势",
        "",
        "空教室支持示例：空教室 / 空教室 本部 / 空教室 龙山 明天 / 空教室 第3-4节",
    ])


def qq_unknown_command_text() -> str:
    return "暂不支持这个指令。可直接发送：绑定、成绩、课表、考试、学分、空教室、解绑、反馈、jrrp；空教室也支持“本部/龙山/明天/第3-4节”。"


def qq_bound_required_text(binding_openid: str) -> str:
    return "\n".join([
        "你还没有绑定学号。",
        f"[点击绑定学号]({binding_url(binding_openid)})",
        "绑定后即可直接查询成绩、课表、考试、学分。",
    ])


def qq_bind_text(binding_openid: str) -> str:
    return f"[点击绑定学号]({binding_url(binding_openid)})"


def clean_qq_command(content: str) -> str:
    raw = str(content or "").strip()
    raw = raw.replace("@铁大在在", "").replace("<@!", "").replace(">", "")
    return normalize_command(raw)


def extract_feedback_text(content: str) -> str:
    raw = str(content or "").strip()
    if not raw.startswith("反馈"):
        return ""
    return raw.removeprefix("反馈").strip(" ：:")


def format_jrrp_text(user_openid: str, timezone: str) -> str:
    return format_jrrp_fallback_text(user_openid, timezone)


def build_qq_jrrp_payload(user_openid: str, timezone: str) -> dict[str, Any]:
    card = generate_jrrp_card(user_openid, timezone)
    if card is None:
        return {"type": "text", "content": format_jrrp_text(user_openid, timezone)}
    cache_bust = int(datetime.now().timestamp())
    image_url = f"{settings.normalized_base_url}/static/jrrp/{card.output_path.name}?v={cache_bust}"
    return {
        "type": "image",
        "content": image_url,
        "image_url": image_url,
        "filename": card.output_path.name,
        "image_bytes": card.image_bytes,
        "fallback_text": image_url,
        "followup_text": "",
        "with_keyboard": False,
    }


def qq_json_dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def qq_plain_response_html(content: str) -> str:
    safe = escape(content)
    return f"<pre>{safe}</pre>"
