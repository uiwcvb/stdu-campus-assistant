from __future__ import annotations

from datetime import datetime
from html import escape
import mimetypes
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from wechatpy import parse_message
from wechatpy.replies import ImageReply, TextReply
from wechatpy.utils import check_signature

from ..core.config import get_settings
from ..services.jrrp_image import format_jrrp_text as format_jrrp_card_text
from ..services.jrrp_image import generate_jrrp_card


settings = get_settings()

SECTION_TIME_MAP = {
    "1-2": "08:00-09:35",
    "3-4": "10:00-11:35",
    "5-6": "14:00-15:35",
    "7-8": "16:00-17:35",
    "9-10": "19:00-20:35",
    "11-12": "20:45-22:20",
}

HTTP_SESSION = requests.Session()
HTTP_ADAPTER = HTTPAdapter(pool_connections=4, pool_maxsize=4)
HTTP_SESSION.mount("http://", HTTP_ADAPTER)
HTTP_SESSION.mount("https://", HTTP_ADAPTER)
WECHAT_MEDIA_CACHE: dict[str, str] = {}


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
        "绑定账号": "绑定",
        "绑定学号": "绑定",
        "解绑": "解绑",
        "解除绑定": "解绑",
        "cj": "成绩",
        "grade": "成绩",
        "grades": "成绩",
        "成绩查询": "成绩",
        "查成绩": "成绩",
        "kb": "课表",
        "schedule": "课表",
        "课表查询": "课表",
        "查课表": "课表",
        "今日课表": "课表",
        "今明课表": "课表",
        "反馈": "反馈",
        "考试": "考试",
        "考试安排": "考试",
        "查考试": "考试",
        "空教室": "空教室",
        "空闲教室": "空教室",
        "查空教室": "空教室",
        "学分": "学分",
        "学分分析": "学分",
        "jrrp": "jrrp",
        "今日运势": "jrrp",
        "运势": "jrrp",
    }
    return aliases.get(compact, (content or "").strip())


def is_empty_classroom_command(content: str) -> bool:
    compact = "".join((content or "").strip().lower().split())
    return compact.startswith("空教室") or compact.startswith("空闲教室") or compact.startswith("查空教室")


def parse_empty_classroom_request(content: str) -> dict:
    raw = str(content or "").strip()
    compact = "".join(raw.split())
    for prefix in ("查空教室", "空闲教室", "空教室"):
        if compact.startswith(prefix):
            compact = compact[len(prefix):]
            break

    request = {
        "campus": "",
        "day_offset": 0,
        "section_codes": None,
        "section_label": "",
    }
    if not compact:
        return request

    if "龙山" in compact:
        request["campus"] = "龙山"
    elif "本部" in compact:
        request["campus"] = "本部"

    if "明天" in compact:
        request["day_offset"] = 1
    elif "今天" in compact:
        request["day_offset"] = 0

    if any(token in compact for token in ("全天", "整天", "全部")):
        request["section_codes"] = []
        request["section_label"] = "全天"
        return request

    if any(token in compact for token in ("当前", "现在", "这节")):
        request["section_label"] = "当前节次"
        return request

    if any(token in compact for token in ("下一节", "下节")):
        next_codes = next_section_codes("Asia/Shanghai")
        if next_codes:
            request["section_codes"] = next_codes
            request["section_label"] = format_empty_classroom_section_label(next_codes)
        return request

    section_codes = parse_section_codes(compact)
    if section_codes:
        request["section_codes"] = section_codes
        request["section_label"] = format_empty_classroom_section_label(section_codes)
    return request


def parse_section_codes(text: str) -> list[int]:
    normalized = str(text or "")
    normalized = normalized.replace("第", "").replace("节", "")
    ranges = re.findall(r"(\d{1,2})\s*[-~到]\s*(\d{1,2})", normalized)
    codes: list[int] = []
    for start_text, end_text in ranges:
        start = int(start_text)
        end = int(end_text)
        if start > end:
            start, end = end, start
        codes.extend(number for number in range(start, end + 1) if 1 <= number <= 12)
    singles = re.findall(r"(?<!\d)(\d{1,2})(?!\d)", normalized)
    for value_text in singles:
        value = int(value_text)
        if 1 <= value <= 12:
            codes.append(value)
    return sorted(set(codes))


def format_empty_classroom_section_label(section_codes: list[int]) -> str:
    if not section_codes:
        return "全天"
    numbers = sorted(set(int(code) for code in section_codes if 1 <= int(code) <= 12))
    if not numbers:
        return "全天"
    if len(numbers) == 1:
        return f"第 {numbers[0]} 节"
    if numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"第 {numbers[0]}-{numbers[-1]} 节"
    return "第 " + ", ".join(str(number) for number in numbers) + " 节"


