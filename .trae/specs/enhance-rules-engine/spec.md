# 钩稽规则引擎优化 Spec

## Why
当前钩稽规则引擎（`rules_engine.py`与`db_validator.py`）存在规则与参数严重硬编码、数据提取与校验逻辑深度耦合、单体文件过于庞大等问题。为了提升系统的灵活性、鲁棒性和可维护性，需要向配置化、动态化、模块化方向演进，并支持前端可视化管理。

## What Changes
- 引入轻量级领域特定语言 (DSL)，将数学公式与条件判断抽象为配置。
- 增加数据标准化层（Data Abstraction Layer），将 Markdown/LLM 提取结果统一转化为 Pydantic/DataFrame 模型，解耦正则表达式。
- 重构单体文件，采用多目录模块化管理，并引入装饰器自动注册机制。
- 将阈值和规则开关抽取至数据库（RuleConfig），实现动态阈值。
- 提供面向前端的规则管理接口（UI集成），支持规则 CRUD 与热更新。
- **BREAKING**: 原有硬编码规则函数将被逐步迁移为 DSL 表达式或独立模块。

## Impact
- Affected specs: 钩稽规则校验引擎、系统配置管理。
- Affected code: `backend/app/services/rules_engine.py`, `backend/app/services/db_validator.py`, `backend/app/models/models.py` 以及相关 API 路由。

## ADDED Requirements
### Requirement: 规则 DSL 配置化
系统应支持通过 JSON/YAML 或轻量表达式引擎定义数学钩稽与逻辑判断规则。

### Requirement: 数据标准化解耦
校验前需将所有非结构化数据标准化。
#### Scenario: Success case
- **WHEN** 引擎接收到提取的字典数据
- **THEN** 通过 Pydantic 模型将其转化为标准数据对象，供 DSL 规则直接进行数学计算

### Requirement: 动态阈值与可视化管理
规则阈值（如集中度上限、偏离度）需持久化至数据库，并提供 API 供前端动态修改。
#### Scenario: Success case
- **WHEN** 管理员通过 UI 修改 ETF 跟踪误差阈值为 3.0 并保存
- **THEN** 系统立即应用新阈值，下次校验无需重启服务

## MODIFIED Requirements
### Requirement: 规则模块化注册
现有的 `rules_engine.py` 需重构拆分，并采用 `@register_rule` 装饰器机制自动加载。
