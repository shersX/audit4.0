#deepseek-v4-pro 	TPM:1000000 / QPM:60
#	hy3-preview 	TPM:1000000 / QPM:60
import asyncio
import logging
import os

from openai import AsyncOpenAI

from model.common import api_semaphore, client_timeout, create_completion
from model.naming import model_name
from model.schemas import REVIEW_RESPONSE_FORMAT
from model.usage import record_token_usage

logger = logging.getLogger("PDF-Audit-API")

DEFAULT_MODEL = "hy4"

_hunyuan_client = None


def current_model() -> str:
    return model_name("hunyuan", DEFAULT_MODEL)


def get_hunyuan_client() -> AsyncOpenAI:
    global _hunyuan_client
    if _hunyuan_client is None:
        _hunyuan_client = AsyncOpenAI(
            api_key=os.environ.get("chenlei-yanfa200"),
            base_url="https://tokenhub.tencentmaas.com/v1",
            timeout=client_timeout(),
            max_retries=0,
        )
    return _hunyuan_client


async def hunyuanAPI(prompt, priority=0, retry_count=3, _tag=None):
    """异步调用混元 API，带重试机制。

    priority: 优先级（数值越小越优先，按 PDF 提交顺序传入）。
    _tag: 冒烟链路内部使用的逐路 tag，供 token 统计；API 层不传则默认 None。
    """
    client = get_hunyuan_client()
    model = current_model()
    for attempt in range(retry_count):
        try:
            async with api_semaphore.context(priority):
                completion = await create_completion(client, model, prompt)
                if completion.usage:
                    await record_token_usage(
                        completion.usage, provider="hunyuan", model=model, tag=_tag
                    )
                return completion.choices[0].message.content
        except Exception as e:
            logger.error(f"API调用失败 (尝试 {attempt+1}/{retry_count}): {e}")
            if attempt < retry_count - 1:
                logger.info("等待3秒后重试...")
                await asyncio.sleep(3)
            else:
                logger.critical(f"API调用彻底失败，已达到最大重试次数 {retry_count}")
                return ""
    return ""
