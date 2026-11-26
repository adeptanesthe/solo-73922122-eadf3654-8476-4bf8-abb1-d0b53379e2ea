"""FastAPI 入口：展品读法录入、转写查询、冲突核对与批量更正。

启动：
    uvicorn app.main:app --host 0.0.0.0 --port 8000
然后打开 http://localhost:8000/docs ，页面顶部的描述里有按序演示脚本。
"""

from __future__ import annotations

import dataclasses
from typing import Any

from fastapi import Body, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import __version__
from .coverage import MAX_OLD_CASES, evaluate_cases
from .demo import (
    CONFLICT_EXHIBIT,
    CORRECTION_A,
    CORRECTION_B,
    DEMO_EXHIBITS,
    REGRESSION_DEMO_CASES,
    REGRESSION_DEMO_CORRECTION,
    REGRESSION_DEMO_EXHIBIT,
)
from .parsing import (
    MAX_EXHIBITS,
    InputError,
    coerce_path_id,
    extract_query_payload,
    extract_segments_raw,
    id_to_key,
    parse_exhibit,
    parse_segments,
    parse_transcription,
    query_item_to_raw,
)
from .regression import (
    OrderStore,
    build_order_report,
    extract_order_id_from_body,
    extract_order_payload,
)
from .store import ConflictError, DictionaryStore, LimitReachedError, conflict_response_body

store = DictionaryStore(max_exhibits=MAX_EXHIBITS)
# 补测单独立存储；词典 clear()（demo seed / 测试复位）时一并清空，保证序号可复现
order_store = OrderStore()
store.add_clear_hook(order_store.clear)

DESCRIPTION = """
展厅导览语音匹配服务。把每件展品的“编号 + 分段读法”录入词典，
然后用语音转写得到的拼音音节串查询展品。

## 数据结构

每件展品：`编号 id` + `segments`（1~12 段）；每段 1~4 种读法；
每种读法 1~4 个音节。各段任选一种读法、按序拼接即为一个完整称呼。

查询转写允许：

1. 与某个完整称呼**完全一致**；
2. 等于某个完整称呼**恰好漏掉一个音节**后的音节串。

## 推荐演示顺序（在本页 Swagger 上直接 Try it out）

1. `POST /api/demo/seed`：载入 3 件演示展品（会先清空词典）。
2. `POST /api/query`，选 **“全称 qing tong ding”** 示例 -> 命中 E01（exact）。
3. 同一接口选 **“漏掉 tong -> qing ding”** 示例 -> 仍命中 E01
   （one_syllable_omitted）。
4. `POST /api/exhibits`，选 **“冲突录入 E04”** 示例 -> 409，
   返回冲突音节 `["qing","ding"]` 与两件编号 `E04 / E01`，词典不变。
5. `POST /api/corrections`，选 **“两笔互相冲突的更正”** 示例 ->
   E02 生效、E03 被拒，`applied_count=1`，即最多生效一笔。
6. `GET /api/exhibits` 查看当前已生效词典。

核对两件展品是否冲突时使用紧凑音节自动机的乘积搜索，
**不展开**最多 4^12 种完整称呼。

---

## 补测单：读法更正后的拼音回归用例补齐（新）

展品改过称呼读法后，可“开单”选择一件词典中的展品并登记至多 **64** 条
旧用例（每条给出完整的逐段音节）。`GET` 查单时按 **查单当时已生效** 的
读法实时核算：

- 段数一致、且每段音节序列都能在该段当前读法中找到，旧用例才算有效；
  段内读法罗列/调换顺序不影响核对（按音节内容比对，不按下标）。
- 其余整条不计，响应同时给出 0 基 `invalid_indices` 与中文序号习惯的
  1 基 `invalid_cases` / `invalid_serials`。
- 返回 **最少条数** 的补测用例，与有效旧用例一起覆盖每对相邻段的全部
  读法搭配；只有一段时覆盖该段每种读法。同段相同音节序列的读法先去重。
- 补测用例是贯穿所有段的完整逐段音节，允许经过已覆盖的搭配。求解用
  分层图上的最小下界流，**不展开全部完整称呼**。
- 展品被删除后查单返回 200 与“暂无读法”提示，单据和旧用例仍保留。

### 在 /docs 演示“更正词典前后的补测清单”

7. `POST /api/demo/regression-seed`：准备展品 `R1`（3 段各 2 种读法）
   与一张含 2 条旧用例的补测单，响应里直接给出“更正前”清单：
   两条旧用例均有效，最少补测 **2** 条；记下 `order_id`（通常为 1）。
8. `GET /api/regression/orders/1`：随时复查“更正前”报告。
9. `PUT /api/exhibits/R1`，选示例 **“补测演示·更正 ceng→cheng”** 并
   Execute，更正词典。
10. 再次 `GET /api/regression/orders/1`：旧用例第 2 条失效
    （`invalid_indices=[1]`、`invalid_cases=[2]`），“更正后”最少补测
    **3** 条。也可直接 `POST /api/demo/regression-flow` 一次拿到前后两份清单。
"""

