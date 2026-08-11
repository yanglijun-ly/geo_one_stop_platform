from fastapi import APIRouter

from app.api.v1 import articles, auth, dashboard, geo, media, prompts, publish, settings, uploads

api_router = APIRouter()
# 认证接口公开，放最前
api_router.include_router(auth.router)
api_router.include_router(dashboard.router)
api_router.include_router(articles.router)
api_router.include_router(prompts.router)
api_router.include_router(publish.router)
api_router.include_router(geo.router)
api_router.include_router(settings.router)
api_router.include_router(uploads.router)
api_router.include_router(media.router)
