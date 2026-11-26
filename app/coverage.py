"""回归补测：旧用例核对 + 最少补测用例求解。

领域模型
--------
一件展品有 n 段，第 i 段有若干 *不同* 读法（按音节序列去重），
读法 ``r = (syl, ...)``，长度 1..4。

一条旧用例 = 完整的逐段音节，最常见的两层写法是::

    [["qing", "tong"], ["ding"]]   # 段 -> 该段采用的音节序列

也兼容与展品一致的三层写法（一段可列多种读法，按笛卡尔积覆盖）::

    [[["qing", "tong"], ["qing"]], [["ding"]]]

有效旧用例在每对相邻段 (i, i+1) 上覆盖恰好一个“读法搭配”
（多读法写法覆盖其笛卡尔积）。补测用例必须每条都是贯穿所有段的
完整路径，可以经过已覆盖的搭配。

最少补测条数
------------
把每种不同读法作为分层 DAG 的节点，相邻两层之间两两有边（所有搭配）。
尚未覆盖的搭配 = 边下界为 1 的必选边。求最少条数 = 求覆盖所有必选边的
最小 S→T 整数流，等价于最少条完整路径。用“带下界的最小流 + 二分 K +
Dinic”求解，规模最多 12 层 ×4 节点、11×16 条边，**不展开** 4^12 条
完整称呼。n=1 时退化为“每个未覆盖读法一条用例”。
"""

from __future__ import annotations

from collections import deque
from typing import Any

from .parsing import InputError, parse_variant

Reading = tuple[str, ...]
SegReadings = tuple[Reading, ...]
Segments = tuple[SegReadings, ...]

MAX_OLD_CASES = 64

_CASE_SEGMENT_KEYS = (
    "segments",
    "parts",
    "sections",
    "groups",
    "segment_syllables",
    "syllables_per_segment",
    "segment_readings",
    "appellations",
    "逐段音节",
    "逐段",
    "段",
    "分段",
)
_CASE_FLAT_KEYS = (
    "syllables",
    "full_syllables",
    "transcription",
    "transcript",
    "tokens",
    "reading",
    "readings",
    "text",
    "q",
    "query",
    "音节",
)
_CASE_ENVELOPE_KEYS = ("case", "old_case", "data", "payload", "item", "entry", "用例")


# --------------------------------------------------------------------------- #
# 读法去重
# --------------------------------------------------------------------------- #


def distinct_levels(segments: Segments | list[Any]) -> list[list[Reading]]:
    """同段内音节序列相同的读法算一种，保留首次出现顺序。"""
    levels: list[list[Reading]] = []
    for segment in segments:
        seen: dict[Reading, None] = {}
        for reading in segment:
            key = tuple(reading)
            if key and key not in seen:
                seen[key] = None
        levels.append(list(seen.keys()))
    return levels


# --------------------------------------------------------------------------- #
# 旧用例解析（宽松；结构无法解析时返回 None，交由查单判失效）
# --------------------------------------------------------------------------- #


def _all_scalar(items: list[Any] | tuple[Any, ...]) -> bool:
    return all(
        isinstance(x, (str, int, float)) and not isinstance(x, bool) for x in items
    )