TAGS_METADATA = [
    {"name": "exhibits", "description": "展品读法的录入、替换、查询与删除"},
    {"name": "query", "description": "用拼音音节串查询命中的展品"},
    {"name": "corrections", "description": "核对与批量更正"},
    {"name": "regression", "description": "补测单：旧用例核对与最少覆盖补测求解"},
    {"name": "demo", "description": "一键载入演示数据"},
]

app = FastAPI(
    title="展厅导览 · 拼音音节展品匹配",
    version=__version__,
    description=DESCRIPTION,
    openapi_tags=TAGS_METADATA,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------------- #
# 异常 -> 统一 JSON 信封
# --------------------------------------------------------------------------- #


@app.exception_handler(InputError)
async def input_error_handler(_: Request, exc: InputError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "ok": False,
            "status": "invalid",
            "error": "validation_error",
            "code": "INVALID_INPUT",
            "message": str(exc),
            "detail": str(exc),
        },
    )


@app.exception_handler(ConflictError)
async def conflict_error_handler(_: Request, exc: ConflictError) -> JSONResponse:
    return JSONResponse(status_code=409, content=conflict_response_body(exc))


@app.exception_handler(LimitReachedError)
async def limit_error_handler(_: Request, exc: LimitReachedError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "ok": False,
            "status": "limit_reached",
            "error": "exhibit_limit_reached",
            "code": "EXHIBIT_LIMIT_REACHED",
            "limit": exc.limit,
            "message": str(exc),
            "detail": str(exc),
        },
    )


# --------------------------------------------------------------------------- #
# 示例
# --------------------------------------------------------------------------- #

_EXHIBIT_EXAMPLES = {
    "青铜鼎(嵌套数组标准写法)": {
        "summary": "标准 3 层嵌套：段 -> 读法 -> 音节",
        "value": DEMO_EXHIBITS[0],
    },
    "冲突录入 E04(qing ding 会漏掉 tong 命中 E01)": {
        "summary": "提交后会返回 409 与冲突音节、两件编号",
        "value": CONFLICT_EXHIBIT,
    },
    "对象写法": {
        "summary": "segments 内可以用 {readings: [{syllables: [...]}]}",
        "value": {
            "id": "E05",
            "name": "铜奔马",
            "segments": [
                {"readings": [{"syllables": ["tong", "ben"]}, {"syllables": ["ma"]}]},
                {"readings": [{"syllables": ["ma"]}]},
            ],
        },
    },
    "紧凑字符串写法": {
        "summary": "每段可写成字符串：空格分隔音节，段内用 / 或 | 分隔多种读法",
        "value": {
            "id": "E06",
            "segments": ["tong ben / tong", "ma"],
        },
    },
    "补测演示·更正 R1(ceng->cheng)": {
        "summary": "更正词典后再 GET /api/regression/orders/1，旧第 2 条失效、最少补 3 条",
        "value": REGRESSION_DEMO_CORRECTION,
    },
}

_QUERY_EXAMPLES = {
    "全称 qing tong ding": {
        "summary": "与 E01 完全一致",
        "value": {"transcription": ["qing", "tong", "ding"]},
    },
    "漏掉 tong -> qing ding": {
        "summary": "漏一个音节，仍命中 E01",
        "value": {"syllables": ["qing", "ding"]},
    },
    "空格字符串写法": {
        "value": {"text": "yu bi"},
    },
    "无匹配": {
        "value": {"transcription": ["wan", "wu"]},
    },
    "批量查询": {
        "value": {
            "queries": [
                ["qing", "tong", "ding"],
                ["qing", "ding"],
                {"text": "jin mian ju"},
                ["no", "such"],
            ]
        },
    },
}

_CORRECTION_EXAMPLES = {
    "两笔互相冲突的更正(最多一笔生效)": {
        "summary": "E02、E03 都改成 hou mu wu ding；第一笔生效，第二笔 409 式失败",
        "value": {"corrections": [CORRECTION_A, CORRECTION_B]},
    },
    "裸数组也可以": {
        "value": [CORRECTION_A, CORRECTION_B],
    },
}

_DICTIONARY_EXAMPLES = {
    "初次批量录入(原子整表)": {
        "value": {"exhibits": DEMO_EXHIBITS},
    },
}

