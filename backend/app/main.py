"""主应用入口"""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .core.config import settings
from .routers import auth, reports, issues, tasks, robot, analytics, admin, rules


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动/关闭"""
    # 启动时测试数据库连接
    from .core.database import engine
    from sqlalchemy import text
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        print("[startup] Database connection: OK")
    except Exception as e:
        print(f"[startup] Database connection FAILED: {e}")
    yield
    # 关闭时清理
    engine.dispose()
    print("[shutdown] Database engine disposed")


app = FastAPI(
    title="定期报告数字员工 API",
    version="1.0.0",
    description="面向公募基金定期报告的智能审核与辅助修订系统",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(auth.router, prefix="/api", tags=["认证"])
app.include_router(reports.router, prefix="/api", tags=["报告"])
app.include_router(issues.router, prefix="/api", tags=["问题"])
app.include_router(tasks.router, prefix="/api", tags=["任务"])
app.include_router(robot.router, prefix="/api", tags=["审文对话"])
app.include_router(analytics.router, prefix="/api", tags=["统计报表"])
app.include_router(admin.router, prefix="/api", tags=["系统管理"])
app.include_router(rules.router, prefix="/api", tags=["规则管理"])


@app.get("/api/health")
async def health():
    return {"status": "ok", "version": "1.0.0"}
