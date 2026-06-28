# 基金数据批量提取

基于 [`docs/数据提取规则.md`](../../docs/数据提取规则.md) v2.1 的独立 CLI 工具：规则（python-docx 表格）与 LLM 双通道并行，合并后导出 Excel + SQLite。

## 安装

```bash
cd backend
pip install -r requirements.txt
```

需配置 `LLM_API_KEY`（及 `app` 相关环境）方可启用 LLM 通道；仅规则提取时使用 `--skip-llm`。

## 用法

```bash
cd backend
python -m fund_extraction.cli \
  --input-dir /path/to/华安基金报告 \
  --output-dir ./output \
  --fund-types QDII,主动权益类,债券型,被动指数型,货币型
```

### 常用参数

| 参数 | 说明 |
|------|------|
| `--skip-llm` | 仅规则通道（默认推荐批跑） |
| `--llm-only` | 仅 LLM（调试） |
| `--limit N` | 最多处理 N 个文件 |
| `--no-huaan-filter` | 不过滤路径中的「华安基金」 |
| `--debug-dir ./debug` | 每文件输出 JSON |

## 输出

| 文件 | 说明 |
|------|------|
| `fund_data_v2.xlsx` | 7 个 Sheet |
| `fund_data_v2.db` | SQLite 7 表 |
| `conflicts.jsonl` | 规则/LLM 字段冲突 |
| `extraction_stats.json` / `.md` | 统计报告 |

## 模块结构

- `rule_extractor.py` — `FundDataRuleExtractor`
- `extractors/` — 基本情况、财务、净值、组合、份额、费用、持有人
- `llm_channel.py` — 包装 `app.services.extraction`
- `merger.py` — 双通道合并
- `exporters/` — Excel / SQLite

## 测试

```bash
cd backend
pytest tests/fund_extraction/ -q
```
