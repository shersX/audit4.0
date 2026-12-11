"""跨请求累计 LLM token 用量（供 eval run_batch / cli 冒烟统计）。"""
import asyncio
import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class TokenUsage:
    provider: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    request_count: int = 0

    def add(self, usage, *, provider: str = "", model: str = "") -> dict:
        """累加一次 usage，返回本次单条统计 {prompt, completion, total}（tag 也可复用）。"""
        single = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        if not usage:
            return single
        if provider:
            self.provider = provider
        if model:
            self.model = model
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or 0)
        if not total:
            total = prompt + completion
        single = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
        }
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.total_tokens += total
        self.request_count += 1
        return single

    def summary_line(self) -> str:
        return (
            f"Token 累计: 输入 {self.prompt_tokens:,} + 输出 {self.completion_tokens:,} "
            f"= 合计 {self.total_tokens:,}（{self.request_count} 次请求）"
        )


_tracker = TokenUsage()
_lock = asyncio.Lock()

# 逐路 tag 明细：{ "module_1": {...}, "module_2": {...}, ... }
_per_tag: dict[str, dict] = {}


def get_token_usage() -> TokenUsage:
    return _tracker


def get_per_tag_usages() -> dict[str, dict]:
    return dict(_per_tag)


def reset_token_usage() -> None:
    global _tracker, _per_tag
    _tracker = TokenUsage()
    _per_tag = {}


def load_token_usage(path: Path) -> None:
    global _tracker, _per_tag
    if not path.exists():
        reset_token_usage()
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    _tracker = TokenUsage(**{k: data[k] for k in asdict(TokenUsage()) if k in data})
    _per_tag = data.get("per_tag", {})


async def record_token_usage(
    usage, *, provider: str = "", model: str = "", tag: str | None = None
) -> dict:
    """记录一次 usage，返回本次单条统计。tag 有值时同步落到 per_tag 字典。"""
    async with _lock:
        single = _tracker.add(usage, provider=provider, model=model)
        if tag:
            bucket = _per_tag.setdefault(
                tag,
                {"provider": provider, "model": model,
                 "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                 "request_count": 0},
            )
            bucket["prompt_tokens"] += single["prompt_tokens"]
            bucket["completion_tokens"] += single["completion_tokens"]
            bucket["total_tokens"] += single["total_tokens"]
            bucket["request_count"] += 1
        return single


def save_token_usage(path: Path) -> TokenUsage:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {**asdict(_tracker), "per_tag": _per_tag}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return _tracker