def next_section_codes(timezone: str) -> list[int]:
    now = datetime.now(ZoneInfo(timezone))
    minute = now.hour * 60 + now.minute
    blocks = [
        (8 * 60, 9 * 60 + 35, [1, 2]),
        (10 * 60, 11 * 60 + 35, [3, 4]),
        (14 * 60, 15 * 60 + 35, [5, 6]),
        (16 * 60, 17 * 60 + 35, [7, 8]),
        (19 * 60, 20 * 60 + 35, [9, 10]),
        (20 * 60 + 45, 22 * 60 + 20, [11, 12]),
    ]
    for start_minute, end_minute, codes in blocks:
        if minute < start_minute:
            return codes
        if start_minute <= minute <= end_minute:
            return codes
    return []


def get_chat_menu() -> str:
    return (
        "\n\n👇 请直接点击下方蓝色文字使用功能：\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=绑定&msgmenuid=1\">👉 【绑定账户】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=成绩&msgmenuid=2\">👉 【查询成绩】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=课表&msgmenuid=3\">👉 【今明课表】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=考试&msgmenuid=4\">👉 【考试安排】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=学分&msgmenuid=5\">👉 【学分分析】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=空教室&msgmenuid=6\">👉 【空闲教室】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=jrrp&msgmenuid=7\">👉 【今日运势】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=解绑&msgmenuid=8\">👉 【解绑账户】</a>\n\n"
        "<a href=\"weixin://bizmsgmenu?msgmenucontent=反馈&msgmenuid=9\">👉 【反馈问题】</a>\n\n"
        "反馈请直接发送：反馈 你的建议\n"
        "空教室支持：本部/龙山/今天/明天/第3-4节，例如“空教室 本部 明天 第3-4节”"
    )


def format_jrrp_text(user_openid: str, timezone: str) -> str:
    return format_jrrp_card_text(user_openid, timezone)


def upload_wechat_image_media(user_openid: str, timezone: str) -> str:
    card = generate_jrrp_card(user_openid, timezone)
    if card is None:
        raise RuntimeError("no jrrp card assets available")

    cache_key = card.output_path.name
    cached_media_id = WECHAT_MEDIA_CACHE.get(cache_key)
    if cached_media_id:
        return cached_media_id

    access_token = get_wechat_access_token()
    content_type = mimetypes.guess_type(card.output_path.name)[0] or "image/png"
    files = {
        "media": (card.output_path.name, card.image_bytes, content_type),
    }
    response = HTTP_SESSION.post(
        "https://api.weixin.qq.com/cgi-bin/media/upload",
        params={"access_token": access_token, "type": "image"},
        files=files,
        timeout=30,
    )
    payload = response.json()
    media_id = str(payload.get("media_id", "") or "").strip()
    if not media_id:
        raise RuntimeError(f"failed to upload wechat image media: {payload}")

    WECHAT_MEDIA_CACHE[cache_key] = media_id
    return media_id

def welcome_text() -> str:
    return "欢迎使用铁大校园助手。" + get_chat_menu()


