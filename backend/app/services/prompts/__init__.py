"""Prompt 模板管理"""

from pathlib import Path

PROMPTS_DIR = Path(__file__).parent


def load_prompt(filename: str) -> str:
    """加载 Prompt 模板文件"""
    filepath = PROMPTS_DIR / filename
    if not filepath.exists():
        raise FileNotFoundError(f"Prompt 模板文件不存在: {filepath}")
    return filepath.read_text(encoding="utf-8")
