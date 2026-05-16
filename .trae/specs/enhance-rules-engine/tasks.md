# Tasks
- [ ] Task 1: 建立数据标准化层：定义 Pydantic 数据模型，负责在规则执行前清洗和标准化 `RuleContext` 中的数据。
- [ ] Task 2: 数据库结构扩展：在 `models.py` 中新增 `RuleConfig` 表，用于存储动态阈值、规则启停状态及 DSL 表达式。
- [ ] Task 3: 引入 DSL 引擎与动态配置机制：
  - [ ] SubTask 3.1: 选型并集成轻量级表达式引擎（如 `simpleeval` 或自定义 JSON 解释器）。
  - [ ] SubTask 3.2: 改造引擎执行器，使其从数据库读取配置并运行 DSL 规则。
- [ ] Task 4: 重构现有规则与模块化：
  - [ ] SubTask 4.1: 创建 `rules/` 子目录，引入 `@register_rule` 装饰器注册机制。
  - [ ] SubTask 4.2: 将原 `rules_engine.py` 和 `db_validator.py` 中的硬编码规则逐步迁移至 DSL 配置或独立子模块中。
- [ ] Task 5: 开发规则管理 API (UI集成)：编写 CRUD 接口，支持前端获取规则列表、修改阈值、启停规则等操作。

# Task Dependencies
- Task 1 无依赖
- Task 2 无依赖
- Task 3 依赖 Task 1 和 Task 2
- Task 4 依赖 Task 3
- Task 5 依赖 Task 2