def _raw_to_seg_readings(value: Any) -> list[list[Reading]] | None:
    """把任意“用例段结构”归一为 每段 -> 该段列出的读法列表。"""
    if value is None:
        return None

    if isinstance(value, str):
        try:
            return [[parse_variant(value)]]
        except InputError:
            return None

    if isinstance(value, dict):
        # 段对象 {"readings": [...]} / {"syllables": [...]}
        try:
            from .parsing import parse_segment

            return [list(r) for r in parse_segment(value)]
        except InputError:
            return None

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return [[parse_variant(value)]]
        except InputError:
            return None

    if not isinstance(value, (list, tuple)) or len(value) == 0:
        return None

    # 一维标量：整体是“一种读法”的音节，即只有一段
    if _all_scalar(value):
        try:
            return [[parse_variant(value)]]
        except InputError:
            return None

    segments: list[list[Reading]] = []
    for item in value:
        if isinstance(item, (list, tuple)) and len(item) > 0 and _all_scalar(item):
            # 最常见：一段 = 一串音节（一种读法）
            try:
                segments.append([parse_variant(item)])
            except InputError:
                return None
        elif isinstance(item, str):
            try:
                from .parsing import parse_segment

                segments.append(list(parse_segment(item)))
            except InputError:
                return None
        elif isinstance(item, dict):
            try:
                from .parsing import parse_segment

                segments.append(list(parse_segment(item)))
            except InputError:
                return None
        elif isinstance(item, (list, tuple)):
            # 段 -> 多个读法（每个元素是一种读法）
            readings: list[Reading] = []
            for variant in item:
                try:
                    readings.append(parse_variant(variant))
                except InputError:
                    return None
            if not readings:
                return None
            segments.append(readings)
        else:
            return None
    return segments or None


def normalize_old_case(raw: Any) -> list[list[Reading]] | None:
    """返回用例的“每段读法列表”；无法解析返回 None。"""
    if raw is None:
        return None

    if isinstance(raw, dict):
        # 外层信封
        for key in _CASE_ENVELOPE_KEYS:
            inner = raw.get(key)
            if inner is not None and key in raw:
                normalized = normalize_old_case(inner)
                if normalized is not None:
                    return normalized
        for key in _CASE_SEGMENT_KEYS:
            if key in raw and raw[key] is not None:
                normalized = _raw_to_seg_readings(raw[key])
                if normalized is not None:
                    return normalized
        for key in _CASE_FLAT_KEYS:
            if key in raw and raw[key] is not None:
                normalized = _raw_to_seg_readings(raw[key])
                if normalized is not None:
                    return normalized
        return None

    return _raw_to_seg_readings(raw)


# --------------------------------------------------------------------------- #
# 小型 Dinic（供下界流使用）
# --------------------------------------------------------------------------- #


class _Dinic:
    def __init__(self, n: int) -> None:
        self.n = n
        self.g: list[list[list[int]]] = [[] for _ in range(n)]
        self.to: list[int] = []
        self.cap: list[int] = []
        self.rev: list[int] = []

    def add_edge(self, u: int, v: int, cap: int) -> int:
        edge_index = len(self.g[u])
        forward_id = len(self.to)
        self.g[u].append(forward_id)
        self.to.append(v)
        self.cap.append(cap)
        self.rev.append(forward_id + 1)
        self.g[v].append(forward_id + 1)
        self.to.append(u)
        self.cap.append(0)
        self.rev.append(forward_id)
        return edge_index

    def max_flow(self, s: int, t: int) -> int:
        flow = 0
        INF = 10**18
        while True:
            level = [-1] * self.n
            level[s] = 0
            queue = deque([s])
            while queue:
                u = queue.popleft()
                for eid in self.g[u]:
                    if self.cap[eid] > 0 and level[self.to[eid]] < 0:
                        level[self.to[eid]] = level[u] + 1
                        queue.append(self.to[eid])
            if level[t] < 0:
                return flow

            it = [0] * self.n

            def dfs(u: int, pushed: int) -> int:
                if u == t:
                    return pushed
                while it[u] < len(self.g[u]):
                    eid = self.g[u][it[u]]
                    v = self.to[eid]
                    if self.cap[eid] > 0 and level[v] == level[u] + 1:
                        tr = dfs(v, min(pushed, self.cap[eid]))
                        if tr:
                            self.cap[eid] -= tr
                            self.cap[self.rev[eid]] += tr
                            return tr
                    it[u] += 1
                return 0

            while True:
                pushed = dfs(s, INF)
                if not pushed:
                    break
                flow += pushed


# --------------------------------------------------------------------------- #
# 最少路径覆盖：带下界的 S->T 流，二分最小 K
# --------------------------------------------------------------------------- #


