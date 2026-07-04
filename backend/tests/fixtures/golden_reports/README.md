# 黄金用例集

本目录存放用于统一规则治理回归测试的历史报告样本。

## 要求

- **数量**：≥ 20 份历史报告（覆盖股票型/债券型/货币型/QDII/ETF）
- **格式**：PDF 或 DOCX
- **命名**：`{基金代码}_{报告类型}_{年份}.pdf`，如 `040008_annual_2025.pdf`
- **预期结果**：每份报告对应一个 `.expected.json` 文件，记录现有逻辑执行结果作为基线

## 用途

| 阶段 | 用途 |
|------|------|
| 阶段二 | 分类规则 dry-run 与旧 filename_parser 逻辑一致性回归 |
| 阶段三 | Excel 勾稽 vs DB 勾稽执行结果差异校验（R1 红线，差异=0） |
| 阶段四 | dry-run vs production `result_hash` 偏差校验 |
| 阶段五 | 全量回归 + 灰度切换命中率偏差 < 5% |

## 补充方式

业务方需从历史报告库中选取 20+ 份代表性报告放入本目录，并运行：
```bash
cd backend && python scripts/rule_migration/generate_baseline.py  # 生成 .expected.json 基线
```

> 当前为占位目录，待业务方补充实际报告文件。
