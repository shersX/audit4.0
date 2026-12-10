"""LLM provider 注册表，供 app 与 eval 切换模型。"""
import os
from collections.abc import Awaitable, Callable

from model.ali import aliAPI, current_model as ali_model
from model.aws import awsAPI, current_model as aws_model
from model.doubao import current_model as doubao_model
from model.doubao import doubaoAPI
from model.hunyuan import current_model as hunyuan_model
from model.hunyuan import hunyuanAPI
from model.local import current_model as local_model
from model.local import localAPI

LLMCallable = Callable[..., Awaitable[str]]

PROVIDERS: dict[str, LLMCallable] = {
    "hunyuan": hunyuanAPI,
    "doubao": doubaoAPI,
    "ali": aliAPI,
    "aws": awsAPI,
    "local": localAPI,
}

DEFAULT_PROVIDER = "hunyuan"

# 各渠道当前生效的模型名（AUDIT_LLM_MODEL / <PROVIDER>_MODEL 会覆盖默认值）
_MODEL_RESOLVERS: dict[str, Callable[[], str]] = {
    "hunyuan": hunyuan_model,
    "doubao": doubao_model,
    "ali": ali_model,
    "aws": aws_model,
    "local": local_model,
}


def resolve_provider(provider: str | None = None) -> str:
    return (provider or os.environ.get("AUDIT_LLM_PROVIDER") or DEFAULT_PROVIDER).lower()


def resolve_model(provider: str | None = None) -> str:
    """返回该 provider 当前实际会调用的模型名（已应用环境变量覆盖）。"""
    name = resolve_provider(provider)
    if name not in _MODEL_RESOLVERS:
        available = ", ".join(sorted(_MODEL_RESOLVERS))
        raise ValueError(f"未知模型 provider: {name}，可选: {available}")
    return _MODEL_RESOLVERS[name]()


def get_llm_api(provider: str | None = None) -> LLMCallable:
    name = resolve_provider(provider)
    if name not in PROVIDERS:
        available = ", ".join(sorted(PROVIDERS))
        raise ValueError(f"未知模型 provider: {name}，可选: {available}")
    return PROVIDERS[name]