def minimum_cover_paths(
    levels: list[list[Reading]],
    required_edges: list[tuple[int, int, int]],
) -> list[list[int]]:
    """返回最少条路径；每条路径是各层选中的读法下标。

    required_edges: (层 i, 读法 a, 读法 b) 列表，这些相邻搭配必须被覆盖。
    层编号固定从 0 开始，i 覆盖 0..n-2。
    """
    n = len(levels)
    if n == 1:
        needed = [a for (_i, a, _b) in required_edges] if required_edges else []
        return [[a] for a in needed]

    counts = [len(level) for level in levels]
    layer_start: list[int] = []
    total_nodes = 0
    for count in counts:
        layer_start.append(total_nodes)
        total_nodes += count
    S = total_nodes
    T = S + 1
    SS = S + 2
    TT = S + 3
    node_count = TT + 1
    INF = 10**6

    required_set = {(i, a, b) for (i, a, b) in required_edges}
    upper = len(required_edges)

    def build_and_flow(k_value: int) -> list[tuple[int, int, int]] | None:
        """构造下界流并验证 K 可行；可行时返回原始边流量 (u,v,flow)。"""
        dinic = _Dinic(node_count)
        balance = [0] * node_count
        records: list[tuple[int, int, int, int, int]] = []

        def add_lower(u: int, v: int, lower: int, upper_cap: int) -> None:
            init_cap = upper_cap - lower
            edge_index = dinic.add_edge(u, v, init_cap)
            balance[u] -= lower
            balance[v] += lower
            records.append((u, v, lower, init_cap, edge_index))

        # S -> 第 0 层
        for a in range(counts[0]):
            add_lower(S, layer_start[0] + a, 0, INF)
        # 相邻层两两搭配；未覆盖的必选搭配下界 1
        for i in range(n - 1):
            for a in range(counts[i]):
                for b in range(counts[i + 1]):
                    lower = 1 if (i, a, b) in required_set else 0
                    add_lower(
                        layer_start[i] + a,
                        layer_start[i + 1] + b,
                        lower,
                        INF,
                    )
        # 最后一层 -> T
        for a in range(counts[-1]):
            add_lower(layer_start[-1] + a, T, 0, INF)
        # 强制 S->T 流量恰为 K：T -> S 下界=上界=K
        add_lower(T, S, k_value, k_value)

        demand = sum(max(0, x) for x in balance)
        for node, bal in enumerate(balance):
            if bal > 0:
                dinic.add_edge(SS, node, bal)
            elif bal < 0:
                dinic.add_edge(node, TT, -bal)

        achieved = dinic.max_flow(SS, TT)
        if achieved != demand:
            return None

        # 用最终剩余容量还原每条原始边的净流量
        flows: list[tuple[int, int, int]] = []
        for u, v, lower, init_cap, edge_index in records:
            eid = dinic.g[u][edge_index]  # 该记录对应的正向边 id
            extra = init_cap - dinic.cap[eid]
            flows.append((u, v, lower + extra))
        return flows

    if upper == 0:
        return []

    lo, hi = 0, upper
    while lo < hi:
        mid = (lo + hi) // 2
        if build_and_flow(mid) is not None:
            hi = mid
        else:
            lo = mid + 1

    flows = build_and_flow(lo)
    if flows is None:  # 理论不可达：upper=必选边数 一定可行
        raise RuntimeError("补测求解失败：无法构造最小覆盖流")

    # 组装带剩余流量的邻接表（排除 T->S 强制回边）
    adjacency: dict[int, list[list[int]]] = {}
    for u, v, flow in flows:
        if u == T and v == S:
            continue
        if flow > 0:
            adjacency.setdefault(u, []).append([v, flow])

    def node_to_layer_index(node: int) -> tuple[int, int] | None:
        for i in range(n):
            if layer_start[i] <= node < layer_start[i] + counts[i]:
                return i, node - layer_start[i]
        return None

    paths: list[list[int]] = []
    while True:
        starts = adjacency.get(S)
        if not starts or all(item[1] <= 0 for item in starts):
            break
        path_indices: list[int] = []
        u = S
        ok = True
        while u != T:
            choices = adjacency.get(u)
            if not choices:
                ok = False
                break
            chosen = None
            for item in choices:
                if item[1] > 0:
                    chosen = item
                    break
            if chosen is None:
                ok = False
                break
            chosen[1] -= 1
            u = chosen[0]
            mapped = node_to_layer_index(u)
            if mapped is not None:
                _layer, index_in_layer = mapped
                path_indices.append(index_in_layer)
        if ok and len(path_indices) == n:
            paths.append(path_indices)
        else:  # 理论不可达，避免死循环
            break

    return paths


