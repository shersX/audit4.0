# 30,000 RPM / 5,000,000 TPM
import asyncio
import logging
import os

from openai import AsyncOpenAI

from model.common import api_semaphore, client_timeout, create_completion
from model.naming import model_name
from model.usage import record_token_usage

logger = logging.getLogger("PDF-Audit-API")

DOUBAO_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_MODEL = "doubao-seed-2-1-pro-260628"

_doubao_client = None


def current_model() -> str:
    return model_name("doubao", DEFAULT_MODEL)


def get_doubao_client() -> AsyncOpenAI:
    global _doubao_client
    if _doubao_client is None:
        _doubao_client = AsyncOpenAI(
            base_url=DOUBAO_BASE_URL,
            api_key=os.environ.get("DOUBAO_API_KEY"),
            timeout=client_timeout(),
            max_retries=0,
        )
    return _doubao_client


async def doubaoAPI(prompt, priority=0, retry_count=3, _tag=None):
    """异步调用豆包 API，带重试机制。

    priority: 优先级（数值越小越优先，按 PDF 提交顺序传入）。
    _tag: 冒烟链路内部使用的逐路 tag，供 token 统计；API 层不传则默认 None。
    """
    client = get_doubao_client()
    model = current_model()
    for attempt in range(retry_count):
        try:
            async with api_semaphore.context(priority):
                completion = await create_completion(client, model, prompt)
                if completion.usage:
                    await record_token_usage(
                        completion.usage, provider="doubao", model=model, tag=_tag
                    )
                return completion.choices[0].message.content
        except Exception as e:
            logger.error(f"豆包 API 调用失败 (尝试 {attempt+1}/{retry_count}): {e}")
            if attempt < retry_count - 1:
                logger.info("等待3秒后重试...")
                await asyncio.sleep(3)
            else:
                logger.critical(f"豆包 API 调用彻底失败，已达到最大重试次数 {retry_count}")
                return ""
    return ""
