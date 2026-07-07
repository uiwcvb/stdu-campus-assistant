from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import io
from pathlib import Path
import random
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSET_ROOT = PROJECT_ROOT / "assets" / "jrrp"
IMAGE_ROOT = ASSET_ROOT / "img"
FONT_ROOT = ASSET_ROOT / "font"
OUTPUT_ROOT = PROJECT_ROOT / "static" / "jrrp"
LAYOUT_VERSION = "v10"
CARD_CACHE: dict[str, JrrpCard] = {}
THEME_ORDER = [
    "touhou",
    "touhou_lostword",
    "summer_pockets",
    "hoshizora",
    "sakura",
    "hololive",
    "arknights",
]
YI_MAP = ["早八不迟到", "踩中好窗口", "抢到好座位", "安心查课表", "去蹭空教室", "高效补作业"]
JI_MAP = ["赌运气摸鱼", "粗心忘签到", "高峰期冲锋", "叫错老师名", "临上课出门", "反馈空消息"]
LUCKY_MAP = [
    ("天蓝", "#6BB9FF"),
    ("校绿", "#54B67A"),
    ("夕橙", "#F28B50"),
    ("黑金", "#2A2A2A"),
    ("樱粉", "#F2A7C0"),
    ("银灰", "#A7B0BC"),
]

@dataclass
class JrrpCard:
    score: int
    grade: str
    yi: str
    ji: str
    lucky_name: str
    lucky_hex: str
    theme: str
    image_path: Path
    output_path: Path
    image_bytes: bytes

