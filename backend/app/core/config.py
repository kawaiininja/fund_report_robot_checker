import logging
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

logger = logging.getLogger(__name__)

# 开发环境默认密钥——用于标识未配置生产密钥的场景
_DEV_JWT_SECRET_DEFAULT = "dev-secret-change-in-production"


class Settings(BaseSettings):
    """应用配置——环境变量可覆盖"""

    # 数据库
    DATABASE_URL: str = "postgresql://user:pass@localhost:5432/auditdb"

    # JWT
    JWT_SECRET: str = _DEV_JWT_SECRET_DEFAULT
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # LLM — 审核模型（精度优先：JSON输出稳定、数值准确）
    LLM_API_KEY: str = ""
    LLM_API_BASE: str = "https://api.openai.com/v1"
    LLM_MODEL: str = "gpt-4o"

    # LLM — 对话模型（交互优先：低延迟、流式友好）
    # 留空则回退到审核模型配置
    LLM_CHAT_API_KEY: str = ""
    LLM_CHAT_API_BASE: str = ""
    LLM_CHAT_MODEL: str = ""

    # 文件上传
    # 禁止指向 /tmp 等系统临时目录：macOS 会定期清理 /tmp，容器内 /tmp 随重建丢失，
    # 源文件丢失后重跑审核会无法重建 content_html（见 test_audit_pipeline_missing_docx_guard）
    UPLOAD_DIR: str = str(Path.home() / ".audit-uploads")
    MAX_UPLOAD_SIZE_MB: int = 50

    # 审文对话知识图谱（留空则默认 <repo_root>/docs/agents）
    KG_DOCS_DIR: str = ""

    # Redis（任务进度存储）
    REDIS_URL: str = "redis://localhost:6379/0"
    TASK_PROGRESS_TTL_SECONDS: int = 86400

    # 文件夹扫描
    SCAN_WATCH_DIR: str = ""  # 监控的文件夹路径，空字符串表示不启用
    SCAN_TARGET_DIR: str = ""  # 扫描命中文件的目标目录
    SCAN_PROCESSED_DIR: str = ""  # 已废弃，等同 SCAN_TARGET_DIR
    SCAN_INTERVAL_SECONDS: int = 60  # 扫描间隔（秒）

    @property
    def scan_target_dir(self) -> str:
        """目标目录（兼容旧环境变量 SCAN_PROCESSED_DIR）"""
        return (self.SCAN_TARGET_DIR or self.SCAN_PROCESSED_DIR or "").strip()

    # 应用
    APP_DEBUG: bool = False
    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://localhost:5174"]

    # Channel U / UFA
    UFA_RULES_FAIL_FAST: bool = False

    # 周期性基金报告数字员工 × HuaAnWork 集成
    SERVER_ZERO_LLM_MODE: bool = False
    INTEGRATION_WEB_BASE_URL: str = ""
    ALLOW_SELF_SERVICE_API_KEYS: bool = False

    @property
    def repo_root(self) -> Path:
        return Path(__file__).resolve().parents[3]

    @field_validator("APP_DEBUG", mode="before")
    @classmethod
    def parse_debug(cls, v):
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator("UFA_RULES_FAIL_FAST", mode="before")
    @classmethod
    def parse_ufa_rules_fail_fast(cls, v):
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator(
        "SERVER_ZERO_LLM_MODE", "ALLOW_SELF_SERVICE_API_KEYS", mode="before"
    )
    @classmethod
    def parse_integration_bool_flags(cls, v):
        # 容忍 .env 尾随空白：先去首尾空白再小写
        if isinstance(v, str):
            normalized = v.strip().lower()
            if normalized in ("true", "1", "yes"):
                return True
            if normalized in ("false", "0", "no", "off"):
                return False
            raise ValueError("不是受支持的布尔值")
        return bool(v)

    @model_validator(mode="after")
    def _validate_jwt_secret(self):
        """生产环境（DEBUG=False）下拒绝使用默认弱密钥。"""
        if not self.JWT_SECRET or not self.JWT_SECRET.strip():
            raise ValueError("JWT_SECRET 不能为空，请通过环境变量配置")
        if self.JWT_SECRET == _DEV_JWT_SECRET_DEFAULT:
            if not self.APP_DEBUG:
                raise ValueError(
                    "检测到生产环境仍在使用默认 JWT_SECRET，请通过环境变量配置强随机密钥"
                )
            logger.warning(
                "JWT_SECRET 正在使用开发环境默认值，仅限本地调试，切勿用于生产部署"
            )
        return self

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
