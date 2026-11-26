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