def get_wechat_access_token() -> str:
    response = HTTP_SESSION.get(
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
    response = HTTP_SESSION.post(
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
    response = HTTP_SESSION.get(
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
    first = grades[0]
    lines = []
    student_name = str(first.get("student_name", "") or "").strip()
    overall_grade_point = str(first.get("overall_grade_point", "") or "").strip()
    average_score = str(first.get("average_score", "") or "").strip()
    if student_name:
        lines.append(f"{student_name}的全部成绩：")
    else:
        lines.append("全部成绩：")

    summary_parts = []
    if overall_grade_point:
        summary_parts.append(f"总绩点 {overall_grade_point}")
    if average_score:
        summary_parts.append(f"平均分 {average_score}")
    if summary_parts:
        lines.append(" | ".join(summary_parts))
    lines.append("")

    for idx, item in enumerate(grades, start=1):
        details = []
        score = str(item.get("score", "") or "").strip() or "待出分"
        details.append(score)
        credit = str(item.get("credit", "") or "").strip()
        grade_point = str(item.get("grade_point", "") or "").strip()
        if credit:
            details.append(f"学分{credit}")
        if grade_point:
            details.append(f"绩点{grade_point}")
        lines.append(f"{idx}. {item.get('course_name', '')} {' '.join(details)}")
    if len(lines) <= 40:
        return "\n".join(lines)
    truncated = lines[:39]
    remaining = max(len(grades) - max(len(truncated) - (2 if summary_parts else 1), 0), 0)
    truncated.append(f"其余 {remaining} 门成绩已省略，请通过绑定页进入完整查询。")
    return "\n".join(truncated)


def format_schedule_text(items: list[dict], timezone: str) -> str:
    if not items:
        return "今明两天都没课，可以安心休息一下。"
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
    grouped = {"今天": [], "明天": []}
    today_schedule_items: list[dict] = []
    for item in items:
        day_label = item.get("day_label", "") or labels.get(item.get("class_date", ""), item.get("weekday", ""))
        if day_label not in grouped:
            continue
        location = item.get("location", "").strip() or "未排地点"
        section = item.get("section", "")
        section_text = normalized_section_text(section)
        teacher = str(item.get("teacher", "") or "").strip()
        course_name = str(item.get("course_name", "") or "").strip() or "未命名课程"
        detail_lines = [f"{section_text}", f"{course_name}", f"地点：{location}"]
        if teacher:
            detail_lines.append(f"教师：{teacher}")
        grouped[day_label].append("\n".join(detail_lines))
        if day_label == "今天":
            today_schedule_items.append(item)

    lines = ["今明两天课表"]
    reminders = schedule_reminders(today_schedule_items, timezone)
    if reminders:
        lines.append("")
        lines.extend(reminders)
    for day_label in ("今天", "明天"):
        lines.append("")
        lines.append(f"【{day_label}】")
        day_items = grouped[day_label]
        if day_items:
            for idx, text in enumerate(day_items, start=1):
                lines.append(f"{idx}. {text}")
            continue
        lines.append("没课。")
    return "\n".join(lines[:60])


def schedule_reminders(items: list[dict], timezone: str) -> list[str]:
    reminders: list[str] = []
    commute = commute_reminder(items)
    if commute:
        reminders.append(commute)
    countdown = next_class_countdown_text(items, timezone)
    if countdown:
        reminders.append(countdown)
    return reminders


def commute_reminder(items: list[dict]) -> str:
    campuses = []
    for item in items:
        campus = infer_campus_from_location(str(item.get("location", "") or ""))
        if campus and campus not in campuses:
            campuses.append(campus)
    if len(campuses) < 2:
        return ""
    return f"通勤提醒：你今天课程涉及 {" / ".join(campuses)}，记得预留跨校区通勤时间。"


def next_class_countdown_text(items: list[dict], timezone: str) -> str:
    now = datetime.now(ZoneInfo(timezone))
    next_item = None
    next_start = None
    for item in items:
        section = str(item.get("section", "") or "").strip()
        start_time = section_start_datetime(section, now, timezone)
        if start_time is None or start_time <= now:
            continue
        if next_start is None or start_time < next_start:
            next_start = start_time
            next_item = item
    if next_item is None or next_start is None:
        return ""

    delta_minutes = max(int((next_start - now).total_seconds() // 60), 0)
    if delta_minutes < 60:
        countdown = f"{delta_minutes} 分钟后"
    else:
        hours, minutes = divmod(delta_minutes, 60)
        countdown = f"{hours} 小时 {minutes} 分钟后" if minutes else f"{hours} 小时后"
    course_name = str(next_item.get("course_name", "") or "").strip() or "下一节课"
    section = str(next_item.get("section", "") or "").strip()
    return f"下节提醒：{countdown}上 {course_name}（{section}）。"


def infer_campus_from_location(location: str) -> str:
    normalized = str(location or "").strip()
    if not normalized:
        return ""
    if "龙山" in normalized:
        return "龙山"
    if "本部" in normalized:
        return "本部"
    return ""


def section_start_datetime(section: str, now: datetime, timezone: str) -> datetime | None:
    normalized = str(section or "").strip()
    if normalized.startswith("第") and normalized.endswith("节"):
        normalized = normalized[1:-1]
    time_range = SECTION_TIME_MAP.get(normalized, "")
    if not time_range:
        return None
    start_text = time_range.split("-", 1)[0].strip()
    try:
        hour_text, minute_text = start_text.split(":", 1)
        return datetime(
            year=now.year,
            month=now.month,
            day=now.day,
            hour=int(hour_text),
            minute=int(minute_text),
            tzinfo=ZoneInfo(timezone),
        )
    except ValueError:
        return None


def format_exam_text(items: list[dict]) -> str:
    if not items:
        return "暂时没有查到考试安排。"
    lines = ["考试安排：", ""]
    for idx, item in enumerate(items[:20], start=1):
        course_name = str(item.get("course_name", "") or "").strip() or "未命名考试"
        lines.append(f"{idx}. {course_name}")
        if item.get("exam_name", ""):
            lines.append(f"考试：{str(item.get('exam_name', '')).strip()}")
        if item.get("exam_time", ""):
            lines.append(f"时间：{str(item.get('exam_time', '')).strip()}")
        if item.get("location", ""):
            lines.append(f"地点：{str(item.get('location', '')).strip()}")
        if item.get("campus", ""):
            lines.append(f"校区：{str(item.get('campus', '')).strip()}")
        if item.get("seat_no", ""):
            lines.append(f"座号：{str(item.get('seat_no', '')).strip()}")
        lines.append("")
    return "\n".join(lines).rstrip()


def format_credit_summary_text(summary: dict[str, str | int]) -> str:
    lines = ["学分分析：", ""]
    if summary.get("overall_grade_point"):
        lines.append(f"总绩点：{summary['overall_grade_point']}")
    if summary.get("average_score"):
        lines.append(f"平均分：{summary['average_score']}")
    lines.append(f"已记录课程：{summary.get('total_courses', 0)} 门")
    lines.append(f"已出成绩课程：{summary.get('scored_courses', 0)} 门")
    lines.append(f"总学分：{summary.get('total_credits', '0.0')}")
    lines.append(f"已拿学分：{summary.get('earned_credits', '0.0')}")
    lines.append(f"待补学分：{summary.get('pending_credits', '0.0')}")
    lines.append(f"未通过课程：{summary.get('failed_courses', 0)} 门")
    return "\n".join(lines)


def format_empty_classroom_text(payload: dict) -> str:
    items = payload.get("items") or []
    status = str(payload.get("status", "") or "")
    if not items:
        if status == "empty":
            return "\n".join([
                "空闲教室：",
                "",
                f"{payload.get('weekday', '')}{payload.get('section_text', '')} 暂时没有查到空闲普通教室。",
            ])
        return "\n".join([
            "空闲教室：",
            "",
            payload.get("message", "入口已确认，正在补全查询参数。"),
        ])

    lines = ["空闲教室：", ""]
    summary_parts = [part for part in [payload.get("campus", ""), payload.get("weekday", ""), payload.get("section_text", "")] if part]
    if summary_parts:
        lines.append(" | ".join(summary_parts))
        lines.append("")
    for idx, item in enumerate(items[:8], start=1):
        room = str(item.get("room_name", "") or "").strip()
        building = str(item.get("building", "") or "").strip()
        floor = str(item.get("floor", "") or "").strip()
        seat = str(item.get("seat_count", "") or "").strip()
        details = [part for part in [building, f"{floor}层" if floor else "", f"{seat}座" if seat else ""] if part]
        lines.append(f"{idx}. {room}")
        if details:
            lines.append("   " + " / ".join(details))
    return "\n".join(lines)


def normalized_section_text(section: str) -> str:
    normalized = str(section or "").strip()
    if not normalized:
        return "未排节次"
    if normalized.startswith("第") and normalized.endswith("节"):
        return normalized
    return f"第{normalized}节"


def weekday_label(weekday: int) -> str:
    return ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][weekday]


def parse_incoming_message(xml: str):
    return parse_message(xml)


def make_text_reply(message, content: str) -> str:
    return TextReply(content=content, message=message).render()


def make_image_reply(message, media_id: str) -> str:
    return ImageReply(media_id=media_id, message=message).render()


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
        .steps {{ background: #f3f4f6; padding: 12px 14px; border-radius: 10px; line-height: 1.8; font-size: 14px; }}
      </style>
    </head>
    <body>
      <h1>绑定石铁大学号</h1>
      <p class="hint">绑定后，回到公众号即可直接发送“成绩”“课表”“考试”“学分”等指令。</p>
      <div class="steps">
        绑定成功后这样用：<br />
        1. 回到公众号聊天页<br />
        2. 发送“成绩”查看全部成绩<br />
        3. 发送“课表”查看今明课程<br />
        4. 发送“考试”或“学分”查看更多信息
      </div>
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


def bind_success_html() -> str:
    return """
    <!doctype html>
    <html lang="zh-CN">
    <head>
      <meta charset="utf-8" />
      <meta name="viewport" content="width=device-width, initial-scale=1" />
      <title>绑定成功</title>
      <style>
        body { font-family: Arial, sans-serif; max-width: 560px; margin: 40px auto; padding: 0 16px; color: #111827; }
        .card { background: #f9fafb; border-radius: 14px; padding: 18px; line-height: 1.8; }
        .ok { color: #166534; font-weight: 700; }
      </style>
    </head>
    <body>
      <h1 class="ok">绑定成功</h1>
      <div class="card">
        绑定已写入当前打开链接对应的身份（微信或 QQ）。<br /><br />
        现在回到对应聊天页，直接发送以下任一指令即可：<br />
        - 成绩<br />
        - 课表<br />
        - 考试<br />
        - 学分<br />
        - 解绑<br />
        - 反馈 你的建议
      </div>
    </body>
    </html>
    """