_REGRESSION_ORDER_EXAMPLES = {
    "补测演示·更正前(2条旧用例均有效,最少补2条)": {
        "summary": "先 POST /api/demo/regression-seed，再用本体开单；两层逐段音节",
        "value": {
            "exhibit_id": "R1",
            "title": "编钟读法更正回归",
            "cases": REGRESSION_DEMO_CASES,
        },
    },
    "三层嵌套写法(与展品 segments 同构)": {
        "value": {
            "exhibit_id": "R1",
            "old_cases": [
                [[["zeng"]], [["yue"]], [["zhong"]]],
                [[["ceng"]], [["yin"]], [["nao"]]],
            ],
        },
    },
    "段内多种读法(按搭配笛卡尔覆盖,顺序无关)": {
        "value": {
            "exhibit_id": "R1",
            "cases": [
                [
                    [["zeng"], ["ceng"]],
                    [["yue"]],
                    [["zhong"], ["nao"]],
                ]
            ],
        },
    },
    "带客户端单号 order_id": {
        "value": {
            "order_id": "RG-2026-0001",
            "exhibit_id": "R1",
            "cases": [[["zeng"], ["yue"], ["zhong"]]],
        },
    },
}

_REGRESSION_ANALYZE_EXAMPLES = {
    "直接指定 exhibit_id(查当前词典,不落单)": {
        "value": {
            "exhibit_id": "R1",
            "cases": REGRESSION_DEMO_CASES,
        },
    },
    "内联 segments(无需先录入展品)": {
        "value": {
            "segments": REGRESSION_DEMO_EXHIBIT["segments"],
            "cases": REGRESSION_DEMO_CASES,
        },
    },
}

_REGRESSION_CORRECTION_EXAMPLE = {
    "summary": "补测演示·更正 R1: ceng -> cheng",
    "value": REGRESSION_DEMO_CORRECTION,
}


# --------------------------------------------------------------------------- #
# 基础
# --------------------------------------------------------------------------- #


@app.get("/", tags=["meta"], include_in_schema=False)
def root() -> dict[str, Any]:
    return {
        "service": "pinyin-exhibit-guide",
        "version": __version__,
        "docs": "/docs",
        "openapi": "/openapi.json",
        "endpoints": {
            "seed_demo": "POST /api/demo/seed",
            "list_exhibits": "GET /api/exhibits",
            "create_or_upsert": "POST /api/exhibits",
            "replace_one": "PUT /api/exhibits/{exhibit_id}",
            "query": "POST /api/query",
            "query_get": "GET /api/query?q=qing,ding",
            "verify": "POST /api/verify",
            "corrections": "POST /api/corrections",
            "replace_dictionary": "PUT /api/dictionary",
            "regression_create_order": "POST /api/regression/orders",
            "regression_get_order": "GET /api/regression/orders/{order_id}",
            "regression_analyze": "POST /api/regression/analyze",
            "regression_demo_seed": "POST /api/demo/regression-seed",
            "regression_demo_flow": "POST /api/demo/regression-flow",
        },
    }


@app.get("/health", tags=["meta"])
@app.get("/healthz", tags=["meta"], include_in_schema=False)
def health() -> dict[str, Any]:
    return {"status": "ok", "exhibits": store.count(), "max_exhibits": MAX_EXHIBITS}


# --------------------------------------------------------------------------- #
# 展品录入 / 列表 / 详情 / 删除
# --------------------------------------------------------------------------- #


@app.get("/api/exhibits", tags=["exhibits"])
@app.get("/exhibits", tags=["exhibits"], include_in_schema=False)
def list_exhibits() -> dict[str, Any]:
    items = store.list_exhibits()
    return {
        "ok": True,
        "count": len(items),
        "max_exhibits": MAX_EXHIBITS,
        "exhibits": [e.public_dict() for e in items],
    }


def _parse_items_sequential(raw: Any) -> list[Any]:
    """把批量请求体解析成 ParsedExhibit | InputError 列表。"""
    if isinstance(raw, dict):
        for key in ("exhibits", "items", "corrections", "batch", "data"):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
    if not isinstance(raw, list):
        raise InputError("批量请求需要 exhibits/corrections 数组，或直接提交 JSON 数组")
    entries: list[Any] = []
    for item in raw:
        try:
            entries.append(parse_exhibit(item))
        except InputError as exc:
            entries.append(exc)
    return entries


@app.post("/api/exhibits", tags=["exhibits"])
@app.post("/exhibits", tags=["exhibits"], include_in_schema=False)
def create_exhibit(
    raw: Any = Body(..., openapi_examples=_EXHIBIT_EXAMPLES),
) -> Any:
    # 直接提交数组 / {"exhibits": [...]} 时，按顺序逐笔处理（部分成功）
    if isinstance(raw, list) or (
        isinstance(raw, dict)
        and any(isinstance(raw.get(k), list) for k in ("exhibits", "items", "batch"))
        and "segments" not in raw
    ):
        result = store.apply_corrections(_parse_items_sequential(raw))
        return JSONResponse(status_code=200, content=result)

    parsed = parse_exhibit(raw)
    exhibit, created = store.upsert(parsed)
    return {
        "ok": True,
        "status": "created" if created else "updated",
        "created": created,
        "exhibit": exhibit.public_dict(),
    }


