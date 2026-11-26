"""解构工坊 · 异构文件解析与字段抽取编排平台 后端服务入口。

启动：uvicorn app.main:app --host 127.0.0.1 --port 8004
健康检查：GET /api/health
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers import ROUTERS
from app.routers.replacement_console import router as replacement_console_router
from app.store import store

app = FastAPI(title="解构工坊 · 异构文件解析与字段抽取编排平台", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def ensure_replacement_demo() -> None:
    """启动时幂等准备 5 行旧件 / 6 行替换件的一致性演练轮次。"""
    from app.services.replacement_publish import replacement_publish_service

    replacement_publish_service.ensure_demo_scenario()

@app.get("/api/health")
def health() -> dict[str, object]:
    """健康检查：确认服务已经监听、示例数据已经就绪。"""
    return {"ok": True, "app": settings.app_name, "modules": len(store.module_names())}


@app.get("/api/overview")
def overview() -> dict[str, object]:
    """运营概览：把各业务模块的待处理量汇总成看板卡片。"""
    return store.overview()


# 专用发布控制台先于通用 /api/{module}/{entry_id} 路由注册；同一组能力同时挂在
# 独立前缀和重解析模块前缀下，方便从重解析页和结果投递侧引用同一回执。
app.include_router(replacement_console_router, prefix="/api/reparse-console")
app.include_router(replacement_console_router, prefix="/api/reparse_task")

# 资源路由含 /api/{module}，必须放在 health / overview 之后注册，
# 否则固定路径会被动态路径抢先匹配。
for module in ROUTERS:
    app.include_router(module.router)
