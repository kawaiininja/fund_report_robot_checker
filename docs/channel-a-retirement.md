# 通道 A（DSL / @register_rule）退役说明

**状态**：已退役（2026-07）  
**一期**：从 `audit_pipeline` 数值子任务摘除  
**二期**：文案/文档/默认值清理；历史数据保留

## 原因

- `services/rules/` 装饰器实现包已删除
- `run_rules` 只加载 `UnifiedRule(enabled + status=production)`，生产库为 0
- dispatcher 无可用的 `python_decorator` 执行路径

## 现行审核通道

| 通道 | 角色 |
|------|------|
| U | UFA 底稿 + 确定性勾稽（主硬勾稽） |
| B | DB 跨期/阈值等 |
| C | LLM 文字审核 |

## 保留

- Rules 管理页 / `UnifiedRule` / dry-run API / `rules_engine.run_rules`（仅管理端）
- 历史 `audit_issue.issue_source=rule`（前端展示为「规则引擎（历史）」）

## 复活条件

1. 恢复可执行规则实现（装饰器包或 production UnifiedRule + 可用引擎）
2. 评估是否重新挂入 `audit_pipeline`
3. 更新本说明与 AGENTS.md
