"""主应用入口"""

from .services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .core.config import settings
from .core.llm_client import ZeroLlmModeEnabled
from .routers import auth, reports, issues, tasks, robot, analytics, admin, rules, scanner
from .routers import search, scan_tasks, audit_tasks, extraction_profiles, docs
from .routers import reconciliation, rule_config, funds
from .routers import templates
from .routers import issue_library
from .routers import fund_info
from .routers import extraction_rules
from .routers import account_extraction_rules
from .routers import account_data
from .routers import audit_data
from .routers import formula_editor
from .routers import reconciliation_rules_excel
from .routers import page_config
from .routers import dictionary
from .routers import metrics
from .routers import text_audit_config
from .routers import channel_l
from .routers import memory
from .routers import api_keys
from .routers import integration
from .routers import mcp_server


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

    # 上传目录自检：/tmp 等临时路径会被操作系统清理，源文件丢失后
    # 重跑审核无法重建 content_html（见 test_audit_pipeline_missing_docx_guard）
    from .core.file_safety import UPLOAD_ROOT, ensure_upload_root
    ensure_upload_root()
    if str(UPLOAD_ROOT).startswith(("/tmp", "/var/folders", "/private/tmp")):
        print(
            f"[startup] WARNING: UPLOAD_DIR 位于系统临时目录 {UPLOAD_ROOT}，"
            "上传的报告源文件会被操作系统清理，请改用持久目录"
        )

    # 启动时自动注册/更新页面模块配置
    try:
        from scripts.seed_page_modules import seed_modules
        seed_modules()
        print("[startup] Page config modules registry seeded.")
    except Exception as e:
        print(f"[startup] Page config modules seeding FAILED: {e}")

    try:
        from .services.ufa.rules_manager import get_ufa_rules_manager
        manager = get_ufa_rules_manager()
        snapshot = manager.load_at_startup(
            fail_fast=settings.UFA_RULES_FAIL_FAST,
        )
        status = manager.status()
        from .services.ufa.fund_extractor_bridge import fund_extractor_status
        fx = fund_extractor_status()
        print(
            "[startup] UFA rules loaded from DB:"
            f" current_rules={status.get('reconciliation_current', 0)},"
            f" parse_errors={len(status.get('parse_errors', []))},"
            f" extract_pipeline={fx.get('source', 'none')}"
        )
    except Exception as e:
        print(f"[startup] UFA rules load FAILED: {e}")
        if settings.UFA_RULES_FAIL_FAST:
            raise

    # 规则热重载监听：Redis 广播优先，降级 30s 轮询 ruleset_revision。
    # 不启动则运行中的进程永远用启动时的规则快照（纯 DB 变更感知不到）。
    try:
        from .services.worker_sync_service import start_reload_listener
        start_reload_listener()
        print("[startup] Rules reload listener started")
    except Exception as e:
        print(f"[startup] Rules reload listener FAILED: {e}")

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

    # 重投被重启打断的报告（内存中排队的提取/审核任务会随进程丢失）
    try:
        from .services.extraction_pipeline import resume_interrupted_pipelines
        resumed = await resume_interrupted_pipelines()
        if resumed["extract"] or resumed["audit"]:
            print(
                f"[startup] Resumed interrupted pipelines:"
                f" extract={resumed['extract']} audit={resumed['audit']}"
            )
    except Exception as e:
        print(f"[startup] Interrupted pipeline resume FAILED: {e}")

    # 页面配置定期清理任务
    try:
        from .core.database import SessionLocal
        from .services.page_config_service import clean_expired_drafts, clean_old_change_logs
        import asyncio

        async def _page_config_cleanup_loop():
            # 启动时先执行一次
            try:
                def _cleanup():
                    with SessionLocal() as db:
                        clean_expired_drafts(db)
                        clean_old_change_logs(db, retention_days=90)
                await asyncio.to_thread(_cleanup)
            except Exception as e:
                print(f"[cleanup] Initial page config cleanup FAILED: {e}")

            while True:
                try:
                    await asyncio.sleep(3600 * 24)  # 每天执行一次
                    await asyncio.to_thread(_cleanup)
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    print(f"[cleanup] Page config cleanup FAILED: {e}")
        
        cleanup_task = asyncio.create_task(_page_config_cleanup_loop())
        app.state.page_config_cleanup_task = cleanup_task
        print("[startup] Page config cleanup loop started")
    except Exception as e:
        print(f"[startup] Page config cleanup loop initialization FAILED: {e}")

    yield

    # 关闭时清理
    if hasattr(app.state, "page_config_cleanup_task"):
        app.state.page_config_cleanup_task.cancel()

    try:
        from .services.worker_sync_service import stop_reload_listener
        stop_reload_listener()
    except Exception:
        pass

    try:
        from .services.scanner import stop_scan_loop
        await stop_scan_loop()
    except Exception:
        pass

    try:
        from .core.llm_client import close_llm_clients
        await close_llm_clients()
        print("[shutdown] LLM clients closed")
    except Exception as e:
        print(f"[shutdown] LLM clients close FAILED: {e}")

    engine.dispose()
    print("[shutdown] Database engine disposed")


