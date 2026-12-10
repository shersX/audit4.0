import json
import logging

logger = logging.getLogger("PDF-Audit-API")


def repair_json_text(text: str) -> str:
    """修复模型最常见的两类 JSON 手滑，字符串外的格式原样保留。

    1. 字符串内出现裸换行/制表符（JSON 要求写成 \\n、\\t）
    2. 字符串内出现未转义的半角双引号——模型在理由里复述原文引号时高发

    第 2 条的判定靠「后面第一个非空白字符」：只有 `,` `:` `}` `]` 或结尾
    才算真正的字符串结束，否则一律按内容里的引号转义掉。
    """
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escaped = False

    while i < n:
        ch = text[i]

        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue

        if escaped:
            out.append(ch)
            escaped = False
        elif ch == "\\":
            out.append(ch)
            escaped = True
        elif ch == '"':
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            nxt = text[j] if j < n else ""
            if nxt in (",", ":", "}", "]", ""):
                out.append(ch)
                in_str = False
            else:
                out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            pass
        elif ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
        i += 1

    return "".join(out)


def _load_list(text: str) -> list | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, list) else [data]


def parse_review_str(review_str):
    """
    将 JSON 字符串解析为 Python 列表。
    优先直接解析；失败时从文本中提取 [...] 片段再解析。
    """
    if not review_str:
        logger.warning("警告：输入字符串为空，无法解析")
        return []

    if not isinstance(review_str, str):
        logger.warning(f"警告：输入不是字符串格式，类型为 {type(review_str)}，无法解析")
        return []

    processed_str = review_str.strip()
    if processed_str.startswith("\ufeff"):
        processed_str = processed_str[1:]
    if (processed_str.startswith('"') and processed_str.endswith('"')) or (
        processed_str.startswith("'") and processed_str.endswith("'")
    ):
        processed_str = processed_str[1:-1]

    if not processed_str:
        logger.warning("警告：预处理后字符串为空，无法解析")
        return []

    try:
        parsed_data = json.loads(processed_str)
        if not isinstance(parsed_data, list):
            parsed_data = [parsed_data]
        return parsed_data
    except json.JSONDecodeError as e:
        logger.error(f"JSON 直接解析失败: {e}")

    logger.critical("JSON 直接解析失败，尝试从文本中提取数组片段")
    try:
        start_idx = processed_str.find("[")
        end_idx = processed_str.rfind("]")
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            json_fragment = processed_str[start_idx : end_idx + 1]
            parsed_data = json.loads(json_fragment)
            if not isinstance(parsed_data, list):
                parsed_data = [parsed_data]
            logger.info(f"从片段中解析成功，包含 {len(parsed_data)} 个评审项")
            return parsed_data
    except Exception as e:
        logger.error(f"片段提取和解析也失败：{e}")

    # 第三种兜底：字符串内的裸换行/未转义引号是模型最常见的手滑，修一遍再解析
    repaired = repair_json_text(processed_str)
    if repaired != processed_str:
        loaded = _load_list(repaired)
        if loaded is None:
            s, e2 = repaired.find("["), repaired.rfind("]")
            if s != -1 and e2 > s:
                loaded = _load_list(repaired[s : e2 + 1])
        if loaded is not None:
            logger.warning(f"修复字符串内控制字符/引号后解析成功，包含 {len(loaded)} 个评审项")
            return loaded

    logger.critical("JSON 解析彻底失败，返回空列表")
    return []
