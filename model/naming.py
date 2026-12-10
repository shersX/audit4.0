"""模型名解析：环境变量优先于代码默认值。

优先级（高 → 低）：
  1. AUDIT_LLM_MODEL    全局覆盖，改一处即可让所有渠道都换模型（eval 跑批常用）
  2. <PROVIDER>_MODEL   单渠道覆盖，如 ALI_MODEL / HUNYUAN_MODEL / DOUBAO_MODEL
  3. 代码里的 DEFAULT_MODEL

之所以放到独立模块而不是 registry.py：registry 会 import 三个 provider，
provider 又要读模型名，放 registry 里就是循环导入。
"""
import os


def model_name(provider: str, default: str) -> str:
    for key in ("AUDIT_LLM_MODEL", f"{provider.upper()}_MODEL"):
        value = (os.environ.get(key) or "").strip()
        if value:
            return value
    return default
