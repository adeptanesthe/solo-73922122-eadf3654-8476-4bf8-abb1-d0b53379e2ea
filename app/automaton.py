"""展品称呼的紧凑自动机与冲突核对。

为什么不能展开所有完整称呼？
    每件展品最多 12 段、每段 4 种读法、每种 4 个音节，
    完整称呼最多有 4**12 ≈ 1678 万种，再各自枚举“漏一个音节”
    会更加爆炸。

做法：
    把每件展品编码成一个很小的有向无环音节图（节点/边数量仅约
    百级，与读法组合数无关）：

      - 段边界节点 B_0 ... B_n
      - 每种读法是一条从 B_i 到 B_{i+1} 的音节边链

    “全称命中”= 沿每条边正常消费一个查询音节；
    “漏一个音节”= 允许恰好跳过一条边（一次 epsilon 移动）。

    两件展品是否存在同一串非空转写同时命中，等价于两个
    “允许跳一条边”的 NFA 的语言交集是否非空。在两个图状态
    （含已跳过次数 0/1、是否已消费音节）的乘积上做 BFS，
    找到接受状态即可还原出这串音节作为见证。全程不展开
    任何完整称呼。
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Iterable

Segments = tuple[tuple[tuple[str, ...], ...], ...]

# 乘积状态：(图1节点, 图1跳过次数, 图2节点, 图2跳过次数, 是否已消费音节)
ProductState = tuple[int, int, int, int, int]


class SyllableGraph:
    __slots__ = ("out", "start", "end", "nodes", "edges")

    def __init__(self) -> None:
        self.out: list[list[tuple[str, int]]] = [[]]
        self.start = 0
        self.end = 0
        self.nodes = 1
        self.edges = 0

    def new_node(self) -> int:
        idx = len(self.out)
        self.out.append([])
        self.nodes += 1
        return idx

    def add_edge(self, u: int, syllable: str, v: int) -> None:
        self.out[u].append((syllable, v))
        self.edges += 1

    def outgoing_by_label(self, u: int) -> dict[str, list[int]]:
        grouped: dict[str, list[int]] = defaultdict(list)
        for label, v in self.out[u]:
            grouped[label].append(v)
        return dict(grouped)


def build_graph(segments: Segments) -> SyllableGraph:
    g = SyllableGraph()
    # B_0 就是 start 节点 0；其后每段结束于一个新建边界节点
    boundaries = [0]
    for _ in range(len(segments)):
        boundaries.append(g.new_node())

    for i, variants in enumerate(segments):
        seg_start = boundaries[i]
        seg_end = boundaries[i + 1]
        for variant in variants:
            u = seg_start
            last = len(variant) - 1
            for j, syllable in enumerate(variant):
                if j == last:
                    v = seg_end
                else:
                    v = g.new_node()
                g.add_edge(u, syllable, v)
                u = v
    g.end = boundaries[-1]
    return g


# --------------------------------------------------------------------------- #
# epsilon 闭包（“跳过一条音节边”）
# --------------------------------------------------------------------------- #


def _side_closure(g: SyllableGraph, u: int, skipped: int) -> set[tuple[int, int]]:
    """从 (u, skipped) 出发，做 0 或 1 次跳边 epsilon 移动后的状态集合。"""
    result = {(u, skipped)}
    if skipped == 0:
        for _, v in g.out[u]:
            result.add((v, 1))
    return result


def _pair_closure(
    g1: SyllableGraph,
    g2: SyllableGraph,
    u1: int,
    d1: int,
    u2: int,
    d2: int,
    moved: int,
) -> Iterable[ProductState]:
    for a1, s1 in _side_closure(g1, u1, d1):
        for a2, s2 in _side_closure(g2, u2, d2):
            yield (a1, s1, a2, s2, moved)


# --------------------------------------------------------------------------- #
# 单件展品：查询一串音节
# --------------------------------------------------------------------------- #


def match_transcription(g: SyllableGraph, tokens: tuple[str, ...]) -> str | None:
    """返回 'exact' / 'one_syllable_omitted' / None。"""
    states: set[tuple[int, int]] = set()
    for u, d in _side_closure(g, g.start, 0):
        states.add((u, d))

    for token in tokens:
        nxt: set[tuple[int, int]] = set()
        for u, d in states:
            for label, v in g.out[u]:
                if label == token:
                    nxt |= _side_closure(g, v, d)
        states = nxt
        if not states:
            return None

    if any(u == g.end and d == 0 for u, d in states):
        return "exact"
    if any(u == g.end and d == 1 for u, d in states):
        return "one_syllable_omitted"
    return None


# --------------------------------------------------------------------------- #
# 两件展品：寻找共同命中的非空转写（冲突见证）
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ConflictWitness:
    transcription: tuple[str, ...]
    deletions: tuple[int, int]  # 两边各用了几次“漏音节”（0 或 1）

    @property
    def kind(self) -> str:
        if self.deletions == (0, 0):
            return "exact_full_name"
        if sum(self.deletions) == 1:
            return "one_syllable_omitted"
        return "both_sides_one_omission"


def _find_exact_common_full_name(
    g1: SyllableGraph, g2: SyllableGraph
) -> tuple[str, ...] | None:
    """只沿正常音节边做乘积 BFS，找最短的共同完整称呼（不允许漏音节）。"""
    start = (g1.start, g2.start)
    parent: dict[tuple[int, int], tuple[tuple[int, int] | None, str | None]] = {
        start: (None, None)
    }
    queue: deque[tuple[int, int]] = deque([start])

    while queue:
        u1, u2 = queue.popleft()
        if u1 == g1.end and u2 == g2.end:
            chars: list[str] = []
            cur: tuple[int, int] | None = (u1, u2)
            while cur is not None:
                prev, label = parent[cur]
                if label is not None:
                    chars.append(label)
                cur = prev
            chars.reverse()
            return tuple(chars)

        edges1 = g1.outgoing_by_label(u1)
        edges2 = g2.outgoing_by_label(u2)
        for label in edges1.keys() & edges2.keys():
            for v1 in edges1[label]:
                for v2 in edges2[label]:
                    nxt = (v1, v2)
                    if nxt not in parent:
                        parent[nxt] = ((u1, u2), label)
                        queue.append(nxt)
    return None


def find_conflict(g1: SyllableGraph, g2: SyllableGraph) -> ConflictWitness | None:
    """寻找两展品共同命中的非空转写，按“最像调用方提交串”的优先级返回。

    1. 共同完整称呼（两边都不漏音节），快速 BFS 命中即返回；
    2. 否则在允许“跳一条边”的乘积自动机上搜索，优先只有一边漏音节
       的见证，最后才是两边各漏一个音节的见证。

    存在性判定最坏需要遍历整个乘积可达状态；状态规模仅约
    (2N1)*(2N2)，N 为百级，与 4**12 的称呼组合数无关。
    """
    exact = _find_exact_common_full_name(g1, g2)
    if exact is not None:
        return ConflictWitness(exact, (0, 0))

    parent: dict[ProductState, tuple[ProductState | None, str | None]] = {}
    queue: deque[ProductState] = deque()

    root: ProductState = (g1.start, 0, g2.start, 0, 0)
    for state in _pair_closure(g1, g2, *root):
        parent[state] = (None, None)
        queue.append(state)

    double_omission_fallback: ProductState | None = None

    while queue:
        state = queue.popleft()
        u1, d1, u2, d2, moved = state

        if moved == 1 and u1 == g1.end and u2 == g2.end:
            deletions = d1 + d2
            if deletions == 1:
                return ConflictWitness(_reconstruct(state, parent), (d1, d2))
            if deletions == 2 and double_omission_fallback is None:
                double_omission_fallback = state

        edges1 = g1.outgoing_by_label(u1)
        edges2 = g2.outgoing_by_label(u2)
        common_labels = edges1.keys() & edges2.keys()
        if not common_labels:
            continue

        for label in common_labels:
            targets1 = edges1[label]
            targets2 = edges2[label]
            for v1 in targets1:
                for v2 in targets2:
                    for nxt in _pair_closure(g1, g2, v1, d1, v2, d2, 1):
                        if nxt not in parent:
                            parent[nxt] = (state, label)
                            queue.append(nxt)

    if double_omission_fallback is not None:
        d1, d2 = double_omission_fallback[1], double_omission_fallback[3]
        return ConflictWitness(
            _reconstruct(double_omission_fallback, parent),
            (d1, d2),
        )
    return None


def find_conflict_witness(g1: SyllableGraph, g2: SyllableGraph) -> tuple[str, ...] | None:
    """兼容旧调用：只返回见证音节串。"""
    witness = find_conflict(g1, g2)
    return witness.transcription if witness is not None else None


def _reconstruct(
    end_state: ProductState,
    parent: dict[ProductState, tuple[ProductState | None, str | None]],
) -> tuple[str, ...]:
    chars: list[str] = []
    cur: ProductState | None = end_state
    while cur is not None:
        prev, label = parent[cur]
        if label is not None:
            chars.append(label)
        cur = prev
    chars.reverse()
    return tuple(chars)


def theoretical_full_readings(segments: Segments) -> int:
    """仅用于展示“组合数有多大”，做乘法计数，并不展开。"""
    total = 1
    for variants in segments:
        total *= len(variants)
    return total
