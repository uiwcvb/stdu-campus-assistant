import os
from functools import lru_cache

from dotenv import load_dotenv
from pydantic import BaseModel


load_dotenv()


class Settings(BaseModel):
    app_name: str = "STDU Campus Service"
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./stdu_wechat.db")
    secret_key: str = os.getenv("SECRET_KEY", "change-me-before-production")
    wechat_token: str = os.getenv("WECHAT_TOKEN", "change-me")
    wechat_appid: str = os.getenv("WECHAT_APPID", "")
    wechat_appsecret: str = os.getenv("WECHAT_APPSECRET", "")
    wechat_oauth_redirect_uri: str = os.getenv(
        "WECHAT_OAUTH_REDIRECT_URI",
        "https://example.com/wechat/oauth/callback",
    )
    qq_appid: str = os.getenv("QQ_APPID", "")
    qq_app_secret: str = os.getenv("QQ_APP_SECRET", "")
    base_url: str = os.getenv("BASE_URL", "https://example.com")
    timezone: str = os.getenv("APP_TIMEZONE", "Asia/Shanghai")

    @property
    def normalized_base_url(self) -> str:
        return self.base_url.rstrip("/")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