app = FastAPI(
    title="定期报告数字员工 API",
    version="1.1.0",
    description="面向公募基金定期报告的智能审核与辅助修订系统",
    lifespan=lifespan,
)


@app.exception_handler(ZeroLlmModeEnabled)
async def zero_llm_mode_handler(request: Request, exc: ZeroLlmModeEnabled):
    """零 LLM 模式统一 503（顶层 JSON，与 response_model/LLM_API_KEY 判空不冲突）。"""
    return JSONResponse(
        status_code=503,
        content={
            "code": "ZERO_LLM_MODE_ENABLED",
            "message": "服务端已切换为纯规则模式，文字与智能对话审核请通过 HuaAnWork 平台执行",
        },
    )


# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from .core.trace_middleware import RequestIdMiddleware
app.add_middleware(RequestIdMiddleware)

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
app.include_router(templates.router, prefix="/api/report-templates", tags=["标准报告模板"])
app.include_router(issue_library.router, prefix="/api/issue-library", tags=["历史问题库"])
app.include_router(fund_info.router, prefix="/api/fund-info", tags=["基金信息表"])
app.include_router(extraction_rules.router, prefix="/api/extraction-rules", tags=["表格提取规则表"])
app.include_router(account_extraction_rules.router, prefix="/api/account-extraction-rules", tags=["账务数据提取规则表"])
app.include_router(account_data.router, prefix="/api", tags=["账务数据"])
app.include_router(audit_data.router, prefix="/api", tags=["审计报告数据"])
app.include_router(formula_editor.router, prefix="/api/formula-editor", tags=["公式编辑器"])
app.include_router(reconciliation_rules_excel.router, prefix="/api/recon-rules", tags=["勾稽规则表"])
app.include_router(page_config.router, prefix="/api/page-config", tags=["页面配置持久化"])
app.include_router(dictionary.router, prefix="/api", tags=["字典管理"])
app.include_router(metrics.router, prefix="/api", tags=["可观测性"])
app.include_router(text_audit_config.router, prefix="/api/text-audit-config", tags=["文字审核配置"])
app.include_router(channel_l.router, prefix="/api", tags=["通道L"])
app.include_router(memory.router, prefix="/api/memory", tags=["记忆模块"])
app.include_router(api_keys.router, prefix="/api", tags=["集成 API Key"])
app.include_router(integration.router, prefix="/api", tags=["集成网关"])
# MCP 位于根路径 /mcp（无 /api 前缀；/api/mcp 必须保持 404）。
app.include_router(mcp_server.router)


@app.get("/api/health")
async def health():
    from .services.worker_sync_service import get_worker_id
    from .services.ufa.rules_manager import get_ufa_rules_manager

    worker_id = get_worker_id()
    ufa_status = get_ufa_rules_manager().status()
    from .services.ufa.fund_extractor_bridge import fund_extractor_status
    fx_status = fund_extractor_status()

    # 规则修订号（DB 查询，失败时不影响 health）
    revision = 0
    # 通道 L 按需开关（缺失或读取失败默认开启）
    channel_l_ondemand = True
    try:
        from .core.database import SessionLocal
        from .services.rule_version_service import get_current_ruleset_revision
        from .services.channel_l_runtime import read_ondemand_enabled
        db = SessionLocal()
        try:
            revision = get_current_ruleset_revision(db)
            channel_l_ondemand = read_ondemand_enabled(db)
        finally:
            db.close()
    except Exception:
        pass

    return {
        "status": "ok",
        "version": "1.1.0",
        "llm_mode": "zero_llm" if settings.SERVER_ZERO_LLM_MODE else "standard",
        "worker_id": worker_id,
        "ruleset_revision": revision,
        "channel_l_ondemand_enabled": channel_l_ondemand,
        "rules_loaded": ufa_status.get("loaded", False),
        "rules_source": "db",
        "extract_pipeline": fx_status,
        "reconciliation_current": ufa_status.get("reconciliation_current", 0),
        "reconciliation_cross": ufa_status.get("reconciliation_cross", 0),
        "extraction_tables": ufa_status.get("extraction_tables", 0),
        "fund_count": ufa_status.get("fund_count", 0),
        "parse_errors": len(ufa_status.get("parse_errors", [])),
    }
