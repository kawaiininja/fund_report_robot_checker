import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.orm import Session
from app.core.database import SessionLocal
from app.models.models import PageModuleRegistry

MODULES_DATA = [
    {
        "page_key": "rules_engine",
        "module_key": "_global",
        "display_name": "全局配置",
        "icon": "🌐",
        "rule_kind": None,
        "sort_order": 0,
        "config_schema": {
            "type": "object",
            "properties": {
                "activeTab": {"type": "string", "default": "classification"}
            }
        }
    },
    {
        "page_key": "rules_engine",
        "module_key": "classification",
        "display_name": "报告分类",
        "icon": "🏷️",
        "rule_kind": "classification",
        "sort_order": 10,
        "config_schema": {
            "type": "object",
            "properties": {
                "activeSubCategory": {"type": "string", "default": ""},
                "filters": {
                    "type": "object",
                    "properties": {
                        "search": {"type": "string", "default": ""},
                        "status": {"type": "string", "default": ""}
                    }
                },
                "page": {"type": "integer", "default": 1},
                "pageSize": {"type": "integer", "default": 20},
                "selectAll": {"type": "boolean", "default": False},
                "columnVisibility": {"type": "object", "default": {}}
            }
        }
    },
    {
        "page_key": "rules_engine",
        "module_key": "fundInfo",
        "display_name": "基金信息",
        "icon": "📊",
        "rule_kind": None,
        "sort_order": 20,
        "config_schema": {
            "type": "object",
            "properties": {
                "activeSheet": {"type": "string", "default": ""},
                "page": {"type": "integer", "default": 1},
                "pageSize": {"type": "integer", "default": 20},
                "search": {"type": "string", "default": ""},
                "reportType": {"type": "string", "default": ""},
                "columnVisibility": {"type": "object", "default": {}}
            }
        }
    },
    {
        "page_key": "rules_engine",
        "module_key": "extraction",
        "display_name": "数据提取",
        "icon": "📝",
        "rule_kind": None,
        "sort_order": 30,
        "config_schema": {
            "type": "object",
            "properties": {
                "activeSheet": {"type": "string", "default": ""},
                "page": {"type": "integer", "default": 1},
                "pageSize": {"type": "integer", "default": 20},
                "search": {"type": "string", "default": ""},
                "reportType": {"type": "string", "default": ""},
                "columnVisibility": {"type": "object", "default": {}},
                "acctActiveSheet": {"type": "string", "default": ""},
                "acctPage": {"type": "integer", "default": 1},
                "acctSearch": {"type": "string", "default": ""},
                "acctColumnVisibility": {"type": "object", "default": {}}
            }
        }
    },
    {
        "page_key": "rules_engine",
        "module_key": "reconciliation",
        "display_name": "钩稽公式",
        "icon": "🔗",
        "rule_kind": "reconciliation",
        "sort_order": 40,
        "config_schema": {
            "type": "object",
            "properties": {
                "activeSheet": {"type": "string", "default": ""},
                "page": {"type": "integer", "default": 1},
                "pageSize": {"type": "integer", "default": 20},
                "search": {"type": "string", "default": ""},
                "columnVisibility": {"type": "object", "default": {}}
            }
        }
    },
    # ---- 能力中心页 (page_key=capability_center) ----
    # 文字审核模块自 rules_engine 迁入；注册表条目是视图状态持久化的前提
    # （后端 upsert/patch_state 会校验模块存在且 is_active=true）。
    {
        "page_key": "capability_center",
        "module_key": "textAudit",
        "display_name": "文字审核",
        "icon": "✍️",
        "rule_kind": None,
        "sort_order": 20,
        "config_schema": {
            "type": "object",
            "properties": {
                "reportType": {"type": "string", "default": ""},
                "activeSubPanel": {"type": "string", "default": "dimensions"}
            }
        }
    },
    {
        "page_key": "rules_engine",
        "module_key": "rule_forms",
        "display_name": "规则编辑表单",
        "icon": "📝",
        "rule_kind": None,
        "sort_order": 99,
        "config_schema": {
            "type": "object",
            "properties": {}
        }
    },
    # ---- 统计分析页 (page_key=analytics) ----
    {
        "page_key": "analytics",
        "module_key": "_global",
        "display_name": "全局配置",
        "icon": "🌐",
        "rule_kind": None,
        "sort_order": 0,
        "config_schema": {
            "type": "object",
            "properties": {
                "hiddenModules": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                }
            },
        },
    },
    {
        "page_key": "analytics",
        "module_key": "hero",
        "display_name": "绩效总览",
        "icon": "🤖",
        "rule_kind": None,
        "sort_order": 10,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "kpi",
        "display_name": "KPI 指标",
        "icon": "📊",
        "rule_kind": None,
        "sort_order": 20,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "trend",
        "display_name": "审核量趋势",
        "icon": "📈",
        "rule_kind": None,
        "sort_order": 30,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "severity",
        "display_name": "问题严重度分布",
        "icon": "📉",
        "rule_kind": None,
        "sort_order": 40,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "radar",
        "display_name": "能力雷达",
        "icon": "🕸️",
        "rule_kind": None,
        "sort_order": 50,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "heatmap",
        "display_name": "处理节奏热力图",
        "icon": "🔥",
        "rule_kind": None,
        "sort_order": 60,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "top_rules",
        "display_name": "Top 规则排行",
        "icon": "🏆",
        "rule_kind": None,
        "sort_order": 70,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "timeline",
        "display_name": "成长时间线",
        "icon": "📅",
        "rule_kind": None,
        "sort_order": 80,
        "config_schema": {"type": "object", "properties": {}},
    },
    {
        "page_key": "analytics",
        "module_key": "cost",
        "display_name": "节省人工成本",
        "icon": "💰",
        "rule_kind": None,
        "sort_order": 90,
        "config_schema": {"type": "object", "properties": {}},
    },
]

# 已迁移出原页面的历史模块（不在 MODULES_DATA 中）：seed 时将其置为停用，
# 防止注册表残留模块在前端 tab 栏形成无内容的幽灵入口。
# - rules_engine/textAudit：文字审核模块已迁入能力中心页（/capabilities）
# - rules_engine/accountExtraction：账务提取已并入数据提取 tab（前端合并，2026-08-04）
DEPRECATED_MODULES = [
    ("rules_engine", "textAudit"),
    ("rules_engine", "accountExtraction"),
]

def seed_modules(db: Session = None):
    should_close = False
    if db is None:
        db = SessionLocal()
        should_close = True

    try:
        inserted = 0
        for data in MODULES_DATA:
            existing = db.query(PageModuleRegistry).filter(
                PageModuleRegistry.page_key == data["page_key"],
                PageModuleRegistry.module_key == data["module_key"]
            ).first()
            if not existing:
                module = PageModuleRegistry(**data)
                db.add(module)
                inserted += 1
            else:
                # Update existing
                for k, v in data.items():
                    setattr(existing, k, v)
        deactivated = 0
        for page_key, module_key in DEPRECATED_MODULES:
            stale = db.query(PageModuleRegistry).filter(
                PageModuleRegistry.page_key == page_key,
                PageModuleRegistry.module_key == module_key,
                PageModuleRegistry.is_active == True,
            ).first()
            if stale:
                stale.is_active = False
                deactivated += 1
        db.commit()
        print(f"Seed complete: Inserted {inserted} modules, updated existing, deactivated {deactivated} deprecated.")
    except Exception as e:
        db.rollback()
        print(f"Error seeding modules: {e}")
    finally:
        if should_close:
            db.close()

if __name__ == "__main__":
    seed_modules()