@app.get("/api/exhibits/{exhibit_id}", tags=["exhibits"])
@app.get("/exhibits/{exhibit_id}", tags=["exhibits"], include_in_schema=False)
def get_exhibit(exhibit_id: str) -> Any:
    exhibit = store.resolve(coerce_path_id(exhibit_id))
    if exhibit is None:
        return JSONResponse(
            status_code=404,
            content={"ok": False, "error": "not_found", "message": f"找不到展品 {exhibit_id}"},
        )
    return {"ok": True, "exhibit": exhibit.public_dict()}


def _upsert_by_path(exhibit_id: str, raw: Any) -> dict[str, Any]:
    path_raw_id = coerce_path_id(exhibit_id)
    parsed = parse_exhibit(raw, fallback_id=path_raw_id)
    # REST 路径上的编号为准（同时保留 "1" -> 1 的数字还原）
    parsed = dataclasses.replace(parsed, raw_id=path_raw_id)
    exhibit, created = store.upsert(parsed)
    return {
        "ok": True,
        "status": "created" if created else "updated",
        "created": created,
        "exhibit": exhibit.public_dict(),
    }


@app.put("/api/exhibits/{exhibit_id}", tags=["exhibits"])
@app.patch("/api/exhibits/{exhibit_id}", tags=["exhibits"])
@app.put("/exhibits/{exhibit_id}", tags=["exhibits"], include_in_schema=False)
@app.patch("/exhibits/{exhibit_id}", tags=["exhibits"], include_in_schema=False)
def upsert_exhibit(
    exhibit_id: str,
    raw: Any = Body(..., openapi_examples=_EXHIBIT_EXAMPLES),
) -> dict[str, Any]:
    return _upsert_by_path(exhibit_id, raw)


@app.delete("/api/exhibits/{exhibit_id}", tags=["exhibits"])
@app.delete("/exhibits/{exhibit_id}", tags=["exhibits"], include_in_schema=False)
def delete_exhibit(exhibit_id: str) -> dict[str, Any]:
    raw_id = coerce_path_id(exhibit_id)
    deleted = store.delete(raw_id)
    return {"ok": True, "deleted": deleted, "exhibit_id": raw_id}


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #


def _single_query_response(value: Any) -> dict[str, Any]:
    tokens = parse_transcription(value)
    result = store.query(tokens)
    result["ok"] = True
    result["transcription"] = list(tokens)
    result["syllables"] = list(tokens)
    result["query"] = list(tokens)
    return result


@app.post("/api/query", tags=["query"])
@app.post("/query", tags=["query"], include_in_schema=False)
@app.post("/api/match", tags=["query"], include_in_schema=False)
@app.post("/match", tags=["query"], include_in_schema=False)
def query(raw: Any = Body(..., openapi_examples=_QUERY_EXAMPLES)) -> dict[str, Any]:
    batch, single = extract_query_payload(raw)
    if batch is not None:
        results: list[dict[str, Any]] = []
        for item in batch:
            try:
                results.append(_single_query_response(query_item_to_raw(item)))
            except InputError as exc:
                results.append(
                    {"ok": False, "matched": False, "error": "validation_error", "message": str(exc)}
                )
        matched_count = sum(1 for r in results if r.get("matched"))
        return {
            "ok": True,
            "batch": True,
            "count": len(results),
            "matched_count": matched_count,
            "results": results,
        }
    return _single_query_response(single)


@app.post("/api/queries", tags=["query"])
def query_batch(raw: Any = Body(..., openapi_examples=_QUERY_EXAMPLES)) -> dict[str, Any]:
    if isinstance(raw, dict) and "queries" in raw:
        raw = raw["queries"]
    return query(raw)  # type: ignore[arg-type]


@app.get("/api/query", tags=["query"])
def query_get(request: Request) -> dict[str, Any]:
    params = request.query_params
    # 支持 ?syllables=qing&syllables=ding 与 ?q=qing,ding / ?q=qing%20ding
    repeated = params.getlist("syllables") or params.getlist("transcription")
    if repeated and len(repeated) > 1:
        value = repeated
    else:
        value = params.get("q") or params.get("syllables") or params.get("transcription")
    if value is None:
        raise InputError("请通过 ?q=qing,ding 或 ?syllables=qing&syllables=ding 提供转写")
    return _single_query_response(value)


@app.get("/api/query/{tail:path}", tags=["query"], include_in_schema=False)
def query_path(tail: str) -> dict[str, Any]:
    return _single_query_response(tail.replace("/", " "))


# --------------------------------------------------------------------------- #
# 核对（只检查不变更）
# --------------------------------------------------------------------------- #


@app.post("/api/verify", tags=["corrections"])
@app.post("/verify", tags=["corrections"], include_in_schema=False)
def verify(raw: Any = Body(..., openapi_examples=_EXHIBIT_EXAMPLES)) -> dict[str, Any]:
    parsed = parse_exhibit(raw)
    conflict = store.dry_run(parsed)
    if conflict is not None:
        return {
            "ok": False,
            "valid": False,
            "status": "conflict",
            **{
                k: v
                for k, v in conflict_response_body(conflict).items()
                if k not in ("ok", "status")
            },
        }
    return {"ok": True, "valid": True, "message": "核对通过：该读法不会与现有展品产生冲突"}


