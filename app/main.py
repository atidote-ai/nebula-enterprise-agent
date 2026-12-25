"""FastAPI 应用入口模块。

负责初始化 FastAPI 实例、管理应用生命周期资源、提供健康检查接口，并挂载各业务路由。
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, status
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.api.audit import router as audit_router
from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.finance import router as finance_router
from app.api.knowledge import router as knowledge_router
from app.api.portal import router as portal_router
from app.api.rbac import router as rbac_router
from app.api.sql_query import router as sql_query_router
from app.api.workflow import router as workflow_router
from app.core.config import settings
from app.db.mysql_client import ping_mysql
from app.db.redis_client import close_redis, ping_redis

# 静态前端资源目录（与启动工作目录解耦，基于当前模块路径定位）
STATIC_DIR = Path(__file__).resolve().parent / "static"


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

# 挂载身份认证、对话业务、企业知识库、智能问数、门户聚合、财务毛利（仅admin）、RBAC 角色、审计监控与受控审批流路由
app.include_router(auth_router)
app.include_router(chat_router)
app.include_router(knowledge_router)
app.include_router(sql_query_router)
app.include_router(portal_router)
app.include_router(finance_router)
app.include_router(rbac_router)
app.include_router(audit_router)
app.include_router(workflow_router)

# 挂载前端静态资源目录（目录缺失时不阻断应用启动）
app.mount("/static", StaticFiles(directory=str(STATIC_DIR), check_dir=False), name="static")


@app.get("/", include_in_schema=False, summary="Web 交互前端入口")
async def serve_frontend() -> Response:
    """若前端入口页存在则返回单页应用，否则返回后端就绪状态 JSON。"""
    index_file = STATIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, media_type="text/html; charset=utf-8")
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "ok", "message": "Nebula OS V2.0 API Ready"},
    )


@app.get("/health", status_code=status.HTTP_200_OK, summary="服务健康检查")
async def health_check() -> dict[str, int | str]:
    """健康检查接口，返回基础服务状态及 Redis、MySQL 连通状态。"""
    redis_ok = await ping_redis()
    # MySQL 探活为同步阻塞 IO，放入线程池执行避免阻塞 FastAPI 事件循环
    mysql_ok = await asyncio.to_thread(ping_mysql)
    all_ok = redis_ok and mysql_ok

    if all_ok:
        message = "服务运行正常"
    elif not redis_ok and not mysql_ok:
        message = "基础服务正常，但 Redis 与 MySQL 连接异常"
    elif not redis_ok:
        message = "基础服务正常，但 Redis 连接异常"
    else:
        message = "基础服务正常，但 MySQL 连接异常"

    return {
        "code": status.HTTP_200_OK,
        "status": "ok" if all_ok else "degraded",
        "message": message,
        "redis": "connected" if redis_ok else "disconnected",
        "mysql": "connected" if mysql_ok else "unavailable",
    }
