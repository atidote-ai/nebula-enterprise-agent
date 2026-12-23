"""FastAPI 应用入口模块。

负责初始化 FastAPI 实例、管理应用生命周期资源、提供健康检查接口，并挂载各业务路由。
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, status

from app.api.chat import router as chat_router
from app.api.knowledge import router as knowledge_router
from app.core.config import settings
from app.db.redis_client import close_redis, ping_redis


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """管理应用启动与关闭时的基础设施资源（优雅释放 Redis 连接池）。"""
    yield
    await close_redis()


# 初始化 FastAPI 应用实例
app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="企业级智能知识库与问数助手（RAG + Agent 平台）后端服务",
    lifespan=lifespan,
)

# 挂载对话业务路由与企业知识库路由
app.include_router(chat_router)
app.include_router(knowledge_router)


@app.get("/health", status_code=status.HTTP_200_OK, summary="服务健康检查")
async def health_check() -> dict[str, int | str]:
    """健康检查接口，返回基础服务状态及 Redis 连通状态。"""
    redis_ok = await ping_redis()
    return {
        "code": status.HTTP_200_OK,
        "status": "ok" if redis_ok else "degraded",
        "message": "服务运行正常" if redis_ok else "基础服务正常，但 Redis 连接异常",
        "redis": "connected" if redis_ok else "disconnected",
    }