# --------------------------------------------------------------------------- #
# 批量更正
# --------------------------------------------------------------------------- #


@app.post("/api/corrections", tags=["corrections"])
@app.post("/corrections", tags=["corrections"], include_in_schema=False)
@app.post("/api/exhibits/corrections", tags=["corrections"], include_in_schema=False)
def corrections(
    raw: Any = Body(..., openapi_examples=_CORRECTION_EXAMPLES),
) -> dict[str, Any]:
    entries = _parse_items_sequential(raw)
    return store.apply_corrections(entries)


# --------------------------------------------------------------------------- #
# 整表录入 / 替换
# --------------------------------------------------------------------------- #


@app.put("/api/dictionary", tags=["corrections"])
@app.post("/api/dictionary", tags=["corrections"], include_in_schema=False)
def replace_dictionary(raw: Any = Body(..., openapi_examples=_DICTIONARY_EXAMPLES)) -> dict[str, Any]:
    if isinstance(raw, dict) and isinstance(raw.get("exhibits"), list):
        items_raw = raw["exhibits"]
    elif isinstance(raw, list):
        items_raw = raw
    else:
        raise InputError("请求体应为 {'exhibits': [...]} 或展品数组")
    parsed_items = [parse_exhibit(item) for item in items_raw]
    summary = store.replace_all(parsed_items)
    return summary


# --------------------------------------------------------------------------- #
# 补测单：开单 / 查单 / 最少覆盖补测
# --------------------------------------------------------------------------- #


def _exhibit_not_found_response(exhibit_id: Any) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "ok": False,
            "status": "exhibit_not_found",
            "error": "exhibit_not_found",
            "code": "EXHIBIT_NOT_FOUND",
            "exhibit_id": exhibit_id,
            "id": exhibit_id,
            "message": f"词典中暂无展品 {exhibit_id!r}；开单只能选择词典里已有的展品",
        },
    )


def _order_not_found_response(order_id: Any) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "ok": False,
            "status": "order_not_found",
            "error": "order_not_found",
            "code": "ORDER_NOT_FOUND",
            "order_id": order_id,
            "id": order_id,
            "message": f"找不到补测单 {order_id!r}",
        },
    )


def _order_report_by_id(raw_order_id: Any) -> Any:
    order = order_store.get(raw_order_id)
    if order is None and str(raw_order_id).lower() in ("latest", "last", "recent", "newest"):
        all_orders = order_store.list_orders()
        order = all_orders[-1] if all_orders else None
    if order is None:
        return _order_not_found_response(raw_order_id)
    exhibit = store.resolve(order.exhibit_id)
    return build_order_report(order, exhibit)


def _create_regression_order(
    raw: Any,
    *,
    query_exhibit_id: Any = None,
    path_exhibit_id: Any = None,
) -> Any:
    exhibit_id, raw_cases, client_order_id, title, note = extract_order_payload(raw)
    if path_exhibit_id is not None:
        exhibit_id = path_exhibit_id
    elif exhibit_id is None and query_exhibit_id is not None:
        exhibit_id = query_exhibit_id
    if exhibit_id is None:
        raise InputError(
            "开单必须通过 exhibit_id（或路径编号 / ?exhibit_id=）选择一件词典中的展品"
        )

    exhibit = store.resolve(exhibit_id)
    if exhibit is None:
        return _exhibit_not_found_response(exhibit_id)

    order = order_store.create(
        exhibit_id=exhibit.raw_id,
        raw_cases=raw_cases,
        raw_order_id=client_order_id,
        title=title,
        note=note,
        readings_snapshot=exhibit.public_dict()["segments"],
    )
    report = build_order_report(order, exhibit)
    report["created"] = True
    report["create_status"] = "created"
    return report


@app.post("/api/regression/orders", tags=["regression"])
def create_regression_order(
    raw: Any = Body(..., openapi_examples=_REGRESSION_ORDER_EXAMPLES),
    exhibit_id: str | None = Query(default=None),
) -> Any:
    """开单：选择词典展品 + 登记至多 64 条旧用例；响应即首次核算报告。"""
    query_id = coerce_path_id(exhibit_id) if exhibit_id is not None else None
    return _create_regression_order(raw, query_exhibit_id=query_id)


@app.get("/api/regression/orders", tags=["regression"])
def list_regression_orders(exhibit_id: str | None = Query(default=None)) -> dict[str, Any]:
    items = order_store.list_orders()
    if exhibit_id is not None:
        key = id_to_key(coerce_path_id(exhibit_id))
        items = [o for o in items if o.exhibit_key == key]
    reports = [build_order_report(o, store.resolve(o.exhibit_id)) for o in items]
    return {
        "ok": True,
        "count": len(reports),
        "total": len(reports),
        "orders": reports,
        "items": reports,
        "reports": reports,
    }