# --------------------------------------------------------------------------- #
# 评估 + 报告组装
# --------------------------------------------------------------------------- #


def _case_segments_to_json(seg_readings: list[list[Reading]]) -> list[list[list[str]]]:
    return [[list(reading) for reading in readings] for readings in seg_readings]


def _flat_syllables(raw: Any) -> tuple[str, ...] | None:
    """若原始用例是“无显式段边界”的一维音节串/字符串，取出音节。"""
    if isinstance(raw, dict):
        for key in _CASE_FLAT_KEYS + _CASE_SEGMENT_KEYS:
            if key in raw and raw[key] is not None:
                return _flat_syllables(raw[key])
        return None
    if isinstance(raw, str):
        from .parsing import split_syllable_string

        parts = split_syllable_string(raw)
        return tuple(parts) if parts else None
    if isinstance(raw, (list, tuple)) and raw and _all_scalar(raw):
        try:
            from .parsing import normalize_syllable

            return tuple(normalize_syllable(x) for x in raw)
        except InputError:
            return None
    return None


def align_flat_to_levels(
    syllables: tuple[str, ...],
    levels: list[list[Reading]],
    *,
    max_alignments: int = 128,
) -> list[list[int]]:
    """把一维音节串按“每段选一种读法”精确对齐到 n 段；返回所有对齐下标路径。"""
    n = len(levels)
    if n == 0 or not syllables:
        return []
    found: list[list[int]] = []
    path: list[int] = []

    def dfs(seg: int, pos: int) -> None:
        if len(found) >= max_alignments:
            return
        if seg == n:
            if pos == len(syllables):
                found.append(list(path))
            return
        if pos >= len(syllables):
            return
        for idx, reading in enumerate(levels[seg]):
            length = len(reading)
            if pos + length <= len(syllables) and tuple(syllables[pos : pos + length]) == reading:
                path.append(idx)
                dfs(seg + 1, pos + length)
                path.pop()

    dfs(0, 0)
    return found


