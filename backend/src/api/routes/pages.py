from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ...core.config import get_settings
from ...core.database import get_db
from ...qq.service import get_qq_share_url
from ...schemas import BindRequest, BindResponse
from ...services.bindings import get_binding, upsert_binding
from ...services.stdu_client import STDUClient
from ...wechat.service import bind_page_html, bind_success_html, format_grades_text, format_schedule_text
from ..dependencies import client_from_openid


router = APIRouter(tags=["pages"])
settings = get_settings()


SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'unsafe-inline' 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def secure_html_response(html: str) -> HTMLResponse:
    return HTMLResponse(html, headers=SECURITY_HEADERS)


def promo_page_html() -> str:
    qq_image = "/static/promo/qq.png"
    wx_image = "/static/promo/wx.jpeg"
    return f"""
    <!doctype html>
    <html lang="zh-CN">
    <head>
      <meta charset="utf-8" />
      <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
      <meta name="format-detection" content="telephone=no,email=no,address=no" />
      <title>铁大在在 - 石铁大校园助手</title>
      <style>
        :root {{
          --wechat-green: #07C160;
          --wechat-green-light: #10B160;
          --wechat-green-dark: #059050;
          --wechat-bubble-self: #95EC69;
          --wechat-bubble-other: #FFFFFF;
          --wechat-bubble-text: #1A1A1A;
          --wechat-bg: #EDEDED;
          --wechat-surface: #F7F7F7;
          --wechat-border: #E0E0E0;
          --wechat-ink: #1A1A1A;
          --wechat-muted: #888888;
          --wechat-blue: #576B95;
          --space-xs: 4px;
          --space-sm: 8px;
          --space-md: 12px;
          --space-lg: 16px;
          --space-xl: 24px;
          --space-2xl: 32px;
          --radius-sm: 4px;
          --radius-md: 8px;
          --radius-lg: 16px;
          --radius-bubble: 16px;
          --radius-full: 9999px;
        }}
        * {{ box-sizing: border-box; }}
        html {{ scroll-behavior: smooth; }}
        body {{
          margin: 0;
          min-height: 100vh;
          color: var(--wechat-ink);
          font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", Helvetica, Arial, sans-serif;
          background:
            radial-gradient(circle at 12% 12%, rgba(7, 193, 96, 0.22), transparent 30%),
            radial-gradient(circle at 88% 8%, rgba(87, 107, 149, 0.16), transparent 28%),
            linear-gradient(180deg, #f6fbf7 0%, var(--wechat-bg) 54%, #f8f8f8 100%);
        }}
        a {{ color: inherit; text-decoration: none; }}
        .page {{ max-width: 1120px; margin: 0 auto; padding: 24px 18px 56px; }}
        .nav {{
          display: flex; align-items: center; justify-content: space-between; gap: 16px;
          padding: 10px 12px; margin-bottom: 26px;
          background: rgba(255,255,255,0.72); border: 1px solid rgba(255,255,255,0.88);
          border-radius: 999px; backdrop-filter: blur(14px); box-shadow: 0 10px 32px rgba(0,0,0,0.06);
        }}
        .brand {{ display: flex; align-items: center; gap: 10px; font-weight: 700; }}
        .logo {{
          width: 34px; height: 34px; display: grid; place-items: center;
          border-radius: 12px; color: #fff; background: linear-gradient(135deg, var(--wechat-green), #22d07a);
          box-shadow: 0 8px 18px rgba(7,193,96,0.28);
        }}
        .nav-links {{ display: flex; gap: 8px; font-size: 13px; color: #334155; }}
        .nav-links a {{ padding: 8px 12px; border-radius: 999px; background: rgba(247,247,247,0.8); }}
        .hero {{ display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(320px, .95fr); gap: 28px; align-items: center; }}
        .eyebrow {{
          display: inline-flex; align-items: center; gap: 8px; margin-bottom: 16px;
          padding: 8px 12px; border: 1px solid rgba(7,193,96,.2); border-radius: 999px;
          background: rgba(255,255,255,.72); color: #087a42; font-size: 13px; font-weight: 600;
        }}
        h1 {{ margin: 0; font-size: clamp(38px, 7vw, 78px); line-height: .98; letter-spacing: -0.06em; }}
        .title-mark {{ color: var(--wechat-green); }}
        .lead {{ max-width: 620px; margin: 22px 0 0; color: #475569; font-size: 17px; line-height: 1.8; }}
        .actions {{ display: flex; flex-wrap: wrap; gap: 12px; margin-top: 28px; }}
        .btn {{
          display: inline-flex; align-items: center; justify-content: center; gap: 8px;
          min-height: 46px; padding: 0 18px; border-radius: 14px; font-size: 16px; font-weight: 650;
          border: 1px solid transparent; transition: transform .18s ease, box-shadow .18s ease, background .18s ease;
        }}
        .btn:hover {{ transform: translateY(-1px); }}
        .btn-primary {{ color: #fff; background: var(--wechat-green); box-shadow: 0 16px 32px rgba(7,193,96,.24); }}
        .btn-primary:active {{ background: var(--wechat-green-dark); }}
        .btn-secondary {{ color: #0f172a; background: rgba(255,255,255,.86); border-color: rgba(15,23,42,.08); }}
        .phone {{
          position: relative; max-width: 390px; margin: 0 auto; padding: 14px;
          border-radius: 38px; background: #111827; box-shadow: 0 34px 80px rgba(15,23,42,.24);
        }}
        .screen {{
          min-height: 560px; padding: 18px 14px; border-radius: 28px;
          background: var(--wechat-bg); overflow: hidden; border: 1px solid rgba(255,255,255,.14);
        }}
        .status {{ text-align: center; color: #6b7280; font-size: 11px; margin-bottom: 14px; }}
        .chat-row {{ display: flex; gap: 9px; margin: 12px 0; align-items: flex-start; }}
        .chat-row.self {{ justify-content: flex-end; }}
        .avatar {{ width: 36px; height: 36px; border-radius: var(--radius-full); background: linear-gradient(135deg, #dff9ea, #b9f4d1); display: grid; place-items: center; color: #087a42; font-weight: 800; }}
        .bubble {{ max-width: 76%; padding: 10px 13px; border-radius: var(--radius-bubble); font-size: 14px; line-height: 1.65; box-shadow: 0 1px 2px rgba(0,0,0,.06); }}
        .bubble.other {{ background: var(--wechat-bubble-other); border-top-left-radius: 4px; }}
        .bubble.self {{ background: var(--wechat-bubble-self); border-top-right-radius: 4px; box-shadow: none; }}
        .quick-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; margin-top: 10px; }}
        .quick-grid span {{ padding: 8px 10px; border-radius: 10px; background: #f1f5f9; color: #334155; font-size: 12px; }}
        .section {{ margin-top: 42px; }}
        .section-head {{ display: flex; align-items: end; justify-content: space-between; gap: 16px; margin-bottom: 16px; }}
        .section h2 {{ margin: 0; font-size: 26px; letter-spacing: -0.03em; }}
        .section p {{ margin: 8px 0 0; color: #64748b; line-height: 1.7; }}
        .cards {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }}
        .feature {{ padding: 18px; border-radius: 22px; background: rgba(255,255,255,.82); border: 1px solid rgba(255,255,255,.9); box-shadow: 0 12px 34px rgba(15,23,42,.06); }}
        .feature strong {{ display: block; margin: 8px 0 6px; font-size: 16px; }}
        .feature span {{ color: #64748b; font-size: 13px; line-height: 1.6; }}
        .join {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
        .join-card {{
          position: relative; overflow: hidden; padding: 20px; border-radius: 28px;
          background: rgba(255,255,255,.86); border: 1px solid rgba(255,255,255,.92);
          box-shadow: 0 18px 50px rgba(15,23,42,.08);
        }}
        .join-card::after {{
          content: ""; position: absolute; inset: auto -30px -50px auto; width: 160px; height: 160px;
          border-radius: 999px; background: rgba(7,193,96,.10); pointer-events: none;
        }}
        .join-title {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }}
        .join-title h3 {{ margin: 0; font-size: 20px; }}
        .pill {{ padding: 5px 9px; border-radius: 999px; background: #eefdf4; color: #078447; font-size: 12px; font-weight: 700; }}
        .qr-wrap {{ display: grid; grid-template-columns: 170px 1fr; gap: 16px; align-items: center; }}
        .qr {{ width: 170px; height: 170px; padding: 10px; object-fit: contain; border-radius: 22px; background: #fff; border: 1px solid var(--wechat-border); }}
        .steps {{ margin: 0; padding-left: 18px; color: #475569; font-size: 14px; line-height: 1.8; }}
        .small {{ color: #64748b; font-size: 12px; line-height: 1.6; margin-top: 10px; }}
        .footer {{ margin-top: 28px; padding: 18px; text-align: center; color: #64748b; font-size: 12px; }}
        @media (max-width: 860px) {{
          .hero, .join {{ grid-template-columns: 1fr; }}
          .phone {{ max-width: 360px; }}
          .cards {{ grid-template-columns: repeat(2, 1fr); }}
          .nav-links {{ display: none; }}
        }}
        @media (max-width: 560px) {{
          .page {{ padding: 14px 12px 38px; }}
          .screen {{ min-height: 480px; }}
          .cards {{ grid-template-columns: 1fr; }}
          .qr-wrap {{ grid-template-columns: 1fr; }}
          .qr {{ width: min(72vw, 220px); height: min(72vw, 220px); margin: 0 auto; }}
          .actions .btn {{ width: 100%; }}
        }}
      </style>
    </head>
    <body>
      <main class="page">
        <nav class="nav" aria-label="页面导航">
          <div class="brand"><span class="logo">在</span><span>铁大在在</span></div>
          <div class="nav-links">
            <a href="#features">能查什么</a>
            <a href="#join">立即添加</a>
            <a href="#security">安全说明</a>
          </div>
        </nav>

        <section class="hero">
          <div>
            <div class="eyebrow">石家庄铁道大学 · 微信公众号 / QQ 机器人</div>
            <h1>把教务查询<br />放回<span class="title-mark">聊天框</span>里。</h1>
            <p class="lead">不用翻网页，不用到处找入口。绑定一次后，在微信或 QQ 里直接发消息，就能查成绩、今明课表、考试安排、学分分析、空闲教室和今日运势。</p>
            <div class="actions">
              <a class="btn btn-primary" href="/promo/qq">一键添加 QQ 机器人</a>
              <a class="btn btn-secondary" href="#wechat">添加微信公众号</a>
            </div>
          </div>
          <div class="phone" aria-label="聊天效果预览">
            <div class="screen">
              <div class="status">今天 08:20</div>
              <div class="chat-row"><div class="avatar">在</div><div class="bubble other">欢迎使用铁大在在。你可以直接发送：成绩、课表、考试、学分、空教室、jrrp。</div></div>
              <div class="chat-row self"><div class="bubble self">课表</div></div>
              <div class="chat-row"><div class="avatar">在</div><div class="bubble other">今明两天课表<br /><br />【今天】<br />1. 第1-2节<br />智能控制与智能机器人<br />地点：基104<br /><br />【明天】<br />1. 第3-5节<br />概率论与数理统计A<br />地点：基516</div></div>
              <div class="chat-row self"><div class="bubble self">空教室 本部 第3-4节</div></div>
              <div class="chat-row"><div class="avatar">在</div><div class="bubble other">空闲教室：<br />本部 | 周一 | 第 3-4 节<br /><br />1. 基教 301<br />2. 基教 412<br /><div class="quick-grid"><span>成绩</span><span>课表</span><span>考试</span><span>jrrp</span></div></div></div>
            </div>
          </div>
        </section>

        <section id="features" class="section">
          <div class="section-head"><div><h2>常用功能已经接入</h2><p>用自然指令触发，适合手机里快速查。</p></div></div>
          <div class="cards">
            <div class="feature"><div>📅</div><strong>今明课表</strong><span>只看今天和明天，不被整张课表淹没。</span></div>
            <div class="feature"><div>💯</div><strong>成绩绩点</strong><span>展示全部成绩、学分、绩点和平均分。</span></div>
            <div class="feature"><div>🏫</div><strong>空闲教室</strong><span>支持本部/龙山、今天/明天、指定节次。</span></div>
            <div class="feature"><div>🎲</div><strong>今日运势</strong><span>每天一张签底图，查课前先抽一签。</span></div>
          </div>
        </section>

        <section id="join" class="section">
          <div class="section-head"><div><h2>选择你常用的平台</h2><p>QQ 能尽量直达添加；微信网页无法稳定一键关注公众号，请扫码兜底。</p></div></div>
          <div class="join">
            <article class="join-card" id="qq">
              <div class="join-title"><h3>QQ 机器人</h3><span class="pill">推荐</span></div>
              <div class="qr-wrap">
                <img class="qr" src="{qq_image}" alt="QQ 机器人二维码" loading="lazy" />
                <div>
                  <ol class="steps">
                    <li>点下方按钮尝试直接打开 QQ 添加页。</li>
                    <li>如果贴吧内置浏览器拦截，就保存或截图二维码。</li>
                    <li>QQ 扫码后添加机器人，发送“绑定”。</li>
                  </ol>
                  <p><a class="btn btn-primary" href="/promo/qq">打开 QQ 添加</a></p>
                  <p class="small">若跳转失败，请用 QQ 扫左侧二维码。</p>
                </div>
              </div>
            </article>

            <article class="join-card" id="wechat">
              <div class="join-title"><h3>微信公众号</h3><span class="pill">微信扫码</span></div>
              <div class="qr-wrap">
                <img class="qr" src="{wx_image}" alt="微信公众号二维码" loading="lazy" />
                <div>
                  <ol class="steps">
                    <li>在微信里打开本页时，长按左侧二维码识别。</li>
                    <li>在浏览器里打开时，截图后用微信扫一扫。</li>
                    <li>关注后发送“绑定”，再查询校园信息。</li>
                  </ol>
                  <p><a class="btn btn-secondary" href="{wx_image}">打开公众号二维码</a></p>
                  <p class="small">微信网页协议跳转经常被拦截，长按识别或截图后扫一扫最稳。</p>
                </div>
              </div>
            </article>
          </div>
        </section>

        <section id="security" class="section">
          <div class="join-card">
            <div class="join-title"><h3>安全说明</h3><span class="pill">只做查询助手</span></div>
            <p>页面不收集输入、不加载第三方脚本、不把二维码放到外站。绑定信息只用于代查教务结果；遇到异常可以随时发送“解绑”。</p>
          </div>
        </section>
        <footer class="footer">铁大在在 · 非学校官方应用 · 请勿把密码发到群聊或评论区</footer>
      </main>
    </body>
    </html>
    """


def extract_qq_share_url(payload: dict) -> str:
    for key in ("url", "link", "share_url", "jump_url"):
        value = str(payload.get(key, "") or "").strip()
        if value.startswith("http://") or value.startswith("https://") or value.startswith("mqqapi://"):
            return value
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    for key in ("url", "link", "share_url", "jump_url"):
        value = str(data.get(key, "") or "").strip()
        if value.startswith("http://") or value.startswith("https://") or value.startswith("mqqapi://"):
            return value
    return ""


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


@router.get("/promo", response_class=HTMLResponse)
def promo_page():
    return secure_html_response(promo_page_html())


@router.get("/p", response_class=HTMLResponse)
def promo_short_page():
    return secure_html_response(promo_page_html())


@router.get("/promo/qq")
def promo_qq_redirect():
    try:
        url = extract_qq_share_url(get_qq_share_url(callback_data="promo"))
    except Exception:
        url = ""
    if url:
        return RedirectResponse(url, status_code=302)
    return RedirectResponse("/promo#qq", status_code=302)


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
    return HTMLResponse(bind_success_html())
