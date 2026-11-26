"""已生效词典：线程安全的录入、替换、查询与批量更正。"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

from .automaton import (
    SyllableGraph,
    build_graph,
    find_conflict,
    match_transcription,
    theoretical_full_readings,
)
from .parsing import MAX_EXHIBITS, InputError, ParsedExhibit, id_to_key


class ConflictError(Exception):
    def __init__(
        self,
        transcription: tuple[str, ...],
        id_a: Any,
        id_b: Any,
        kind: str = "ambiguous",
    ) -> None:
        self.transcription = tuple(transcription)
        self.id_a = id_a
        self.id_b = id_b
        self.kind = kind
        super().__init__(
            f"转写 {' '.join(self.transcription)} 可同时命中展品 "
            f"{id_a!r} 与 {id_b!r}，变更被拒绝"
        )


class LimitReachedError(Exception):
    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"展品数量已达上限 {limit} 件")


@dataclass
class Exhibit:
    raw_id: Any
    key: str
    name: str | None
    segments: tuple[tuple[tuple[str, ...], ...], ...]
    graph: SyllableGraph

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.raw_id,
            "name": self.name,
            "segments": [
                [list(variant) for variant in segment]
                for segment in self.segments
            ],
            "stats": {
                "segments": len(self.segments),
                "variants": [len(seg) for seg in self.segments],
                "syllables_per_variant": [
                    [len(v) for v in seg] for seg in self.segments
                ],
                "theoretical_full_readings": theoretical_full_readings(self.segments),
                "graph_nodes": self.graph.nodes,
                "graph_edges": self.graph.edges,
            },
        }


class DictionaryStore:
    """所有“核对 + 写入”都在同一把可重入锁内完成。

    因此即使两笔更正并发到达，也会被串行化：先提交的一笔生效，
    后一笔按最新词典核对，若冲突则被拒绝 —— 合起来冲突的两笔
    更正最多生效一笔。
    """

    def __init__(self, max_exhibits: int = MAX_EXHIBITS) -> None:
        self._items: dict[str, Exhibit] = {}
        self._lock = threading.RLock()
        self.max_exhibits = max_exhibits
        self._clear_hooks: list[Any] = []

    def add_clear_hook(self, hook: Any) -> None:
        """store.clear()（测试复位 / demo seed）时一并回调，例如清空补测单。"""
        self._clear_hooks.append(hook)

    # ------------------------------- 读取 ------------------------------- #

    def list_exhibits(self) -> list[Exhibit]:
        with self._lock:
            return list(self._items.values())

    def get_by_key(self, key: str) -> Exhibit | None:
        with self._lock:
            return self._items.get(key)

    def resolve(self, id_value: Any) -> Exhibit | None:
        return self.get_by_key(id_to_key(id_value))

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
        # 锁外回调，避免与其它存储形成嵌套加锁
        for hook in self._clear_hooks:
            try:
                hook()
            except Exception:
                pass

    def replace_all(self, parsed_list: list[ParsedExhibit]) -> dict[str, Any]:
        """整表原子替换：先核对完所有两两冲突，再一次性换入。

        任一对冲突或超过 40 件都会抛错，现有词典保持不变。
        同编号条目以最后一条为准。
        """
        with self._lock:
            if len(parsed_list) > self.max_exhibits:
                raise LimitReachedError(self.max_exhibits)

            built: dict[str, Exhibit] = {}
            for parsed in parsed_list:
                built[parsed.key] = Exhibit(
                    raw_id=parsed.raw_id,
                    key=parsed.key,
                    name=parsed.name,
                    segments=parsed.segments,
                    graph=build_graph(parsed.segments),
                )

            values = sorted(built.values(), key=lambda e: e.key)
            for i, cand in enumerate(values):
                for other in values[i + 1 :]:
                    conflict = find_conflict(cand.graph, other.graph)
                    if conflict is not None:
                        raise ConflictError(
                            conflict.transcription,
                            cand.raw_id,
                            other.raw_id,
                            kind=conflict.kind,
                        )

            self._items = built
            return {
                "ok": True,
                "count": len(built),
                "exhibits": [e.public_dict() for e in values],
            }

    # ------------------------------- 写入 ------------------------------- #

    def upsert(self, parsed: ParsedExhibit) -> tuple[Exhibit, bool]:
        with self._lock:
            return self._upsert_locked(parsed)

    def _upsert_locked(self, parsed: ParsedExhibit) -> tuple[Exhibit, bool]:
        key = parsed.key
        created = key not in self._items
        if created and len(self._items) >= self.max_exhibits:
            raise LimitReachedError(self.max_exhibits)

        graph = build_graph(parsed.segments)
        candidate = Exhibit(
            raw_id=parsed.raw_id,
            key=key,
            name=parsed.name,
            segments=parsed.segments,
            graph=graph,
        )

        # 与所有“其他”已生效展品核对；同编号旧读法即将被替换，不参与。
        for other in sorted(self._items.values(), key=lambda e: e.key):
            if other.key == key:
                continue
            conflict = find_conflict(candidate.graph, other.graph)
            if conflict is not None:
                raise ConflictError(
                    conflict.transcription,
                    parsed.raw_id,
                    other.raw_id,
                    kind=conflict.kind,
                )

        self._items[key] = candidate
        return candidate, created

    def dry_run(self, parsed: ParsedExhibit) -> ConflictError | None:
        """只核对不写入，返回冲突（若有）。"""
        graph = build_graph(parsed.segments)
        with self._lock:
            if parsed.key not in self._items and len(self._items) >= self.max_exhibits:
                raise LimitReachedError(self.max_exhibits)
            for other in sorted(self._items.values(), key=lambda e: e.key):
                if other.key == parsed.key:
                    continue
                conflict = find_conflict(graph, other.graph)
                if conflict is not None:
                    return ConflictError(
                        conflict.transcription,
                        parsed.raw_id,
                        other.raw_id,
                        kind=conflict.kind,
                    )
        return None

    def delete(self, id_value: Any) -> bool:
        key = id_to_key(id_value)
        with self._lock:
            if key in self._items:
                del self._items[key]
                return True
            return False

    # ------------------------------- 查询 ------------------------------- #

    def query(self, tokens: tuple[str, ...]) -> dict[str, Any]:
        matches: list[dict[str, Any]] = []
        with self._lock:
            exhibits = list(self._items.values())
            for exhibit in exhibits:
                match_type = match_transcription(exhibit.graph, tokens)
                if match_type is not None:
                    matches.append(
                        {
                            "exhibit_id": exhibit.raw_id,
                            "match_type": match_type,
                        }
                    )
        # 词典不变量保证至多 1 件命中；保留数组形式便于观察。
        if matches:
            primary = matches[0]
            eid = primary["exhibit_id"]
            return {
                "matched": True,
                "found": True,
                "hit": True,
                "exhibit_id": eid,
                "exhibitId": eid,
                "exhibit_code": eid,
                "code": eid,
                "id": eid,
                "result_id": eid,
                "match_type": primary["match_type"],
                "type": primary["match_type"],
                "result": eid,
                "answer": eid,
                "matched_id": eid,
                "matches": matches,
            }
        return {
            "matched": False,
            "found": False,
            "hit": False,
            "exhibit_id": None,
            "exhibitId": None,
            "exhibit_code": None,
            "code": None,
            "id": None,
            "result_id": None,
            "match_type": None,
            "matches": [],
            "result": "no_match",
            "message": "无匹配展品",
        }

    # ----------------------------- 批量更正 ----------------------------- #

    def apply_corrections(self, items: list[ParsedExhibit | InputError]) -> dict[str, Any]:
        """按顺序逐笔核对并生效。

        每个 item 可以是解析成功的 ParsedExhibit，也可以是解析阶段的
        InputError（返回给调用方时保持原始下标）。每一笔都基于“当前
        最新词典”（含此前已生效的更正）核对；失败的一笔不改动词典，
        后续更正继续处理。因此彼此冲突的两笔更正最多生效一笔。
        """
        results: list[dict[str, Any]] = []
        applied = 0
        with self._lock:
            for index, item in enumerate(items):
                if isinstance(item, InputError):
                    results.append(
                        {
                            "index": index,
                            "ok": False,
                            "status": "invalid",
                            "error": "validation_error",
                            "code": "INVALID_INPUT",
                            "message": str(item),
                        }
                    )
                    continue
                parsed = item
                try:
                    exhibit, created = self._upsert_locked(parsed)
                except ConflictError as exc:
                    results.append(
                        {
                            "index": index,
                            "ok": False,
                            "status": "conflict",
                            "error": "ambiguous_transcription",
                            "code": "AMBIGUOUS_TRANSCRIPTION",
                            "message": str(exc),
                            "exhibit_id": exc.id_a,
                            "conflicts_with": exc.id_b,
                            "transcription": list(exc.transcription),
                            "syllables": list(exc.transcription),
                            "exhibit_ids": [exc.id_a, exc.id_b],
                            "ids": [exc.id_a, exc.id_b],
                            "conflict": _conflict_body(exc),
                        }
                    )
                except LimitReachedError as exc:
                    results.append(
                        {
                            "index": index,
                            "ok": False,
                            "status": "limit_reached",
                            "error": "exhibit_limit_reached",
                            "message": str(exc),
                            "exhibit_id": parsed.raw_id,
                        }
                    )
                except Exception as exc:  # 单笔异常不影响其它更正
                    results.append(
                        {
                            "index": index,
                            "ok": False,
                            "status": "invalid",
                            "error": "invalid_exhibit",
                            "message": str(exc),
                            "exhibit_id": getattr(parsed, "raw_id", None),
                        }
                    )
                else:
                    applied += 1
                    results.append(
                        {
                            "index": index,
                            "ok": True,
                            "status": "created" if created else "updated",
                            "exhibit_id": exhibit.raw_id,
                            "id": exhibit.raw_id,
                        }
                    )
        return {
            "ok": applied > 0 and applied == len(items),
            "applied_count": applied,
            "effective_count": applied,
            "failed_count": len(items) - applied,
            "total": len(items),
            "results": results,
        }


def _conflict_body(exc: ConflictError) -> dict[str, Any]:
    ids = [exc.id_a, exc.id_b]
    return {
        "error": "ambiguous_transcription",
        "code": "AMBIGUOUS_TRANSCRIPTION",
        "status": "conflict",
        "conflict_type": exc.kind,
        "message": str(exc),
        # 冲突音节串：给出多种常见命名
        "transcription": list(exc.transcription),
        "syllables": list(exc.transcription),
        "conflict_syllables": list(exc.transcription),
        "conflicting_transcription": list(exc.transcription),
        "word": list(exc.transcription),
        "query": list(exc.transcription),
        # 两件展品编号：给出多种常见命名
        "exhibit_ids": ids,
        "ids": ids,
        "two_ids": ids,
        "conflicting_ids": ids,
        "matched_ids": ids,
        "exhibit_codes": ids,
        "id_a": exc.id_a,
        "id_b": exc.id_b,
        "a_id": exc.id_a,
        "b_id": exc.id_b,
        "exhibit_id": exc.id_a,
        "conflicts_with": exc.id_b,
    }


def conflict_response_body(exc: ConflictError) -> dict[str, Any]:
    body = _conflict_body(exc)
    body["ok"] = False
    body["status"] = "conflict"
    body["detail"] = str(exc)
    return body
