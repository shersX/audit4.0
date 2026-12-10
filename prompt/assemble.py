"""组装 6 组 Prompt + 规则 3 专项穷举扫描 Prompt。"""

import os

from prompt.module1 import module_1prompt
from prompt.module2 import module_2prompt
from prompt.module3 import module_3prompt
from prompt.module4 import module_4prompt
from prompt.module5 import module_5prompt
from prompt.module6 import module_6prompt
from prompt.rule3_scan import rule3_scan_prompt
from prompt.utils import count_chinese_chars

# 模块一原证据范围：只到【五】。规则 3/8/9/10/11/12 写的却是「全文」，
# 六、七、八、预算表里的错字因此长期不可见——这是规则 3 召回低的首要原因。
MODULE1_CORE_SECTIONS = [
    "封面",
    "一、课题项目概览",
    "二、立项依据",
    "三、项目的研究内容、研究目标，以及拟解决的关键科学问题",
    "四、拟采取的研究方案及可行性分析",
    "五、本项目的特色与创新之处",
]

MODULE1_TAIL_SECTIONS = [
    "六、年度研究计划及预期研究结果",
    "七、研究基础与工作条件",
    "八、申请人简介",
    "项目预算表",
]

ALL_SECTIONS = MODULE1_CORE_SECTIONS + MODULE1_TAIL_SECTIONS


def _render_modules(modules, keys):
    """把若干章节渲染成带【章节名】标记的文本块。"""
    return "\n\n".join(
        f"【{key}】:\n{modules.get(key, '')}"
        for key in keys
        if modules.get(key, "")
    )


def build_full_text(modules):
    """全文（10 个章节块），供规则 3 专项扫描使用。"""
    return _render_modules(modules, ALL_SECTIONS)


def build_rule3_scan_prompt(modules):
    """构造规则 3 专项扫描 prompt；无有效文本时返回空串（管线会跳过该路调用）。"""
    full_text = build_full_text(modules)
    return rule3_scan_prompt(full_text) if full_text.strip() else ""


def prompt_rule(modules, last_page_num, has_global_image, has_section23_image, has_tech_route_image):
    target_modules = MODULE1_CORE_SECTIONS
    total_text = _render_modules(modules, target_modules)

    # 把「全文」补齐给模块一。可用 AUDIT_MODULE1_FULL_TEXT=0 回退到旧行为，
    # 便于在 prompt 过长 / 服务端超时时做 A/B 对比。
    tail_text = _render_modules(modules, MODULE1_TAIL_SECTIONS)
    if tail_text and os.environ.get("AUDIT_MODULE1_FULL_TEXT", "1") == "1":
        total_text = (
            total_text
            + "\n\n【全文续篇：项目书其余章节】\n"
            + "（说明：以下章节用于规则 3、6、8、9、10、11、12 等「全文」类规则的核查；"
            + "规则 2 的证据范围仍严格限定为【二、立项依据】至【五、本项目的特色与创新之处】，"
            + "不因本续篇而扩展。）\n\n"
            + tail_text
        )

    content_module3 = modules["三、项目的研究内容、研究目标，以及拟解决的关键科学问题"]
    lenmodules3 = count_chinese_chars(content_module3)
    content_module4 = modules["四、拟采取的研究方案及可行性分析"]
    combined34 = (
        f"【三、项目的研究内容、研究目标，以及拟解决的关键科学问题】\n{content_module3}\n\n"
        f"【四、拟采取的研究方案及可行性分析】\n{content_module4}\n\n"
    )

    content_module5 = modules["五、本项目的特色与创新之处"]
    content_module6 = modules["六、年度研究计划及预期研究结果"]
    combined56 = (
        f"【五、本项目的特色与创新之处】\n{content_module5}\n\n"
        f"【六、年度研究计划及预期研究结果】\n{content_module6}\n\n"
    )

    prompts = [
        module_1prompt(total_text, last_page_num, has_global_image),
        module_2prompt("【一、课题项目概览】\n" + modules["一、课题项目概览"]),
        module_3prompt("【二、立项依据】\n" + modules["二、立项依据"], has_section23_image),
        module_4prompt(combined34, lenmodules3, has_tech_route_image),
        module_5prompt(combined56),
        module_6prompt(
            "【项目概览】\n"
            + modules["一、课题项目概览"]
            + "\n\n"
            + "【七、研究基础与工作条件】\n"
            + modules["七、研究基础与工作条件"]
            + "\n\n"
            + "【八、申请人简介】\n"
            + modules["八、申请人简介"]
            + "\n\n"
            + "【项目预算表】\n"
            + modules["项目预算表"]
        ),
    ]
    return prompts
