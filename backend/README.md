# STDU WeChat Backend

这是石铁大校园助手后端，当前同时服务微信公众号与 QQ 机器人，负责绑定、学校账号登录代理，以及成绩/课表/考试/学分/空教室/运势查询。

## 当前功能

- `GET /wechat/callback`: 微信服务器接入校验
- `POST /wechat/callback`: 接收公众号消息并回复
- `GET /wechat/oauth/start`: 发起微信 OAuth
- `GET /wechat/oauth/callback`: 换取 `openid` 并跳转绑定页
- `POST /qq/callback`: 接收 QQ 机器人回调并回复
- `GET /qq/share-link`: 获取 QQ 机器人分享链接
- `GET /bind-page`: 微信内绑定页
- `GET /promo` / `GET /p`: 对外宣传页，展示微信/QQ 二维码与快捷入口
- `GET /promo/qq`: QQ 机器人官方分享链接跳转
- `POST /bind`: API 绑定接口
- `POST /bind-form`: 表单绑定接口
- `GET /grade/all`: 查询全部成绩
- `GET /schedule/today-tomorrow`: 查询北京时间今明两天课表
- `GET /exam/all`: 查询考试安排
- `GET /credit/summary`: 查询学分分析
- `GET /classroom/empty`: 查询空闲教室
- `GET /static/jrrp/*`: 对外暴露当日运势图静态文件
- `GET /healthz`: 健康检查

## 当前指令能力

### 微信

- `绑定`
- `成绩`
- `课表`
- `考试`
- `学分`
- `空教室`
- `jrrp` / `今日运势` / `运势`
- `解绑`
- `反馈 你的建议`

微信 `jrrp` 当前优先返回图片；聊天蓝字菜单里已加入 `【今日运势】`。

### QQ

- `绑定`
- `成绩`
- `课表`
- `考试`
- `学分`
- `空教室`
- `jrrp` / `今日运势` / `运势`
- `解绑`
- `反馈 你的建议`

QQ `jrrp` 当前优先发送图片；失败时回退为图片链接。
QQ 绑定文案当前为可点击链接格式。

## 本地启动

1. 安装依赖：

```bash
pip install -r requirements.txt
```

2. 复制环境变量：

```bash
cp .env.example .env
```

3. 修改 `.env`：

- `SECRET_KEY`: 长随机字符串，用于加密保存学校密码
- `WECHAT_TOKEN`: 公众号后台填写的同一 Token
- `WECHAT_APPID`: 当前公众号 AppID
- `WECHAT_APPSECRET`: 公众号开发者密钥
- `BASE_URL`: 对外访问后端的 HTTPS 域名，例如 `https://mp.29626700.xyz`
- `WECHAT_OAUTH_REDIRECT_URI`: 必须是 `https://你的域名/wechat/oauth/callback`
- `QQ_APPID` / `QQ_APP_SECRET`: QQ 机器人开放平台配置
- `DATABASE_URL`: 默认 SQLite 可直接使用

### 可选静态资源

仓库默认不提交真实二维码、第三方签底素材和字体文件。若需要完整启用宣传页和 `jrrp` 图片，请自行放置：

- `backend/static/promo/qq.png`
- `backend/static/promo/wx.jpeg`
- `backend/assets/jrrp/img/*`
- `backend/assets/jrrp/font/*`

4. 启动服务：

```bash
uvicorn src.main:app --host 0.0.0.0 --port 8080
```

## 公众号后台配置

### 服务器配置

- URL: `https://你的域名/wechat/callback`
- Token: 填 `.env` 里的 `WECHAT_TOKEN`
- EncodingAESKey: 第一版未启用消息加解密，可先使用明文模式

### 网页授权域名

需要把后端域名加入公众号网页授权或相关业务域名配置，使微信内绑定页可以正常走 OAuth。

### 菜单配置

个人订阅号自定义菜单能力仍受限，当前主要交互方式不是底部菜单，而是消息回复里的蓝字快捷入口。

当前微信蓝字快捷入口包含：

- `绑定账户`
- `查询成绩`
- `今明课表`
- `考试安排`
- `学分分析`
- `空闲教室`
- `今日运势`
- `解绑账户`
- `反馈问题`

## 用户使用流程

1. 用户关注公众号
2. 直接点击回复里的蓝字入口，或发送文字指令
3. 若未绑定，公众号返回绑定入口
4. 用户打开绑定页，输入学号和密码
5. 绑定成功后，回到公众号继续点击蓝字入口，或直接发送 `成绩 / 课表 / jrrp`

## 部署建议

- 反向代理统一走 `443`
- 后端服务监听内网地址，例如 `127.0.0.1:8080`
- 由 `Caddy` 或 `Nginx` 反代到 FastAPI
- 数据库文件和 `.env` 放在服务目录，避免暴露到静态站点根目录

## 已知限制

- 成绩、课表、空教室等能力仍依赖学校页面结构，真实联调时可能还要按实际 HTML 再校准
- 微信个人号仍受接口权限限制，只支持被动回复，无法在一次消息里先发图再发文字
- QQ 富媒体直发链路受客户端与平台能力影响，失败时回退图片链接
- 请假 / 离校 / 销假 H5 仍未闭环