def fortune_score(seed_text: str) -> int:
    digest = hashlib.sha256(seed_text.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 100 + 1

def fortune_bucket(score: int) -> str:
    if score >= 90: return "大吉"
    if score >= 75: return "中吉"
    if score >= 60: return "小吉"
    if score >= 40: return "平"
    if score >= 20: return "小凶"
    return "大凶"

def build_jrrp_payload(user_openid: str, timezone: str) -> dict[str, str | int]:
    today = datetime.now(ZoneInfo(timezone or "Asia/Shanghai")).date().isoformat()
    score = fortune_score(f"{user_openid}:{today}")
    grade = fortune_bucket(score)
    digest = hashlib.md5(f"{user_openid}:{today}".encode("utf-8")).digest()
    yi = YI_MAP[digest[0] % len(YI_MAP)]
    ji = JI_MAP[digest[1] % len(JI_MAP)]
    lucky_name, lucky_hex = LUCKY_MAP[digest[2] % len(LUCKY_MAP)]
    return {
        "today": today,
        "score": score,
        "grade": grade,
        "yi": yi,
        "ji": ji,
        "lucky_name": lucky_name,
        "lucky_hex": lucky_hex,
    }

def format_jrrp_text(user_openid: str, timezone: str) -> str:
    payload = build_jrrp_payload(user_openid, timezone)
    return "\n".join([
        "今日运势",
        "",
        f"人品值：{payload['score']}（{payload['grade']}）",
        f"宜：{payload['yi']}",
        f"忌：{payload['ji']}",
        f"幸运色：{payload['lucky_name']}",
    ])

def _num_to_cn(num: int) -> str:
    cn = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"]
    if num < 10: return cn[num]
    elif num < 20: return "十" + (cn[num % 10] if num % 10 != 0 else "")
    else: return cn[num // 10] + "十" + (cn[num % 10] if num % 10 != 0 else "")

def _decrement(text: str) -> tuple[int, list[str]]:
    length = len(text)
    result: list[str] = []
    cardinality = 10
    if length > 4 * cardinality:
        text = text[: 4 * cardinality]
        length = len(text)

    col_num = 1
    while length > cardinality:
        col_num += 1
        length -= cardinality

    space = " "
    length = len(text)

    if col_num == 2:
        if length % 2 == 0:
            fill_in = space * int(10 - length / 2)
            return col_num, [
                text[: int(length / 2)] + fill_in,
                fill_in + text[int(length / 2) :],
            ]
        else:
            fill_in = space * int(10 - (length + 1) / 2)
            return col_num, [
                text[: int((length + 1) / 2)] + fill_in,
                fill_in + space + text[int((length + 1) / 2) :],
            ]

    for i in range(col_num):
        if i == col_num - 1 or col_num == 1:
            result.append(text[i * cardinality :])
        else:
            result.append(text[i * cardinality : (i + 1) * cardinality])

    return col_num, result

def generate_jrrp_card(user_openid: str, timezone: str) -> JrrpCard | None:
    payload = build_jrrp_payload(user_openid, timezone)
    available_themes = [theme for theme in THEME_ORDER if _theme_images(theme)]
    if not available_themes:
        return None

    cache_key = f"{user_openid}:{payload['today']}:{LAYOUT_VERSION}"
    cached = CARD_CACHE.get(cache_key)
    if cached is not None:
        return cached

    rng = random.Random(f"{user_openid}:{payload['today']}:theme")
    theme = rng.choice(available_themes)
    images = _theme_images(theme)
    image_path = rng.choice(images)
    output_path = OUTPUT_ROOT / f"{user_openid.replace(':', '_')}_{payload['today']}_{LAYOUT_VERSION}.png"
    if output_path.exists():
        card = JrrpCard(
            score=int(payload["score"]),
            grade=str(payload["grade"]),
            yi=str(payload["yi"]),
            ji=str(payload["ji"]),
            lucky_name=str(payload["lucky_name"]),
            lucky_hex=str(payload["lucky_hex"]),
            theme=theme,
            image_path=image_path,
            output_path=output_path,
            image_bytes=output_path.read_bytes(),
        )
        CARD_CACHE[cache_key] = card
        return card

    title_font = _load_font(FONT_ROOT / "Mamelon.otf", 40)
    text_font = _load_font(FONT_ROOT / "sakura.ttf", 22)

    with Image.open(image_path).convert("RGB") as img:
        draw = ImageDraw.Draw(img)
        
        # 1. 顶部标题
        title = str(payload["grade"])
        image_font_center_title = [140, 114]
        
        box = draw.textbbox((0, 0), title, font=title_font)
        title_w = box[2] - box[0]
        title_h = box[3] - box[1]
        draw.text(
            (
                image_font_center_title[0] - title_w / 2,
                image_font_center_title[1] - title_h / 2 - 12,
            ),
            title,
            fill="#F5F5F5",
            font=title_font,
        )

        # 2. 生成正文，按列拆开，确保“宜/忌”分列显示
        score_cn = _num_to_cn(int(payload["score"]))
        yi = str(payload["yi"])[:5]
        ji = str(payload["ji"])[:5]
        lucky = str(payload["lucky_name"])[:2]
        columns = [
            f"人品{score_cn}",
            f"宜{yi}",
            f"忌{ji}",
            f"幸运色{lucky}",
        ]

        # 3. 竖向排列核心，保留原项目左侧签纸区域，但显式控制列间距
        image_font_center_x = 140
        image_font_center_y = 300
        column_gap = 28
        font_size = 22

        for i, column_text in enumerate(columns):
            text_vertical = "\n".join(list(column_text))
            font_height = len(column_text) * (font_size + 4)
            x = int(
                image_font_center_x
                + (len(columns) - 2) * column_gap / 2
                - i * column_gap
            )
            y = int(image_font_center_y - font_height / 2)
            draw.text((x, y), text_vertical, fill="#323232", font=text_font, spacing=4)

        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        image_bytes = buffer.getvalue()

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(image_bytes)
    card = JrrpCard(
        score=int(payload["score"]),
        grade=str(payload["grade"]),
        yi=str(payload["yi"]),
        ji=str(payload["ji"]),
        lucky_name=str(payload["lucky_name"]),
        lucky_hex=str(payload["lucky_hex"]),
        theme=theme,
        image_path=image_path,
        output_path=output_path,
        image_bytes=image_bytes,
    )
    CARD_CACHE[cache_key] = card
    return card

def _theme_images(theme: str) -> list[Path]:
    theme_dir = IMAGE_ROOT / theme
    if not theme_dir.exists(): return []
    return sorted([p for p in theme_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}])

def _load_font(path: Path, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if path.exists(): return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()
