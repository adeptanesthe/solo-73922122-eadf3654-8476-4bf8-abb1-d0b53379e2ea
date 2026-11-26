"""用于 /docs 演示流程的内置样例。

三件初始展品的音节集合互不相交，因此一定满足唯一性不变量。
“冲突更正”示例把 E02、E03 改成同一串读音：两笔分别对照旧词典
都可行，但彼此冲突，批量更正时只有第一笔生效。
"""

from __future__ import annotations

from typing import Any

DEMO_EXHIBITS: list[dict[str, Any]] = [
    {
        "id": "E01",
        "name": "青铜鼎",
        "segments": [
            [["qing", "tong"]],
            [["ding"]],
        ],
    },
    {
        "id": "E02",
        "name": "玉璧",
        "segments": [
            [["yu"]],
            [["bi"]],
        ],
    },
    {
        "id": "E03",
        "name": "金面具",
        "segments": [
            [["jin"]],
            [["mian"]],
            [["ju"]],
        ],
    },
]

# 单件录入即冲突的样例：
# ["qing", "ding"] 是 E01 全称 ["qing","tong","ding"] 漏掉 "tong" 的结果。
CONFLICT_EXHIBIT: dict[str, Any] = {
    "id": "E04",
    "name": "青瓷钉(示例冲突)",
    "segments": [[["qing", "ding"]]],
}

# 两笔各自可行、合在一起冲突的更正
CORRECTION_A: dict[str, Any] = {
    "id": "E02",
    "name": "后母戊鼎(更正读法)",
    "segments": [[["hou", "mu", "wu", "ding"]]],
}
CORRECTION_B: dict[str, Any] = {
    "id": "E03",
    "name": "后母戊鼎(另一笔冲突更正)",
    "segments": [[["hou", "mu", "wu", "ding"]]],
}

# --------------------------------------------------------------------------- #
# 补测单演示：3 段 × 每段 2 种读法，音节与 E01~E03 完全不相交，避免冲突。
#
# 段0 zeng/ceng，段1 yue/yin，段2 zhong/nao。
# 两条旧用例分别走 (zeng,yue,zhong) 与 (ceng,yin,nao)，
# 只覆盖 4 个相邻搭配中的各 1 个 -> 更正前最少补 2 条：
#   zeng-yin-zhong、ceng-yue-nao。
# 把 ceng 更正为 cheng 后，第 2 条旧用例失效，最少补 3 条。
# --------------------------------------------------------------------------- #

REGRESSION_DEMO_EXHIBIT: dict[str, Any] = {
    "id": "R1",
    "name": "曾侯乙编钟(补测演示)",
    "segments": [
        [["zeng"], ["ceng"]],
        [["yue"], ["yin"]],
        [["zhong"], ["nao"]],
    ],
}

# 两层写法：每条用例 = 逐段音节（段 -> 该段音节序列）
REGRESSION_DEMO_CASES: list[list[list[str]]] = [
    [["zeng"], ["yue"], ["zhong"]],
    [["ceng"], ["yin"], ["nao"]],
]

# 更正词典：段0 的第二种读法 ceng -> cheng
REGRESSION_DEMO_CORRECTION: dict[str, Any] = {
    "id": "R1",
    "name": "曾侯乙编钟(读法更正 ceng->cheng)",
    "segments": [
        [["zeng"], ["cheng"]],
        [["yue"], ["yin"]],
        [["zhong"], ["nao"]],
    ],
}