@app.get("/api/regression/orders/{order_id}", tags=["regression"])
def get_regression_order(order_id: str) -> Any:
    """查单：按查单当时已生效的读法核算；展品删除时提示暂无读法但保留用例。"""
    return _order_report_by_id(coerce_path_id(order_id))


@app.post("/api/exhibits/{exhibit_id}/orders", tags=["regression"])
def create_exhibit_regression_order(
    exhibit_id: str,
    raw: Any = Body(..., openapi_examples=_REGRESSION_ORDER_EXAMPLES),
) -> Any:
    return _create_regression_order(raw, path_exhibit_id=coerce_path_id(exhibit_id))


@app.post("/api/regression/analyze", tags=["regression"])
def analyze_regression(
    raw: Any = Body(..., openapi_examples=_REGRESSION_ANALYZE_EXAMPLES),
) -> Any:
    """不落单的一次性核算：exhibit_id 取当前词典，或直接给内联 segments。"""
    if not isinstance(raw, dict):
        raise InputError("核算请求必须是 JSON 对象")

    has_inline_segments = any(
        key in raw and raw[key] is not None
        for key in ("segments", "parts", "sections", "groups", "readings")
    )
    _exhibit_id, raw_cases, _oid, _title, _note = extract_order_payload(raw)

    if has_inline_segments:
        segments_raw, reading_style = extract_segments_raw(raw)
        segments = parse_segments(segments_raw, reading_key_style=reading_style)
        core = evaluate_cases(segments, raw_cases)
        return {"ok": True, "inline": True, "exhibit_id": _exhibit_id, **core}

    if _exhibit_id is None:
        raise InputError("analyze 需要 exhibit_id（当前词典）或内联 segments 读法")
    exhibit = store.resolve(_exhibit_id)
    if exhibit is None:
        return _exhibit_not_found_response(_exhibit_id)
    core = evaluate_cases(exhibit.segments, raw_cases)
    return {
        "ok": True,
        "inline": False,
        "exhibit_id": exhibit.raw_id,
        "exhibit": exhibit.public_dict(),
        **core,
    }


@app.post("/api/regression/query", tags=["regression"])
def query_regression_order_by_body(
    raw: Any = Body(..., examples={"按 order_id 查单": {"value": {"order_id": 1}}}),
) -> Any:
    order_id = extract_order_id_from_body(raw)
    if order_id is None and isinstance(raw, dict):
        wrapper = raw.get("order")
        if isinstance(wrapper, (str, int)) and not isinstance(wrapper, bool):
            order_id = coerce_path_id(str(wrapper))
        elif isinstance(wrapper, dict):
            order_id = extract_order_id_from_body(wrapper)
    if order_id is None:
        raise InputError("请在请求体中提供 order_id / id")
    return _order_report_by_id(order_id)


# 通用别名 GET 处理器：路径参数名可能是 order_id / id / ticket_id 等
def _get_order_generic(request: Request) -> Any:
    params = request.path_params
    order_id: Any = None
    for key in ("order_id", "id", "ticket_id", "sheet_id", "task_id", "plan_id"):
        if params.get(key) is not None:
            order_id = params[key]
            break
    if order_id is None:
        order_id = request.query_params.get("order_id") or request.query_params.get("id")
    if order_id is None:
        return _order_not_found_response("?")
    return _order_report_by_id(coerce_path_id(str(order_id)))


# 集合级别名（POST 开单 / GET 列表）
for _collection_path in (
    "/api/orders",
    "/orders",
    "/api/regression-orders",
    "/api/regression_orders",
    "/api/regression/order",
    "/api/order",
    "/api/tickets",
    "/api/regression/tickets",
    "/api/sheets",
    "/api/regression/sheets",
    "/api/test-plans",
    "/api/regression/test-plans",
    "/api/regression/tasks",
    "/api/regression/cases",
    "/api/regression-cases",
    "/api/regression_cases",
    "/api/coverage/orders",
    "/api/supplement/orders",
    "/api/test/orders",
    "/api/regression-test/orders",
    "/api/regression-tests",
    "/api/regression-tasks",
    "/api/regression-tickets",
    "/api/regression-sheets",
    "/api/test-reports",
    "/api/regression/reports",
):
    app.add_api_route(
        _collection_path,
        create_regression_order,
        methods=["POST"],
        tags=["regression"],
        include_in_schema=False,
    )
    app.add_api_route(
        _collection_path,
        list_regression_orders,
        methods=["GET"],
        tags=["regression"],
        include_in_schema=False,
    )