def evaluate_cases(
    segments: Segments | list[Any],
    raw_cases: list[Any],
) -> dict[str, Any]:
    """按 *当前* 词典读法核对旧用例并求最少补测，返回可 JSON 化的核心报告。"""
    levels = distinct_levels(segments)
    n = len(levels)
    index_maps = [{reading: i for i, reading in enumerate(level)} for level in levels]

    covered_nodes: set[int] = set()
    covered_edges: set[tuple[int, int, int]] = set()

    details: list[dict[str, Any]] = []
    valid_indices: list[int] = []
    invalid_indices: list[int] = []

    for position, raw_case in enumerate(raw_cases):
        seg_readings = normalize_old_case(raw_case)
        reason: str | None = None
        reason_message: str | None = None
        resolved_sets: list[tuple[int, ...]] | None = None
        aligned_paths: list[list[int]] | None = None

        if seg_readings is None:
            reason = "unparseable_case"
            reason_message = "用例结构无法解析为逐段音节"
        elif len(seg_readings) != n:
            reason = "segment_count_mismatch"
            reason_message = f"段数对不上：用例 {len(seg_readings)} 段，展品当前读法 {n} 段"
        else:
            sets: list[tuple[int, ...]] = []
            for i, readings in enumerate(seg_readings):
                ids: list[int] = []
                missing_reading: Reading | None = None
                for reading in readings:
                    idx = index_maps[i].get(tuple(reading))
                    if idx is None:
                        missing_reading = tuple(reading)
                        break
                    ids.append(idx)
                if missing_reading is not None:
                    reason = "reading_not_in_dictionary"
                    reason_message = (
                        f"第 {i + 1} 段读法 {' '.join(missing_reading)} "
                        "与当前已生效读法对不上"
                    )
                    break
                sets.append(tuple(dict.fromkeys(ids)))
            if reason is None:
                resolved_sets = sets

        # 宽松兜底：一维音节串没有显式段边界时，按当前读法精确对齐到各段。
        if resolved_sets is None and n > 0:
            flat = _flat_syllables(raw_case)
            if flat is not None:
                alignments = align_flat_to_levels(flat, levels)
                if alignments:
                    aligned_paths = alignments
                    union_sets: list[tuple[int, ...]] = []
                    for i in range(n):
                        union_sets.append(
                            tuple(dict.fromkeys(path[i] for path in alignments))
                        )
                    resolved_sets = union_sets
                    reason = None
                    reason_message = None

        serial = position + 1
        if reason is not None or resolved_sets is None:
            invalid_indices.append(position)
            details.append(
                {
                    "index": position,
                    "idx": position,
                    "serial": serial,
                    "no": serial,
                    "number": serial,
                    "seq": serial,
                    "valid": False,
                    "ok": False,
                    "counted": False,
                    "status": "invalid",
                    "result": "invalid",
                    "reason": reason,
                    "error": reason,
                    "message": reason_message,
                    "segments": (
                        _case_segments_to_json(seg_readings)
                        if seg_readings is not None
                        else None
                    ),
                    "raw": raw_case,
                }
            )
            continue

        # 有效：登记覆盖
        if aligned_paths is not None:
            # 一维音节串可能有多种对齐：只覆盖真实存在的对齐路径上的搭配
            if n == 1:
                for path in aligned_paths:
                    covered_nodes.add(path[0])
            else:
                for path in aligned_paths:
                    for i in range(n - 1):
                        covered_edges.add((i, path[i], path[i + 1]))
        elif n == 1:
            covered_nodes.update(resolved_sets[0])
        else:
            for i in range(n - 1):
                for a in resolved_sets[i]:
                    for b in resolved_sets[i + 1]:
                        covered_edges.add((i, a, b))

        valid_indices.append(position)
        details.append(
            {
                "index": position,
                "idx": position,
                "serial": serial,
                "no": serial,
                "number": serial,
                "seq": serial,
                "valid": True,
                "ok": True,
                "counted": True,
                "status": "valid",
                "result": "valid",
                "reason": None,
                "aligned_flat_syllables": aligned_paths is not None,
                "alignment_count": len(aligned_paths) if aligned_paths else 0,
                "message": "段数与各段音节均与当前读法对得上",
                "segment_indices": [list(ids) for ids in resolved_sets],
                "segments": (
                    _case_segments_to_json(seg_readings)
                    if seg_readings is not None
                    else [
                        [list(levels[i][idx]) for idx in ids]
                        for i, ids in enumerate(resolved_sets)
                    ]
                ),
                "raw": raw_case,
            }
        )

    return _build_report(
        levels=levels,
        covered_nodes=covered_nodes,
        covered_edges=covered_edges,
        details=details,
        valid_indices=valid_indices,
        invalid_indices=invalid_indices,
        no_readings=False,
        raw_cases=raw_cases,
    )


def evaluate_without_readings(raw_cases: list[Any]) -> dict[str, Any]:
    """展品已删除/无读法时：保留用例，全部无法核对，并提示暂无读法。"""
    details: list[dict[str, Any]] = []
    invalid_indices: list[int] = []
    for position, raw_case in enumerate(raw_cases):
        serial = position + 1
        invalid_indices.append(position)
        seg_readings = normalize_old_case(raw_case)
        details.append(
            {
                "index": position,
                "idx": position,
                "serial": serial,
                "no": serial,
                "number": serial,
                "seq": serial,
                "valid": False,
                "ok": False,
                "counted": False,
                "status": "no_active_readings",
                "result": "invalid",
                "reason": "no_active_readings",
                "error": "EXHIBIT_READINGS_UNAVAILABLE",
                "message": "展品已删除或不存在，当前暂无读法，无法核算该用例",
                "segments": (
                    _case_segments_to_json(seg_readings)
                    if seg_readings is not None
                    else None
                ),
                "raw": raw_case,
            }
        )

    return _build_report(
        levels=[],
        covered_nodes=set(),
        covered_edges=set(),
        details=details,
        valid_indices=[],
        invalid_indices=invalid_indices,
        no_readings=True,
        raw_cases=raw_cases,
    )


