import asyncio
import heapq
import itertools
import logging
import os

logger = logging.getLogger("PDF-Audit-API")


class PrioritySemaphore:
    """优先级信号量：空槽优先分配给 priority 数值最小的等待者。

    - 数值越小优先级越高（按提交顺序，PDF1=0, PDF2=1 ...）。
    - 不抢占：运行中的调用不会被打断，卡住的调用只占用它自己那 1 个槽。
    - 不空转：只要有空槽且有等待者，立即分配；优先级只决定“给谁”，不决定“给不给”。
    """

    def __init__(self, value: int):
        self._value = value
        self._waiters: list = []
        self._counter = itertools.count()

    async def acquire(self, priority: int = 0) -> None:
        if self._value > 0:
            self._value -= 1
            return
        fut = asyncio.get_running_loop().create_future()
        # (priority, 入队序号) 作为堆排序键：优先级相同则先到先得
        heapq.heappush(self._waiters, (priority, next(self._counter), fut))
        try:
            await fut
        except asyncio.CancelledError:
            # 已被授予槽位却又被取消，需把槽位转交下一个等待者
            if fut.done() and not fut.cancelled():
                self._release_slot()
            raise

    def release(self) -> None:
        self._release_slot()

    def _release_slot(self) -> None:
        while self._waiters:
            _, _, fut = heapq.heappop(self._waiters)
            if not fut.done():
                fut.set_result(None)
                return
        self._value += 1

    def context(self, priority: int = 0):
        return _PriorityContext(self, priority)


class _PriorityContext:
    def __init__(self, sem: PrioritySemaphore, priority: int):
        self._sem = sem
        self._priority = priority

    async def __aenter__(self):
        await self._sem.acquire(self._priority)
        return self._sem

    async def __aexit__(self, *exc):
        self._sem.release()


# 同时在途的模型调用数上限。默认 6；eval 跑批可用 AUDIT_LLM_CONCURRENCY 临时调高，
# 不影响线上进程（线上不设这个变量即为 6）。
api_semaphore = PrioritySemaphore(int(os.environ.get("AUDIT_LLM_CONCURRENCY", "6")))


def client_timeout() -> float:
    """单次 HTTP 读取超时（秒）。

    openai SDK 默认 read=600s。慢模型跑长 prompt（如全文 12 条规则那段）
    会超过 10 分钟被判定超时，需要按需放宽：AUDIT_LLM_TIMEOUT=1200。
    """
    return float(os.environ.get("AUDIT_LLM_TIMEOUT", "600"))


def chat_kwargs() -> dict:
    """云端 provider 统一解码参数。

    local.py 已自带 temperature=0 / max_tokens / nothink，不走这里。
    云端原先完全依赖服务端默认值：温度带随机性、输出长度可能被默认上限压缩。
    规则 3 要在一条「理由」里穷列十几处问题，输出预算紧张时模型会自动少写，
    这正是「只报一两个问题」的次要原因。

    回退：AUDIT_LLM_STRICT_DECODE=0 关闭全部参数；
          AUDIT_LLM_MAX_TOKENS 调整输出上限（设为空串则不传该参数）。
    """
    if os.environ.get("AUDIT_LLM_STRICT_DECODE", "1") != "1":
        return {}
    kwargs = {"temperature": 0.0, "top_p": 1.0}
    raw = os.environ.get("AUDIT_LLM_MAX_TOKENS", "8192")
    if raw and raw.isdigit() and int(raw) > 0:
        kwargs["max_tokens"] = int(raw)
    return kwargs


def _is_unsupported_param_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    markers = (
        "temperature",
        "max_tokens",
        "top_p",
        "unsupported parameter",
        "unsupported_param",
        "invalid parameter",
        "extra inputs",
    )
    return any(m in msg for m in markers)


async def create_completion(client, model: str, prompt: str, extra_body=None):
    """统一创建 chat completion。

    部分推理型模型（gpt-5 系 / 思考型 glm）不接受 temperature 等参数；
    遇到这类 400 时自动去掉解码参数重试一次，避免把线上服务改挂。
    调用方仍需自行用 api_semaphore 包裹，以保留优先级并发控制。
    """
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    if extra_body:
        payload["extra_body"] = extra_body

    kwargs = chat_kwargs()
    if not kwargs:
        return await client.chat.completions.create(**payload)
    try:
        return await client.chat.completions.create(**payload, **kwargs)
    except Exception as exc:
        if _is_unsupported_param_error(exc):
            logger.warning(f"服务端不接受解码参数，降级为默认参数重试: {exc}")
            return await client.chat.completions.create(**payload)
        raise