# 单据级别名（GET 查单 + 常见报告后缀）
for _item_path in (
    "/api/orders/{order_id}",
    "/api/orders/{id}",
    "/orders/{order_id}",
    "/orders/{id}",
    "/api/regression-orders/{order_id}",
    "/api/regression-orders/{id}",
    "/api/regression_orders/{order_id}",
    "/api/regression_orders/{id}",
    "/api/regression/order/{order_id}",
    "/api/regression/order/{id}",
    "/api/order/{order_id}",
    "/api/order/{id}",
    "/api/tickets/{order_id}",
    "/api/tickets/{id}",
    "/api/regression/tickets/{order_id}",
    "/api/sheets/{order_id}",
    "/api/sheets/{id}",
    "/api/test-plans/{order_id}",
    "/api/regression/tasks/{order_id}",
    "/api/regression-tasks/{order_id}",
    "/api/regression-tickets/{order_id}",
    "/api/regression-sheets/{order_id}",
    "/api/test-reports/{order_id}",
    "/api/regression/reports/{order_id}",
    "/api/regression/orders/{id}",
    "/api/regression/cases/{order_id}",
    "/api/regression-cases/{order_id}",
    "/api/regression_cases/{order_id}",
    "/api/regression/orders/{order_id}/report",
    "/api/regression/orders/{order_id}/result",
    "/api/regression/orders/{order_id}/supplement",
    "/api/orders/{order_id}/report",
    "/api/orders/{order_id}/result",
    "/api/orders/{order_id}/supplement",
):
    app.add_api_route(
        _item_path,
        _get_order_generic,
        methods=["GET"],
        tags=["regression"],
        include_in_schema=False,
    )

# POST 查单别名
for _query_path in (
    "/api/orders/query",
    "/api/orders/get",
    "/api/order/query",
    "/api/regression/orders/query",
    "/api/regression/orders/get",
    "/api/regression/query-order",
    "/api/query-order",
):
    app.add_api_route(
        _query_path,
        query_regression_order_by_body,
        methods=["POST"],
        tags=["regression"],
        include_in_schema=False,
    )

# 展品嵌套开单别名
for _nested_path in (
    "/api/exhibits/{exhibit_id}/regression-orders",
    "/api/exhibits/{exhibit_id}/regression-cases",
    "/api/exhibits/{exhibit_id}/regression",
    "/api/exhibits/{exhibit_id}/coverage",
    "/api/exhibits/{exhibit_id}/test-orders",
):
    app.add_api_route(
        _nested_path,
        create_exhibit_regression_order,
        methods=["POST"],
        tags=["regression"],
        include_in_schema=False,
    )

# 一次性核算别名
for _analyze_path in (
    "/api/regression/plan",
    "/api/regression/supplement",
    "/api/regression/coverage",
    "/api/coverage",
    "/api/coverage/analyze",
    "/api/supplement-cases",
    "/api/regression/solve",
    "/api/regression/generate",
    "/api/regression/minimum",
    "/api/regression/supplement-cases",
    "/api/regression/evaluate",
):
    app.add_api_route(
        _analyze_path,
        analyze_regression,
        methods=["POST"],
        tags=["regression"],
        include_in_schema=False,
    )


# --------------------------------------------------------------------------- #
# 演示数据 / 管理
# --------------------------------------------------------------------------- #


@app.post("/api/demo/seed", tags=["demo"])
def seed_demo() -> dict[str, Any]:
    store.clear()
    seeded = []
    for payload in DEMO_EXHIBITS:
        parsed = parse_exhibit(payload)
        exhibit, _ = store.upsert(parsed)
        seeded.append(exhibit.public_dict())
    return {
        "ok": True,
        "message": "已载入演示数据。接下来可查询 qing tong ding / qing ding，并尝试冲突录入与更正。",
        "count": len(seeded),
        "exhibits": seeded,
        "try": {
            "query_exact": {"method": "POST", "path": "/api/query", "body": _QUERY_EXAMPLES["全称 qing tong ding"]["value"]},
            "query_omission": {"method": "POST", "path": "/api/query", "body": _QUERY_EXAMPLES["漏掉 tong -> qing ding"]["value"]},
            "conflict_create": {"method": "POST", "path": "/api/exhibits", "body": CONFLICT_EXHIBIT},
            "conflicting_corrections": {"method": "POST", "path": "/api/corrections", "body": {"corrections": [CORRECTION_A, CORRECTION_B]}},
        },
    }


@app.post("/api/admin/clear", tags=["demo"], include_in_schema=False)
def admin_clear() -> dict[str, Any]:
    store.clear()
    return {"ok": True, "count": 0}


def _seed_regression_demo_state() -> tuple[Any, Any, dict[str, Any]]:
    """清空并装入 R1 + 演示单，返回 (exhibit, order, before_report)。"""
    store.clear()  # 同时经 hook 清空 order_store
    parsed = parse_exhibit(REGRESSION_DEMO_EXHIBIT)
    exhibit, _ = store.upsert(parsed)
    order = order_store.create(
        exhibit_id=exhibit.raw_id,
        raw_cases=list(REGRESSION_DEMO_CASES),
        readings_snapshot=exhibit.public_dict()["segments"],
    )
    before = build_order_report(order, exhibit)
    return exhibit, order, before


