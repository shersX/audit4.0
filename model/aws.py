# AWS 兼容中转（sub2api / OpenAI chat completions）
import asyncio
import logging
import os

from openai import AsyncOpenAI

from model.common import api_semaphore, client_timeout, create_completion
from model.naming import model_name
from model.usage import record_token_usage

logger = logging.getLogger("PDF-Audit-API")

AWS_BASE_URL = "https://awsbedrock.isimcere.com/v1"
# 评测候选（串行跑 eval 用）；单次调用默认取列表首项，可用 AWS_MODEL / AUDIT_LLM_MODEL 覆盖
EVAL_MODELS = [
    "simcere-openai-gpt-5-6-terra",
    "simcere-openai-gpt-5-5",
    "simcere-openai-gpt-5-6-sol",
]
DEFAULT_MODEL = EVAL_MODELS[0]

_aws_client = None


def current_model() -> str:
    return model_name("aws", DEFAULT_MODEL)


def get_aws_client() -> AsyncOpenAI:
    global _aws_client
    if _aws_client is None:
        api_key = os.environ.get("AWS_API_KEY")
        if not api_key:
            raise RuntimeError("未设置环境变量 AWS_API_KEY")
        _aws_client = AsyncOpenAI(
            api_key=api_key,
            base_url=AWS_BASE_URL,
            timeout=client_timeout(),
            max_retries=0,
        )
    return _aws_client


async def awsAPI(prompt, priority=0, retry_count=3, _tag=None):
    """异步调用 AWS 中转 API，带重试机制。

    priority: 优先级（数值越小越优先，按 PDF 提交顺序传入）。
    _tag: 冒烟链路内部使用的逐路 tag，供 token 统计；API 层不传则默认 None。
    """
    client = get_aws_client()
    model = current_model()
    for attempt in range(retry_count):
        try:
            async with api_semaphore.context(priority):
                completion = await create_completion(client, model, prompt)
                if completion.usage:
                    await record_token_usage(
                        completion.usage, provider="aws", model=model, tag=_tag
                    )
                return completion.choices[0].message.content
        except Exception as e:
            logger.error(f"AWS API 调用失败 (尝试 {attempt+1}/{retry_count}): {e}")
            if attempt < retry_count - 1:
                logger.info("等待3秒后重试...")
                await asyncio.sleep(3)
            else:
                logger.critical(f"AWS API 调用彻底失败，已达到最大重试次数 {retry_count}")
                return ""
    return ""


async def _chat_test() -> None:
    """单轮对话连通性测试。"""
    prompt = "你好，请用一句话介绍一下你自己，并说明你的模型名称。"
    print(f"model  : {current_model()}")
    print(f"base   : {AWS_BASE_URL}")
    print(f"prompt : {prompt}")
    print("-" * 40)
    reply = await awsAPI(prompt)
    if not reply:
        raise SystemExit("对话测试失败：返回为空")
    print(reply)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_chat_test())