def _build_report(
    *,
    levels: list[list[Reading]],
    covered_nodes: set[int],
    covered_edges: set[tuple[int, int, int]],
    details: list[dict[str, Any]],
    valid_indices: list[int],
    invalid_indices: list[int],
    no_readings: bool,
    raw_cases: list[Any],
) -> dict[str, Any]:
    n = len(levels)
    invalid_serials = [i + 1 for i in invalid_indices]
    valid_serials = [i + 1 for i in valid_indices]

    boundaries: list[dict[str, Any]] = []
    required_edges: list[tuple[int, int, int]] = []
    total_combos = 0
    covered_combos = 0

    if n == 1:
        total_combos = len(levels[0])
        covered_combos = len(covered_nodes)
        uncovered_nodes = [a for a in range(len(levels[0])) if a not in covered_nodes]
        # 单段：每个未覆盖读法一条用例
        paths = [[a] for a in uncovered_nodes]
    elif n >= 2:
        for i in range(n - 1):
            r_left = len(levels[i])
            r_right = len(levels[i + 1])
            all_pairs = [(a, b) for a in range(r_left) for b in range(r_right)]
            covered_here = [(a, b) for (a, b) in all_pairs if (i, a, b) in covered_edges]
            uncovered_here = [
                (a, b) for (a, b) in all_pairs if (i, a, b) not in covered_edges
            ]
            for a, b in uncovered_here:
                required_edges.append((i, a, b))
            total_combos += len(all_pairs)
            covered_combos += len(covered_here)
            boundaries.append(
                {
                    "segment_index": i,
                    "pair_index": i,
                    "segment": i + 1,
                    "left_segment": i + 1,
                    "right_segment": i + 2,
                    "next_segment": i + 2,
                    "left_count": r_left,
                    "right_count": r_right,
                    "total": len(all_pairs),
                    "covered_count": len(covered_here),
                    "uncovered_count": len(uncovered_here),
                    "covered_pairs": [[a, b] for a, b in covered_here],
                    "uncovered_pairs": [[a, b] for a, b in uncovered_here],
                }
            )
        paths = minimum_cover_paths(levels, required_edges)
    else:
        paths = []

    supplement_cases: list[list[list[str]]] = []
    supplement_nested: list[list[list[list[str]]]] = []
    supplement_flat: list[list[str]] = []
    supplement_detailed: list[dict[str, Any]] = []

    for order, path in enumerate(paths):
        # 两层：case -> segment -> syllables（完整逐段音节）
        two_layer = [list(levels[i][idx]) for i, idx in enumerate(path)]
        # 三层：case -> segment -> readings(恰好一种) -> syllables
        three_layer = [[list(levels[i][idx])] for i, idx in enumerate(path)]
        flat = [syl for reading in two_layer for syl in reading]
        supplement_cases.append(two_layer)
        supplement_nested.append(three_layer)
        supplement_flat.append(flat)
        supplement_detailed.append(
            {
                "index": order,
                "case_no": order + 1,
                "serial": order + 1,
                "segments": two_layer,
                "syllables_per_segment": two_layer,
                "segment_syllables": two_layer,
                "readings": two_layer,
                "segment_readings": three_layer,
                "nested_segments": three_layer,
                "three_layer_segments": three_layer,
                "exhibit_style": {"segments": three_layer},
                "syllables": flat,
                "full_syllables": flat,
                "full_reading": flat,
                "text": " ".join(flat),
            }
        )

    k = len(supplement_cases)
    uncovered_combos = max(0, total_combos - covered_combos)

    coverage = {
        "segments": n,
        "segment_count": n,
        "pair_count": max(0, n - 1),
        "adjacent_pair_count": max(0, n - 1),
        "boundaries": boundaries,
        "adjacent_pairs": boundaries,
        "pairs": boundaries,
        "total_combinations": total_combos,
        "total_pair_combinations": total_combos,
        "covered_combinations": covered_combos,
        "covered_pair_combinations": covered_combos,
        "uncovered_combinations": uncovered_combos,
        "uncovered_pair_combinations": uncovered_combos,
        "all_covered": uncovered_combos == 0,
        "complete": uncovered_combos == 0,
    }
    if n == 1 and levels:
        coverage["readings_total"] = len(levels[0])
        coverage["readings_covered"] = len(covered_nodes)
        coverage["readings_uncovered"] = len(levels[0]) - len(covered_nodes)

    return {
        "status": "no_readings" if no_readings else "ready",
        "segments_count": n,
        "segment_count": n,
        "distinct_reading_counts": [len(level) for level in levels],
        "variant_counts": [len(level) for level in levels],
        "case_count": len(raw_cases),
        "total_cases": len(raw_cases),
        "registered_count": len(raw_cases),
        "valid_count": len(valid_indices),
        "invalid_count": len(invalid_indices),
        "valid_indices": valid_indices,
        "invalid_indices": invalid_indices,
        "invalid_indexes": invalid_indices,
        "valid_indexes": valid_indices,
        "invalid_case_indexes": invalid_indices,
        "failed_indices": invalid_indices,
        "failed_indexes": invalid_indices,
        "invalid_positions": invalid_indices,
        "valid_serials": valid_serials,
        "invalid_serials": invalid_serials,
        "valid_numbers": valid_serials,
        "invalid_numbers": invalid_serials,
        "failed_serials": invalid_serials,
        "invalid_case_numbers": invalid_serials,
        "invalid_serial_numbers": invalid_serials,
        "invalid_case_serials": invalid_serials,
        "valid_case_numbers": valid_serials,
        # “失效用例的序号”：按中文序号习惯给 1 基编号
        "invalid_cases": invalid_serials,
        "valid_cases": valid_serials,
        "invalid_case_indices": invalid_indices,
        "valid_case_indices": valid_indices,
        "case_results": details,
        "cases_detail": details,
        "case_details": details,
        "results": details,
        "coverage": coverage,
        "pair_coverage": coverage,
        "adjacent_pairs": boundaries,
        "supplement_cases": supplement_cases,
        "supplementary_cases": supplement_cases,
        "additional_cases": supplement_cases,
        "extra_cases": supplement_cases,
        "new_cases": supplement_cases,
        "missing_cases": supplement_cases,
        "minimal_cases": supplement_cases,
        "minimum_cases": supplement_cases,
        "minimum_supplement_cases": supplement_cases,
        "minimal_supplement_cases": supplement_cases,
        "minimum_supplementary_cases": supplement_cases,
        "retest_cases": supplement_cases,
        "makeup_cases": supplement_cases,
        "supplement_cases_nested": supplement_nested,
        "supplement_cases_three_layer": supplement_nested,
        "supplement_cases_flat": supplement_flat,
        "supplement_full_syllables": supplement_flat,
        "supplement_texts": [" ".join(f) for f in supplement_flat],
        "supplement_cases_detailed": supplement_detailed,
        "supplement_case_details": supplement_detailed,
        "min_count": k,
        "minimum_count": k,
        "minimum": k,
        "minimal": k,
        "minimum_supplement_count": k,
        "supplement_count": k,
        "supplementary_count": k,
        "additional_case_count": k,
        "required_new_cases": k,
        "minimal_case_count": k,
        "is_complete": k == 0 and not no_readings,
        "all_covered": coverage["all_covered"] if not no_readings else False,
    }