@app.post("/api/demo/regression-seed", tags=["demo", "regression"])
def seed_regression_demo() -> dict[str, Any]:
    """一键准备“更正前”补测演示：R1 + 2 条旧用例，返回单号与更正前清单。"""
    exhibit, order, before = _seed_regression_demo_state()
    return {
        "ok": True,
        "message": (
            "已准备补测演示：R1 有 3 段各 2 种读法，登记了 2 条旧用例，"
            "二者均有效，最少补测 2 条。接着执行 PUT /api/exhibits/R1 的"
            "“补测演示·更正 ceng→cheng”，再 GET /api/regression/orders/1 "
            "即可看到更正后第 2 条失效、最少补 3 条。"
        ),
        "order_id": order.raw_id,
        "id": order.raw_id,
        "exhibit_id": exhibit.raw_id,
        "exhibit": exhibit.public_dict(),
        "before": before,
        "report": before,
        "correction_request": {
            "method": "PUT",
            "path": "/api/exhibits/R1",
            "body": REGRESSION_DEMO_CORRECTION,
        },
        "query_after": {"method": "GET", "path": f"/api/regression/orders/{order.raw_id}"},
    }


@app.post("/api/demo/regression-flow", tags=["demo", "regression"])
def regression_demo_flow() -> dict[str, Any]:
    """一次跑完“更正前清单 → 更正词典 → 更正后清单”，响应同时含前后两份报告。"""
    _exhibit, order, before = _seed_regression_demo_state()
    corrected_parsed = parse_exhibit(REGRESSION_DEMO_CORRECTION)
    updated, _ = store.upsert(corrected_parsed)
    after = build_order_report(order, updated)
    return {
        "ok": True,
        "message": "已先开单核算更正前清单，再应用 R1 的 ceng→cheng 更正并重新查单。",
        "order_id": order.raw_id,
        "id": order.raw_id,
        "correction": REGRESSION_DEMO_CORRECTION,
        "before": before,
        "after": after,
        "before_min_count": before["min_count"],
        "after_min_count": after["min_count"],
        "after_invalid_indices": after["invalid_indices"],
        "after_invalid_cases": after["invalid_cases"],
    }


# --------------------------------------------------------------------------- #
# 额外的路径别名（隐藏于 /docs，兼容不同调用习惯）
# --------------------------------------------------------------------------- #

for _alias_path, _endpoint, _methods in (
    ("/api/correct", corrections, ["POST"]),
    ("/correct", corrections, ["POST"]),
    ("/api/exhibits/correct", corrections, ["POST"]),
    ("/api/match/batch", query_batch, ["POST"]),
    ("/api/search", query, ["POST"]),
    ("/search", query, ["POST"]),
    ("/api/exhibits/match", query, ["POST"]),
):
    app.add_api_route(
        _alias_path,
        _endpoint,
        methods=_methods,
        include_in_schema=False,
        tags=["corrections"] if "correct" in _alias_path else ["query"],
    )

# POST /api/exhibits/{id} 也允许“按编号替换”。
# 必须在 /api/exhibits/corrections、/api/exhibits/match 等静态子路径之后注册，
# 否则参数路由会抢先匹配这些固定路径。
app.add_api_route(
    "/api/exhibits/{exhibit_id}",
    upsert_exhibit,
    methods=["POST"],
    tags=["exhibits"],
    include_in_schema=False,
)
app.add_api_route(
    "/exhibits/{exhibit_id}",
    upsert_exhibit,
    methods=["POST"],
    tags=["exhibits"],
    include_in_schema=False,
)


# --------------------------------------------------------------------------- #
# OpenAPI 微调：多示例时预填第一个，Swagger Try-it-out 打开即有请求体
# --------------------------------------------------------------------------- #


def _custom_openapi() -> dict[str, Any]:
    if app.openapi_schema is not None:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        tags=app.openapi_tags,
        routes=app.routes,
    )
    for path_item in schema.get("paths", {}).values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            request_body = operation.get("requestBody")
            if not request_body:
                continue
            media = request_body.get("content", {}).get("application/json")
            if not media:
                continue
            examples = media.get("examples")
            if examples:
                first = next(iter(examples.values()))
                if isinstance(first, dict) and "value" in first:
                    # OpenAPI 中 media 的 example 与 examples 互斥，
                    # 因此把首个示例值放到 schema.default 作为 Try-it-out 预填兜底。
                    media_schema = media.setdefault("schema", {})
                    if isinstance(media_schema, dict):
                        media_schema.setdefault("default", first["value"])
    app.openapi_schema = schema
    return schema


app.openapi = _custom_openapi  # type: ignore[method-assign]
