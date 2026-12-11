"""本地 vLLM 推理服务 provider（OpenAI 兼容接口）。

用途：评测微调后的 Qwen3-8B。
vLLM 单实例同时挂载底座权重与 LoRA 增量，靠 model 名切换两组：
  qwen3-8b-base    → A 组（原始模型）
  qwen3-audit-lora → B 组（微调后）

三条硬约定（缺一条结果就不可复现/不可比）：
  1. temperature=0 —— 云端 provider 未显式设温度，走服务端默认值，结果带随机性；
     本地评测必须固定为贪心解码，A/B 两组的差异才能归因到模型本身。
  2. enable_thinking=False —— 训练用的是 qwen3_nothink 模板，若走默认模板
     会在输出前先输一段 think 思考块，JSON 解析必然失败。
  3. max_tokens 给足 —— 输出被截断等价于格式损坏，整个判定点判错。

环境变量：
  LOCAL_BASE_URL   默认 http://127.0.0.1:8000/v1
  LOCAL_API_KEY    默认 EMPTY（vLLM 不校验）
  LOCAL_MAX_TOKENS 默认 4096
  AUDIT_LLM_MODEL / LOCAL_MODEL 覆盖模型名（--model-name 走前者）
"""
import asyncio
import logging
import os

from openai import AsyncOpenAI

from model.common import api_semaphore, client_timeout
from model.naming import model_name
from model.usage import record_token_usage

logger = logging.getLogger("PDF-Audit-API")

DEFAULT_MODEL = "qwen3-8b-base"
DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_MAX_TOKENS = 6144

_client = None


def current_model() -> str:
    return model_name("local", DEFAULT_MODEL)


def base_url() -> str:
    return (os.environ.get("LOCAL_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")


def get_local_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(
            api_key=os.environ.get("LOCAL_API_KEY") or "EMPTY",
            base_url=base_url(),
            timeout=client_timeout(),
            max_retries=0,
        )
    return _client


async def localAPI(prompt, priority=0, retry_count=3, _tag=None):
    client = get_local_client()
    model = current_model()
    max_tokens = int(os.environ.get("LOCAL_MAX_TOKENS", DEFAULT_MAX_TOKENS))
    for attempt in range(retry_count):
        try:
            async with api_semaphore.context(priority):
                completion = await client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.0,
                    top_p=1.0,
                    max_tokens=max_tokens,
                    extra_body={"chat_template_kwargs": {"enable_thinking": False}},
                )
                if completion.usage:
                    await record_token_usage(
                        completion.usage, provider="local", model=model, tag=_tag
                    )
                return completion.choices[0].message.content
        except Exception as e:
            logger.error(f"本地推理失败 (尝试 {attempt+1}/{retry_count}): {e}")
            if attempt < retry_count - 1:
                await asyncio.sleep(2)
            else:
                logger.critical(f"本地推理彻底失败，已达到最大重试次数 {retry_count}")
                return ""
    return ""
