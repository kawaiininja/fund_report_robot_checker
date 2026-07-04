"""结构日志 — structlog 配置（可选依赖，未安装时降级为 print）"""

import logging


def setup_logging(level: str = "DEBUG") -> None:
    try:
        import structlog
        structlog.configure(
            processors=[
                structlog.stdlib.filter_by_level,
                structlog.stdlib.add_logger_name,
                structlog.stdlib.add_log_level,
                structlog.stdlib.PositionalArgumentsFormatter(),
                structlog.processors.TimeStamper(fmt="iso"),
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                structlog.dev.ConsoleRenderer(),
            ],
            context_class=dict,
            logger_factory=structlog.stdlib.LoggerFactory(),
            wrapper_class=structlog.stdlib.BoundLogger,
            cache_logger_on_first_use=True,
        )
    except ImportError:
        pass
    logging.basicConfig(format="%(message)s", level=getattr(logging, level.upper()))


def get_logger(name: str = "fund-extract"):
    try:
        import structlog
        return structlog.get_logger(name)
    except ImportError:
        import logging as _logging
        return _logging.getLogger(name)
