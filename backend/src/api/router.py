from fastapi import APIRouter

from .routes.pages import router as pages_router
from .routes.system import router as system_router
from .routes.wechat import router as wechat_router


router = APIRouter()
router.include_router(system_router)
router.include_router(wechat_router)
router.include_router(pages_router)
