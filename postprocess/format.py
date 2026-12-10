"""审核结果格式化 + 规则 3 专项扫描结果合并。"""

import logging

from postprocess.parse import parse_review_str

logger = logging.getLogger("PDF-Audit-API")


def process_review_results(review_list):
    """
    处理评审结果：合并数据、转换格式、统计不符合规则序号。

    Args:
        review_list: 解析后的评审结果列表（每个元素是符合格式的字典）

    Returns:
        组装好的最终结果（字典格式，可直接转为 JSON）
    """
    final_result = {
        "审查结果": [],
        "统计": "",
    }
    non_compliant_rules = []

    for review in review_list:
        processed_item = {
            "规则内容（需带规则序号）": review.get("规则内容", ""),
            "评估结果": review.get("是否符合", ""),
            "理由": review.get("理由", ""),
        }
        final_result["审查结果"].append(processed_item)

        if review.get("是否符合", "") == "不符合":
            rule_content = review.get("规则内容", "")
            if "." in rule_content:
                rule_number = rule_content.split(".")[0]
                non_compliant_rules.append(rule_number)

    final_result["统计"] = "、".join(non_compliant_rules) + "、" if non_compliant_rules else ""
    return final_result


def parse_rule3_findings(raw_text):
    """解析规则 3 专项扫描输出（问题清单 JSON 数组）。

    复用 parse_review_str 的容错能力（BOM、首尾包裹、片段提取、裸换行/引号修复）。
    只保留含「原文」或「问题」的字典项，避免把说明性文字当成命中项。
    """
    if not raw_text:
        return []
    parsed = parse_review_str(raw_text)
    findings = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        if not (item.get("原文") or item.get("问题")):
            continue
        findings.append(
            {
                "位置": str(item.get("位置", "")).strip(),
                "原文": str(item.get("原文", "")).strip(),
                "类型": str(item.get("类型", "")).strip(),
                "问题": str(item.get("问题", "")).strip(),
            }
        )
    return findings


def _is_rule3_item(review):
    content = str(review.get("规则内容", "")).strip()
    return content.startswith("3.") or content.startswith("3．") or "低级错误" in content


def merge_rule3_findings(review_list, findings):
    """用专项扫描清单覆盖模块一第 3 条的理由与结论。

    设计约束：
    - 不新增/删除任何规则条目，保证 rule_count 仍为 49；
    - findings 为空或解析失败时**不覆盖**，保留模块一原判定（保守降级，避免误放行）；
    - 一处问题一条，编号穷列，杜绝「只报 1-2 处」。

    Returns:
        (review_list, hit_count)：hit_count 为实际写入的问题条数。
    """
    if not findings:
        return review_list, 0

    lines = []
    for idx, item in enumerate(findings, 1):
        lines.append(
            f"（{idx}）{item.get('位置', '')}｜{item.get('原文', '')}"
            f"｜{item.get('类型', '')}｜{item.get('问题', '')}"
        )

    reason = (
        f"规则3专项穷举扫描（按章节逐块走查全文，含六/七/八/预算表）共命中 "
        f"{len(findings)} 处低级错误或关键信息缺失："
        + "；".join(lines)
        + "。以上任一项单独成立即可判不符合，本理由已穷列全部命中项。"
    )

    for review in review_list:
        if _is_rule3_item(review):
            review["是否符合"] = "不符合"
            review["理由"] = reason
            logger.info(f"规则3已用专项扫描结果覆盖，命中 {len(findings)} 处")
            return review_list, len(findings)

    logger.warning("未定位到规则3条目，专项扫描结果未合并（保持49条结构不变）")
    return review_list, 0


def count_reason_items(reason):
    """粗略统计理由中「（1）（2）…」编号项数量，用于召回监控日志。"""
    import re

    return len(re.findall(r"（\d+）|\(\d+\)", str(reason or "")))
