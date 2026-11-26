"""补测单（回归用例单）的内存存储与请求体提取。

单据只持久化：单号、所选展品编号、开单时的读法快照（备查）、
登记的至多 64 条旧用例。每次查单都按 *查单当时* 词典中已生效的
读法实时核算 —— 这样更正词典前后查同一单能得到不同的补测清单，
展品删除后查单也能提示“暂无读法”且单据/用例仍保留。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .coverage import MAX_OLD_CASES, evaluate_cases, evaluate_without_readings
from .parsing import InputError, id_to_key, parse_id

_EXHIBIT_ID_KEYS = (
    "exhibit_id",
    "exhibitId",
    "exhibitID",
    "exhibit_code",
    "exhibitCode",
    "eid",
    "code",
    "id",
    "exhibit",
    "展品编号",
    "展品id",
    "编号",
)
_CASES_KEYS = (
    "cases",
    "case",
    "old_cases",
    "oldCases",
    "old_case_list",
    "old",
    "existing_cases",
    "existingCases",
    "regression_cases",
    "regressionCases",
    "test_cases",
    "testCases",
    "history_cases",
    "historyCases",
    "submitted_cases",
    "case_list",
    "caseList",
    "case_data",
    "items",
    "records",
    "旧用例",
    "用例",
    "回归用例",
)
_ORDER_ID_KEYS = (
    "order_id",
    "orderId",
    "orderID",
    "order_no",
    "orderNo",
    "ticket_id",
    "sheet_id",
    "单号",
)


@dataclass
class RegressionOrder:
    raw_id: Any
    key: str
    exhibit_id: Any
    exhibit_key: str
    raw_cases: list[Any]
    title: str | None = None
    note: str | None = None
    created_at: float = field(default_factory=time.time)
    readings_snapshot: Any = None

    def public_meta(self) -> dict[str, Any]:
        return {
            "id": self.raw_id,
            "order_id": self.raw_id,
            "orderId": self.raw_id,
            "order_no": self.raw_id,
            "key": self.key,
            "exhibit_id": self.exhibit_id,
            "exhibitId": self.exhibit_id,
            "exhibit_code": self.exhibit_id,
            "created_at": self.created_at,
            "title": self.title,
            "note": self.note,
            "cases": self.raw_cases,
            "old_cases": self.raw_cases,
            "registered_cases": self.raw_cases,
            "readings_snapshot_at_creation": self.readings_snapshot,
        }


class OrderStore:
    def __init__(self) -> None:
        self._orders: dict[str, RegressionOrder] = {}
        self._lock = threading.RLock()
        self._auto_seq = 0

    def clear(self) -> None:
        with self._lock:
            self._orders.clear()
            self._auto_seq = 0

    def create(
        self,
        *,
        exhibit_id: Any,
        raw_cases: list[Any],
        raw_order_id: Any = None,
        title: str | None = None,
        note: str | None = None,
        readings_snapshot: Any = None,
    ) -> RegressionOrder:
        with self._lock:
            if raw_order_id is None:
                self._auto_seq += 1
                # 避免与客户端字符串单号撞键
                while str(self._auto_seq) in self._orders:
                    self._auto_seq += 1
                raw_id: Any = self._auto_seq
            else:
                raw_id = raw_order_id
            order = RegressionOrder(
                raw_id=raw_id,
                key=id_to_key(raw_id),
                exhibit_id=exhibit_id,
                exhibit_key=id_to_key(exhibit_id),
                raw_cases=list(raw_cases),
                title=title,
                note=note,
                readings_snapshot=readings_snapshot,
            )
            self._orders[order.key] = order
            return order

    def get(self, order_id: Any) -> RegressionOrder | None:
        with self._lock:
            return self._orders.get(id_to_key(order_id))

    def list_orders(self) -> list[RegressionOrder]:
        with self._lock:
            return list(self._orders.values())

    def delete(self, order_id: Any) -> bool:
        with self._lock:
            key = id_to_key(order_id)
            if key in self._orders:
                del self._orders[key]
                return True
            return False


# --------------------------------------------------------------------------- #
# 请求体提取
# --------------------------------------------------------------------------- #


def _extract_exhibit_id(raw: dict[str, Any], *, include_bare_id: bool = True) -> Any:
    keys = _EXHIBIT_ID_KEYS if include_bare_id else tuple(
        k for k in _EXHIBIT_ID_KEYS if k != "id"
    )
    for key in keys:
        if key in raw and raw[key] is not None:
            value = raw[key]
            if isinstance(value, dict):
                # {"exhibit": {"id": "E1", ...}}
                for sub in _EXHIBIT_ID_KEYS:
                    if sub in value and value[sub] is not None and not isinstance(value[sub], dict):
                        return parse_id(value[sub])
                continue
            return parse_id(value)
    return None


def extract_order_payload(raw: Any) -> tuple[Any, list[Any], Any, str | None, str | None]:
    """从各种常见请求形状中提取 (展品编号, 旧用例数组, 客户端单号, 标题, 备注)。"""
    if isinstance(raw, list):
        # 裸数组：整体当作旧用例；展品编号只能靠查询参数（路由层补）
        return None, list(raw), None, None, None

    if not isinstance(raw, dict):
        raise InputError("开单请求必须是 JSON 对象，包含 exhibit_id 与 cases 旧用例数组")

    # {"order": {...}} / {"data": {...}} 信封
    body = raw
    for envelope in ("order", "ticket", "sheet", "data", "payload"):
        inner = raw.get(envelope)
        if isinstance(inner, dict) and (
            any(k in inner for k in _EXHIBIT_ID_KEYS) or any(k in inner for k in _CASES_KEYS)
        ):
            body = inner
            break

    exhibit_id = _extract_exhibit_id(body, include_bare_id=False)
    bare_id: Any = None
    if body.get("id") is not None and not isinstance(body.get("id"), (dict, list)):
        bare_id = parse_id(body["id"])
    if exhibit_id is None and bare_id is not None:
        # 没有更强的展品字段时，裸 id 按“展品编号”处理
        exhibit_id = bare_id
        bare_id = None

    raw_cases: Any = None
    for key in _CASES_KEYS:
        if key in body and body[key] is not None:
            raw_cases = body[key]
            break
    if raw_cases is None:
        # 也许 cases 就放在 "data" 列表里
        data = body.get("data")
        if isinstance(data, list):
            raw_cases = data
    if raw_cases is None:
        raw_cases = []
    # 单条简写："case": {...} / "case": "..." 视为只登记一条
    if isinstance(raw_cases, (dict, str)):
        raw_cases = [raw_cases]
    if not isinstance(raw_cases, list):
        raise InputError("旧用例 cases 必须是数组（至多 64 条）")
    if len(raw_cases) > MAX_OLD_CASES:
        raise InputError(f"一张单至多登记 {MAX_OLD_CASES} 条旧用例，当前 {len(raw_cases)} 条")

    order_id: Any = None
    for key in _ORDER_ID_KEYS:
        if key in body and body[key] is not None:
            order_id = parse_id(body[key])
            break
    if order_id is None and bare_id is not None:
        # 已用强字段确定展品时，裸 id 视为客户端指定的单号
        order_id = bare_id

    title = body.get("title") or body.get("name") or body.get("标题")
    note = body.get("note") or body.get("remark") or body.get("description") or body.get("备注")
    return exhibit_id, list(raw_cases), order_id, title, note


def extract_order_id_from_body(raw: Any) -> Any:
    if isinstance(raw, dict):
        for key in _ORDER_ID_KEYS + ("id",):
            if key in raw and raw[key] is not None:
                return parse_id(raw[key])
    return None


# --------------------------------------------------------------------------- #
# 查单报告
# --------------------------------------------------------------------------- #


def build_order_report(order: RegressionOrder, exhibit: Any) -> dict[str, Any]:
    """exhibit 为 store.Exhibit 或 None（已删除/不存在）。"""
    if exhibit is None:
        core = evaluate_without_readings(order.raw_cases)
        exhibit_block: Any = None
        message = (
            "所选展品已从词典删除或不存在，当前暂无读法；"
            f"单据 {order.raw_id!r} 与已登记的 {len(order.raw_cases)} 条旧用例均已保留。"
        )
        notice = "暂无读法"
    else:
        core = evaluate_cases(exhibit.segments, order.raw_cases)
        exhibit_block = exhibit.public_dict()
        if core["invalid_count"]:
            message = (
                f"按查单时已生效的 {core['segments_count']} 段读法核算："
                f"{core['valid_count']} 条旧用例有效，"
                f"{core['invalid_count']} 条失效，"
                f"最少补测 {core['supplement_count']} 条。"
            )
        else:
            message = (
                f"按查单时已生效的 {core['segments_count']} 段读法核算："
                f"{core['valid_count']} 条旧用例全部有效，"
                f"最少补测 {core['supplement_count']} 条。"
            )
        notice = None

    meta = order.public_meta()

    # 开单时快照对应的核算结果（备查；主字段始终是“查单当时”口径）
    creation_report: Any = None
    if order.readings_snapshot is not None:
        try:
            creation_report = evaluate_cases(order.readings_snapshot, order.raw_cases)
        except Exception:  # 快照仅作备查，不应影响查单主流程
            creation_report = None

    report: dict[str, Any] = {
        "ok": True,
        "status": core["status"],
        "message": message,
        "notice": notice,
        "warning": notice,
        "exhibit_found": exhibit is not None,
        "exhibit_exists": exhibit is not None,
        "has_readings": exhibit is not None,
        "readings_available": exhibit is not None,
        "exhibit": exhibit_block,
        "exhibit_id": order.exhibit_id,
        "exhibitId": order.exhibit_id,
        "exhibit_code": order.exhibit_id,
        "basis": "query_time_effective_readings",
        "accounting_basis": "查单当时已生效的读法",
        "creation_report": creation_report,
        "at_creation": creation_report,
        **meta,
        **core,
    }
    # id/order_id 以单据为准（meta 已含），避免被 core 覆盖
    report["id"] = order.raw_id
    report["order_id"] = order.raw_id
    report["orderId"] = order.raw_id
    return report
