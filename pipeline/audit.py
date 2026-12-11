"""纯审核管线：PDF 字节入 → 报告出，不写数据库。

规则 3 优化：除 6 组常规 prompt 外，可选并发发第 7 路「规则3 专项穷举扫描」，
用其结构化问题清单覆盖模块一第 3 条的「理由」与「是否符合」。
专项调用失败 / 返回空清单时自动降级为模块一原判定，不影响 49 条规则数量。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

from model import get_llm_api
from model.usage import get_per_tag_usages, get_token_usage, reset_token_usage
from postprocess import (
    count_reason_items,
    merge_rule3_findings,
    parse_review_str,
    parse_rule3_findings,
    process_review_results,
)
from preprocess import clean_text_pageofnum, extract_pdf, splitpdf
from prompt import build_rule3_scan_prompt, prompt_rule

logger = logging.getLogger("PDF-Audit-API")

# 开关：AUDIT_RULE3_DEEP_SCAN=0 可关闭专项调用，回到旧的 6 路行为做 A/B 对比
DEEP_SCAN_ENV = "AUDIT_RULE3_DEEP_SCAN"


def rule3_deep_scan_enabled() -> bool:
    return os.environ.get(DEEP_SCAN_ENV, "1") == "1"


async def _prepare(pdf_bytes: bytes, deep_scan: bool) -> tuple[list[str], str, dict]:
    """前处理 → 6 组 prompt + 规则3 专项 prompt + 元信息（不调用 LLM）。"""
    truncated_text, has_global_image, has_section23_image, has_tech_route_image = (
        await asyncio.to_thread(extract_pdf, pdf_bytes)
    )
    if not truncated_text:
        raise ValueError("PDF内容为空")
    cleaned_text, last_page_num = await asyncio.to_thread(
        clean_text_pageofnum, truncated_text
    )
    modules = await asyncio.to_thread(splitpdf, cleaned_text)
    prompts = prompt_rule(
        modules,
        last_page_num,
        has_global_image,
        has_section23_image,
        has_tech_route_image,
    )
    scan_prompt = build_rule3_scan_prompt(modules) if deep_scan else ""
    meta = {
        "module_keys": list(modules.keys()),
        "module_lengths": {k: len(v or "") for k, v in modules.items()},
        "last_page_num": last_page_num,
        "has_global_image": has_global_image,
        "has_section23_image": has_section23_image,
        "has_tech_route_image": has_tech_route_image,
        "prompt_count": len(prompts),
        "prompt_lengths": [len(p) for p in prompts],
        "module1_full_text": os.environ.get("AUDIT_MODULE1_FULL_TEXT", "1") == "1",
        "rule3_deep_scan": deep_scan and bool(scan_prompt),
        "rule3_scan_prompt_length": len(scan_prompt),
    }
    return prompts, scan_prompt, meta


async def build_prompts_from_pdf(pdf_bytes: bytes) -> tuple[list[str], dict]:
    """前处理到 prompt 生成，不调用 LLM（保持原有签名，供 cli --dry-prompt 使用）。"""
    prompts, _scan_prompt, meta = await _prepare(pdf_bytes, deep_scan=False)
    return prompts, meta


async def build_scan_prompt_from_pdf(pdf_bytes: bytes) -> str:
    """调试用：单独导出规则 3 专项扫描 prompt，供 cli --dry-prompt --module 7。"""
    _prompts, scan_prompt, _meta = await _prepare(pdf_bytes, deep_scan=True)
    return scan_prompt


async def audit_pdf_bytes(
    pdf_bytes: bytes, item_id: str, pdf_source: str = "", priority: int = 0
) -> dict:
    """从 PDF 字节流执行完整审核管线，不写数据库。

    priority: 该 PDF 在 API 阶段的优先级（数值越小越优先，按提交顺序）。
    """
    start_time = time.time()
    logger.info(f"开始处理PDF: {item_id}")
    try:
        reset_token_usage()
        prompts, scan_prompt, meta = await _prepare(
            pdf_bytes, rule3_deep_scan_enabled()
        )
        llm_api = get_llm_api()

        # 6 组常规 prompt，逐路带 _tag 供 token 统计 + 冒烟链路落盘
        tasks = [
            llm_api(prompt, priority=priority, _tag=f"module_{i+1}")
            for i, prompt in enumerate(prompts)
        ]
        if scan_prompt:
            tasks.append(llm_api(scan_prompt, priority=priority, _tag="module_7_scan"))
        results = await asyncio.gather(*tasks)

        raw_map: dict[int | str, str] = {}
        parsed_map: dict[int | str, list] = {}
        all_reviews = []

        for i, raw in enumerate(results[: len(prompts)]):
            tag = i + 1
            raw_map[tag] = raw
            parsed = parse_review_str(raw)
            parsed_map[tag] = parsed
            if parsed:
                all_reviews.extend(parsed)

        hit_count = 0
        scan_raw_map_tag: str | None = None
        if scan_prompt:
            scan_raw = (
                results[len(prompts)]
                if len(results) > len(prompts)
                else ""
            )
            raw_map["scan"] = scan_raw
            scan_raw_map_tag = "scan"
            findings = parse_rule3_findings(scan_raw)
            parsed_map["scan"] = findings
            all_reviews, hit_count = merge_rule3_findings(all_reviews, findings)
            if not hit_count:
                logger.warning(
                    f"{item_id}: 规则3专项扫描未产出有效问题清单，保留模块一原判定"
                )
            else:
                logger.info(f"{item_id}: 规则3专项扫描命中 {hit_count} 处")

        # 召回监控：判「不符合」却只列 1 项时告警，便于发现模型仍在偷懒
        for review in all_reviews:
            if (
                str(review.get("规则内容", "")).strip().startswith("3.")
                and review.get("是否符合") == "不符合"
            ):
                n = count_reason_items(review.get("理由", ""))
                if n < 2:
                    logger.warning(
                        f"{item_id}: 规则3判不符合但理由仅列 {n} 项，疑似漏检，请核查专项扫描输出"
                    )
                break

        final_report = process_review_results(all_reviews)
        processing_time = round(time.time() - start_time, 2)

        # 汇总 token 统计（全局累计 + 逐路明细）
        tracker = get_token_usage()
        token_stats = {
            "provider": tracker.provider,
            "model": tracker.model,
            "prompt_tokens": tracker.prompt_tokens,
            "completion_tokens": tracker.completion_tokens,
            "total_tokens": tracker.total_tokens,
            "request_count": tracker.request_count,
            "per_tag": get_per_tag_usages(),
        }

        return {
            "item_id": item_id,
            "pdf_source": pdf_source,
            "status": "success",
            "processing_time": processing_time,
            "result": final_report,
            "rule_count": len(all_reviews),
            "rule3_findings_count": hit_count,
            "rule3_deep_scan": bool(scan_prompt),
            "module1_full_text": meta["module1_full_text"],
            "raw_responses": raw_map,
            "parsed_modules": parsed_map,
            "token_stats": token_stats,
        }
    except Exception as e:
        processing_time = round(time.time() - start_time, 2)
        logger.error(f"处理失败 {item_id}: {e}")
        return {
            "item_id": item_id,
            "pdf_source": pdf_source,
            "status": "error",
            "processing_time": processing_time,
            "error_message": str(e),
        }
