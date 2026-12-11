"""本地联调入口：不经 FastAPI / 下载 / DB，直接跑管线。

用法:
  python -m cli --pdf path/to/file.pdf --item-id local_001
  python -m cli --pdf path/to/file.pdf --dry-prompt --module 1
  python -m cli --pdf path/to/file.pdf --dry-prompt --module 7   # 规则3专项扫描 prompt
  python -m cli --pdf path/to/file.pdf --out out.json
  python -m cli --pdf path/to/file.pdf --out-dir output/module    # 冒烟落盘每路 raw/parsed/token
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from config import EXPECTED_RULE_COUNT
from pipeline.audit import audit_pdf_bytes, build_prompts_from_pdf

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("PDF-Audit-CLI")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="本地 PDF 审核联调（跳过下载与 DB）")
    parser.add_argument("--pdf", required=True, help="本地 PDF 路径")
    parser.add_argument("--item-id", default="local_001", help="任务标识")
    parser.add_argument(
        "--dry-prompt",
        action="store_true",
        help="只跑前处理与 prompt 生成，不调用 LLM",
    )
    parser.add_argument(
        "--module",
        type=int,
        default=None,
        help="配合 --dry-prompt：落盘第 N 个模块 prompt（1-based）",
    )
    parser.add_argument("--out", default=None, help="将结果写入 JSON 文件")
    parser.add_argument(
        "--out-dir",
        default=None,
        help="冒烟链路：每路模块 raw/parsed/token 落盘目录（如 output/module）",
    )
    parser.add_argument(
        "--no-rule-count-check",
        action="store_true",
        help="跳过规则条数 == 49 校验（便于排查解析问题）",
    )
    return parser.parse_args(argv)


def _dump_out_dir(result: dict, out_dir: Path) -> None:
    """冒烟落盘：每路 LLM 原始响应 / 解析结果 + token 汇总。"""
    out_dir.mkdir(parents=True, exist_ok=True)

    raw_map = result.get("raw_responses", {})
    parsed_map = result.get("parsed_modules", {})
    token_stats = result.get("token_stats", {})

    # 6 组常规模块
    for i in range(1, 7):
        raw = raw_map.get(i, "")
        if raw:
            (out_dir / f"module_{i}_raw.txt").write_text(raw, encoding="utf-8")
        parsed = parsed_map.get(i, [])
        (out_dir / f"module_{i}_parsed.json").write_text(
            json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # 规则3专项扫描（如果有）
    scan_raw = raw_map.get("scan", "")
    scan_parsed = parsed_map.get("scan", [])
    if scan_raw or scan_parsed:
        if scan_raw:
            (out_dir / "module_7_scan_raw.txt").write_text(scan_raw, encoding="utf-8")
        (out_dir / "module_7_scan_parsed.json").write_text(
            json.dumps(scan_parsed, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # token 汇总（全局累计 + 逐路明细）
    if token_stats:
        (out_dir / "token_summary.json").write_text(
            json.dumps(token_stats, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tracker = token_stats
        per_tag = tracker.get("per_tag", {})
        total = tracker.get("total_tokens", 0)
        logger.info(
            f"Token 统计: 输入 {tracker.get('prompt_tokens', 0):,} + "
            f"输出 {tracker.get('completion_tokens', 0):,} = 合计 {total:,} "
            f"（{tracker.get('request_count', 0)} 次请求）"
        )
        for tag, bucket in per_tag.items():
            logger.info(
                f"  {tag}: prompt={bucket.get('prompt_tokens', 0):,} "
                f"completion={bucket.get('completion_tokens', 0):,} "
                f"total={bucket.get('total_tokens', 0):,}"
            )

    # 聚合 summary（不含 raw_responses / parsed_modules，避免 out.json 和 summary.json 重复）
    summary_keys = [
        "item_id", "pdf_source", "status", "processing_time",
        "rule_count", "rule3_findings_count", "rule3_deep_scan",
        "module1_full_text", "error_message",
    ]
    summary = {k: result.get(k) for k in summary_keys if k in result}
    summary["统计"] = result.get("result", {}).get("统计", "")
    summary["不符合条数"] = len(
        [r for r in result.get("result", {}).get("审查结果", [])
         if r.get("评估结果") == "不符合"]
    )
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    logger.info(f"冒烟落盘完成: {out_dir}/ （共 {len(raw_map)} 路 raw + parsed + token）")


async def _run(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        logger.error(f"PDF 不存在: {pdf_path}")
        return 1

    pdf_bytes = pdf_path.read_bytes()
    pdf_source = str(pdf_path.resolve())

    if args.dry_prompt:
        prompts, meta = await build_prompts_from_pdf(pdf_bytes)
        payload = {
            "item_id": args.item_id,
            "pdf_source": pdf_source,
            "mode": "dry-prompt",
            "meta": meta,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if args.module is not None:
            if args.module == 7:
                # 7 = 规则3 专项穷举扫描 prompt（不占 6 组常规 prompt 的编号语义）
                from pipeline.audit import build_scan_prompt_from_pdf

                scan_prompt = await build_scan_prompt_from_pdf(pdf_bytes)
                if not scan_prompt:
                    logger.error("规则3专项扫描 prompt 为空（请检查分章结果）")
                    return 1
                out_prompt = (
                    Path(args.out) if args.out else Path("module_7_rule3_scan.txt")
                )
                out_prompt.write_text(scan_prompt, encoding="utf-8")
                logger.info(f"已写入规则3专项扫描 prompt: {out_prompt}")
            else:
                idx = args.module - 1
                if idx < 0 or idx >= len(prompts):
                    logger.error(
                        f"--module 超出范围: {args.module}"
                        f"（1-{len(prompts)} 或 7=规则3专项扫描）"
                    )
                    return 1
                out_prompt = (
                    Path(args.out) if args.out else Path(f"module_{args.module}.txt")
                )
                out_prompt.write_text(prompts[idx], encoding="utf-8")
                logger.info(f"已写入模块 prompt: {out_prompt}")
        elif args.out:
            Path(args.out).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return 0

    result = await audit_pdf_bytes(
        pdf_bytes, args.item_id, pdf_source=pdf_source, priority=0
    )

    if (
        result.get("status") == "success"
        and not args.no_rule_count_check
        and result.get("rule_count") != EXPECTED_RULE_COUNT
    ):
        rule_count = result.get("rule_count", 0)
        result = {
            **result,
            "status": "error",
            "error_message": (
                f"规则条数异常: 期望 {EXPECTED_RULE_COUNT}, 实际 {rule_count}"
            ),
            "parsed_rows": rule_count,
        }

    # 冒烟落盘（在 out.json 之前，因为下面要把 result 精简再打印）
    if args.out_dir and result.get("status") == "success":
        _dump_out_dir(result, Path(args.out_dir))

    # 打印到 stdout 的 result 移除 raw/parsed 大块，避免刷屏
    display_result = dict(result)
    for key in ("raw_responses", "parsed_modules"):
        display_result.pop(key, None)
    text = json.dumps(display_result, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        logger.info(f"结果已写入: {args.out}")

    return 0 if result.get("status") == "success" else 1


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
