# CODEBUDDY.md This file provides guidance to CodeBuddy when working with code in this repository.

## Project Overview

定期报告数字员工 — 基金定期报告智能审核与辅助修订系统。前后端分离架构：FastAPI 后端 + Vue 3 前端。

## Common Commands

### Backend
```bash
# Install dependencies
cd backend && pip install -r requirements.txt

# Read existing .env first (never create a new one)
cat backend/.env

# Start PostgreSQL & Redis via Docker (check existing containers first)
docker ps -a | grep audit
docker start audit-postgres audit-redis  # if containers exist
# OR: docker-compose up -d postgres redis  # if no containers yet

# Database migration (first run)
cd backend && alembic upgrade head
python -m app.seed  # seed initial data

# Start dev server
cd backend && uvicorn app.main:app --reload --port 8000

# Run tests
cd backend && pytest
cd backend && pytest tests/test_specific.py  # single test file
cd backend && pytest tests/test_specific.py::test_func  # single test
```

### Frontend
```bash
cd frontend && npm install
cd frontend && npm run dev    # dev server on :5173, proxies /api → localhost:8000
cd frontend && npm run build  # production build
cd frontend && npm run test   # vitest
```

### Service URLs
- Backend API: http://localhost:8000
- API Docs: http://localhost:8000/docs
- Frontend: http://localhost:5173
- Database: postgresql://audit:auditpwd123@localhost:5432/auditdb

## Architecture

### Backend (FastAPI + SQLAlchemy + PostgreSQL + Redis)

**Entry**: `backend/app/main.py` — registers 16+ routers under `/api`, sets up CORS + upload auth middleware, lifespan manages DB connection test and file scanner.

**Layered structure**: Router → Service → Model, strict unidirectional dependency.

**Core data flow** (two chained pipelines):
1. **Extraction Pipeline** (`services/extraction_pipeline.py`): File upload → PDF/DOCX parse → 5-stage preprocessing → LLM structured extraction (5 tasks) → ExtractionDispatcher (numerical/regex + text/LLM dual-channel) → persist to 5 `extracted_*` tables
2. **Audit Pipeline** (`services/audit_pipeline.py`): Triggered after extraction → three parallel channels:
   - **RulesEngine** (`services/rules_engine.py`): DSL rules + registry rules (decorator pattern, 15 categories) + legacy_engine (core business rules)
   - **DBValidator** (`services/db_validator.py`): database-level validation
   - **TextAuditor** (`services/text_auditor.py`): AI text audit
   → Result aggregation → LLM batch review (5 concurrent, semaphore) → Issue persistence

**Models** (`models/models.py`): 18 SQLAlchemy models. Key entities: User, Fund, Report, AuditIssue, Rule (self-referencing tree), AuditSession, AuditTask, ExtractionProfile, Document. All use UUID PKs, `DateTime(timezone=True)`. Large fields (raw_text, content_html) are separated from metadata (parsed_structure JSONB).

**LLM dual-model** (`core/llm_client.py`): `get_audit_client()` for extraction/audit (precision), `get_chat_client()` for conversation (low-latency streaming, falls back to audit config if empty). Features: auto-retry with backoff, JSON extraction/repair (4-level strategy), token estimation.

**Auth** (`core/security.py` + `core/rbac.py`): JWT (access 15min + refresh 7d). RBAC hierarchy: admin(4) > rule_admin(3) > reviewer(2) > auditor(1) = fund_accountant(1). `require_role()` allows all equal or higher.

**Key infrastructure**:
- `core/rate_limiter.py`: Redis sorted-set sliding window, Lua atomic script, graceful degradation if Redis unavailable
- `core/audit_middleware.py`: sync/async dual interface, non-blocking
- `core/uploads_auth.py`: ASGI middleware for `/uploads/*`, JWT verification (header or query param)
- `core/file_safety.py`: path traversal prevention
- `services/scanner.py`: filesystem watcher with configurable interval

**Rules system**: `services/rules/registry.py` — decorator-based registration with 15 categories. `services/rules/legacy_engine.py` (60KB) contains the core business rule logic. `services/dsl_engine.py` supports dynamic rules from `rule_config` table.

**Report templates**: `services/report_template.py` — registry pattern matching report types to extraction/audit configurations.

**Database migrations**: `alembic/versions/` — 8 migration files. Always read existing `.env` for DATABASE_URL.

### Frontend (Vue 3 + Pinia + Vite)

**Entry**: `frontend/src/main.ts` → creates Vue app with Pinia + Router.

**No UI component library** — all components are hand-written CSS (CSS variables system in `styles/variables.css`). ECharts 6 for charts (tree-shaken imports).

**Router** (`router/index.ts`): History mode, all views lazy-loaded. Navigation guard checks: public pages → JWT expiry → role-based access. Key routes: `/dashboard`, `/reports`, `/audit/:reportId`, `/issues`, `/rules`, `/admin` (requires admin role).

**API layer** (`api/client.ts`): Axios instance with baseURL `/api`. Request interceptor injects JWT. Response interceptor handles 401 with **token refresh queue** — concurrent 401s trigger only one refresh, others queue and retry after. Each API module has `mapXxx()` functions converting snake_case → camelCase.

**SSE streaming** (`api/robot.ts`): Robot chat uses raw `fetch` + `ReadableStream` parsing, not Axios. Event types: `session`, `thinking`, `chunk`, `done`.

**State management**: Two Pinia stores (Setup Store style):
- `stores/app.ts`: currentUser, isLoggedIn, navigation, robotChatOpen
- `stores/audit.ts`: full audit workflow state — report data, issues, audit progress polling (3s interval), robot chat

**Security**: DOMPurify dual config — `sanitizeReportHtml()` (rich tags for report content) and `sanitizeChatHtml()` (basic tags only). JWT stored in localStorage.

**Styles**: No CSS preprocessor. CSS variables for theming (`--primary: #1E5BB5`). Scoped styles per component. Global component classes in `styles/components.css`.

### Important Conventions

- **Backend**: All API routes under `/api` prefix. FastAPI `Depends()` for DB sessions and auth. Pydantic schemas in `schemas/` for request/response DTOs.
- **Frontend**: Vue 3 Composition API with `<script setup>`. Pinia Setup Store pattern (`defineStore('name', () => {...})`). Path alias `@` → `src/`.
- **Database**: Always use `alembic revision --autogenerate` for schema changes. Never modify migrations after they've been applied.
- **Startup order**: PostgreSQL + Redis containers → backend uvicorn → frontend npm run dev. Check existing containers before creating new ones.
