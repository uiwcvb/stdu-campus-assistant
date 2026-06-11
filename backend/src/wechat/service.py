from __future__ import annotations

from datetime import datetime
from html import escape
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from wechatpy import parse_message
from wechatpy.replies import TextReply
from wechatpy.utils import check_signature

from ..core.config import get_settings


settings = get_settings()


def verify_signature(signature: str, timestamp: str, nonce: str) -> bool:
    if not settings.wechat_token:
        return False
    try:
        check_signature(settings.wechat_token, signature, timestamp, nonce)
        return True
    except Exception:
        return False


def oauth_url(state: str = "bind") -> str:
    redirect_uri = quote(settings.wechat_oauth_redirect_uri, safe="")
    return (
        "https://open.weixin.qq.com/connect/oauth2/authorize"
        f"?appid={settings.wechat_appid}"
        f"&redirect_uri={redirect_uri}"
        "&response_type=code"
        "&scope=snsapi_base"
        f"&state={state}#wechat_redirect"
    )


def binding_url(openid: str = "") -> str:
    if openid:
        return f"{settings.normalized_base_url}/bind-page?openid={quote(openid, safe='')}"
    return f"{settings.normalized_base_url}/wechat/oauth/start"


def normalize_command(content: str) -> str:
    compact = "".join((content or "").strip().lower().split())
    aliases = {
        "bind": "绑定",
        "bd": "绑定",
        "cj": "成绩",
        "grade": "成绩",
        "grades": "成绩",
        "kb": "课表",
        "schedule": "课表",
    }
    return aliases.get(compact, (content or "").strip())


def get_chat_menu() -> str:
    return (
        "\n\n👇 请直接点击下方蓝色文字使用功能：\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=绑定&msgmenuid=1\">👉 【绑定账户】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=成绩&msgmenuid=2\">👉 【查询成绩】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=课表&msgmenuid=3\">👉 【今日课表】</a>"
    )

def welcome_text() -> str:
    return "欢迎使用铁大校园助手。" + get_chat_menu()


def get_wechat_access_token() -> str:
    response = requests.get(
        "https://api.weixin.qq.com/cgi-bin/token",
        params={
            "grant_type": "client_credential",
            "appid": settings.wechat_appid,
            "secret": settings.wechat_appsecret,
        },
        timeout=20,
    )
    payload = response.json()
    token = str(payload.get("access_token", "") or "").strip()
    if not token:
        raise RuntimeError(f"failed to get wechat access token: {payload}")
    return token


def build_custom_menu() -> dict:
    return {
        "button": [
            {"type": "click", "name": "成绩", "key": "menu_grade"},
            {"type": "click", "name": "课表", "key": "menu_schedule"},
        ]
    }


def publish_custom_menu() -> dict:
    access_token = get_wechat_access_token()
    response = requests.post(
        "https://api.weixin.qq.com/cgi-bin/menu/create",
        params={"access_token": access_token},
        json=build_custom_menu(),
        timeout=20,
    )
    payload = response.json()
    if payload.get("errcode") not in {0, None}:
        raise RuntimeError(f"failed to publish menu: {payload}")
    return payload


def fetch_custom_menu() -> dict:
    access_token = get_wechat_access_token()
    response = requests.get(
        "https://api.weixin.qq.com/cgi-bin/get_current_selfmenu_info",
        params={"access_token": access_token},
        timeout=20,
    )
    payload = response.json()
    if payload.get("errcode") not in {0, None}:
        raise RuntimeError(f"failed to fetch menu: {payload}")
    return payload


def format_grades_text(grades: list[dict]) -> str:
    if not grades:
        return "暂时没有查到成绩，请稍后重试。"
    lines = ["全部成绩："]
    for idx, item in enumerate(grades, start=1):
        lines.append(
            f"{idx}. {item.get('course_name', '')} {item.get('score', '').strip()}"
        )
    if len(lines) <= 40:
        return "\n".join(lines)
    truncated = lines[:39]
    truncated.append("成绩较多，请通过绑定页进入完整查询。")
    return "\n".join(truncated)


def format_schedule_text(items: list[dict], timezone: str) -> str:
    if not items:
        return "今明两天暂无课表数据。"
    now = datetime.now(ZoneInfo(timezone))
    today = now.date().isoformat()
    tomorrow = now.date().fromordinal(now.date().toordinal() + 1).isoformat()
    if any(item.get("weekday") == "特殊安排" for item in items):
        lines = ["当前学期暂无常规今明课表，以下是当前特殊安排："]
        for item in items[:10]:
            location = item.get("location", "").strip()
            teacher = item.get("teacher", "").strip()
            parts = [item.get("section", ""), item.get("course_name", "")]
            if teacher:
                parts.append(teacher)
            if location:
                parts.append(f"@{location}")
            lines.append(" ".join(part for part in parts if part))
        return "\n".join(lines)
    labels = {
        today: "今天",
        tomorrow: "明天",
    }
    lines = ["今明两天课表："]
    for item in items:
        day_label = item.get("day_label", "") or labels.get(item.get("class_date", ""), item.get("weekday", ""))
        location = item.get("location", "").strip()
        suffix = f" @{location}" if location else ""
        lines.append(
            f"{day_label} {item.get('section', '')} {item.get('course_name', '')}{suffix}"
        )
    return "\n".join(lines[:30])


def weekday_label(weekday: int) -> str:
    return ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][weekday]


def parse_incoming_message(xml: str):
    return parse_message(xml)


def make_text_reply(message, content: str) -> str:
    return TextReply(content=content, message=message).render()


def bind_page_html(openid: str = "", error_message: str = "") -> str:
    safe_openid = escape(openid, quote=True)
    safe_error = escape(error_message)
    error_block = f'<p class="error">{safe_error}</p>' if safe_error else ""
    return f"""
    <!doctype html>
    <html lang="zh-CN">
    <head>
      <meta charset="utf-8" />
      <meta name="viewport" content="width=device-width, initial-scale=1" />
      <title>绑定学号</title>
      <style>
        body {{ font-family: Arial, sans-serif; max-width: 560px; margin: 40px auto; padding: 0 16px; color: #111827; }}
        form {{ display: grid; gap: 12px; }}
        input, button {{ padding: 12px; font-size: 16px; border-radius: 10px; border: 1px solid #d1d5db; }}
        button {{ cursor: pointer; background: #111827; color: #fff; border: none; }}
        .hint {{ color: #6b7280; font-size: 14px; line-height: 1.6; }}
        .error {{ color: #b91c1c; background: #fee2e2; padding: 12px; border-radius: 10px; }}
      </style>
    </head>
    <body>
      <h1>绑定石铁大学号</h1>
      <p class="hint">绑定后，回到公众号点击底部“成绩”或“课表”菜单即可使用。</p>
      {error_block}
      <form method="post" action="/bind-form">
        <input type="hidden" name="openid" value="{safe_openid}" />
        <input name="student_id" placeholder="学号" required />
        <input name="password" placeholder="密码" type="password" required />
        <button type="submit">验证并绑定</button>
      </form>
    </body>
    </html>
    """
