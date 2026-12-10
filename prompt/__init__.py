"""49 条规则 / 6 模块 Prompt 包 + 规则 3 专项扫描。"""

from prompt.assemble import build_full_text, build_rule3_scan_prompt, prompt_rule

__all__ = ["prompt_rule", "build_rule3_scan_prompt", "build_full_text"]
