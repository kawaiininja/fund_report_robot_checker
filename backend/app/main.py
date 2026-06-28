"""主应用入口"""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .core.config import settings
from .routers import auth, reports, issues, tasks, robot, analytics, admin, rules, scanner
from .routers import search, scan_tasks, audit_tasks, extraction_profiles, docs
from .routers import reconciliation, rule_config, funds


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

    try:
        from .services.ufa.rules_manager import get_ufa_rules_manager
        manager = get_ufa_rules_manager()
        snapshot = manager.load_at_startup(
            settings.UFA_RULES_DIR or None,
            fail_fast=settings.UFA_RULES_FAIL_FAST,
        )
        status = manager.status()
        print(
            "[startup] UFA rules loaded:"
            f" dir={status.get('rules_dir') or '(builtin only)'},"
            f" current_rules={status.get('reconciliation_current', 0)},"
            f" parse_errors={len(status.get('parse_errors', []))}"
        )
    except Exception as e:
        print(f"[startup] UFA rules load FAILED: {e}")
        if settings.UFA_RULES_FAIL_FAST:
            raise

    # 自动启动文件夹扫描（如果配置了 SCAN_WATCH_DIR）
    if settings.SCAN_WATCH_DIR:
        try:
            from .services.scanner import configure_scanner, start_scan_loop
            configure_scanner(
                watch_dir=settings.SCAN_WATCH_DIR,
                target_dir=settings.scan_target_dir or None,
            )
            await start_scan_loop(interval_seconds=settings.SCAN_INTERVAL_SECONDS)
            print(f"[startup] Folder scanner started: {settings.SCAN_WATCH_DIR}")
        except Exception as e:
            print(f"[startup] Folder scanner FAILED: {e}")

    yield

    # 关闭时清理
    try:
        from .services.scanner import stop_scan_loop
        await stop_scan_loop()
    except Exception:
        pass

    engine.dispose()
    print("[shutdown] Database engine disposed")


app = FastAPI(
    title="定期报告数字员工 API",
    version="1.1.0",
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

# 上传文件鉴权中间件（吸收自 Kimi）
from .core.uploads_auth import AuthorizedUploadsMiddleware
app.add_middleware(AuthorizedUploadsMiddleware)

# 注册路由 — 原有
app.include_router(auth.router, prefix="/api", tags=["认证"])
app.include_router(reports.router, prefix="/api", tags=["报告"])
app.include_router(issues.router, prefix="/api", tags=["问题"])
app.include_router(tasks.router, prefix="/api", tags=["任务"])
app.include_router(robot.router, prefix="/api", tags=["审文对话"])
app.include_router(analytics.router, prefix="/api", tags=["统计报表"])
app.include_router(admin.router, prefix="/api", tags=["系统管理"])
app.include_router(rules.router, prefix="/api", tags=["规则管理"])
app.include_router(scanner.router, prefix="/api", tags=["文件夹扫描"])

# 注册路由 — 新增（吸收自 Kimi）
app.include_router(search.router, prefix="/api/search", tags=["全局搜索"])
app.include_router(scan_tasks.router, prefix="/api/scan-tasks", tags=["扫描任务"])
app.include_router(audit_tasks.router, prefix="/api/audit-tasks", tags=["审核任务"])
app.include_router(extraction_profiles.router, prefix="/api/extraction-profiles", tags=["提取规则配置"])
app.include_router(docs.router, prefix="/api/docs", tags=["文档管理"])
app.include_router(reconciliation.router, prefix="/api", tags=["钩稽比对"])
app.include_router(rule_config.router, prefix="/api", tags=["动态规则配置"])
app.include_router(funds.router, prefix="/api", tags=["基金产品管理"])


@app.get("/api/health")
async def health():
    return {"status": "ok", "version": "1.1.0"}
