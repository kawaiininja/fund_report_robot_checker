"""rule_migration 子包 —— 统一规则治理迁移脚本。

数字前缀脚本（002_/003_/...）仅作 CLI 入口，核心逻辑放在本包的非数字模块中，
便于被 seed.py / 其他脚本以 `from scripts.rule_migration.xxx import` 方式导入。
"""
