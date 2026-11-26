"""FastAPI 入口：展品读法录入、转写查询、冲突核对与批量更正。

启动：
    uvicorn app.main:app --host 0.0.0.0 --port 8000
然后打开 http://localhost:8000/docs ，页面顶部的描述里有按序演示脚本。
"""

from __future__ import annotations

import dataclasses
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import __version__
from .demo import CONFLICT_EXHIBIT, CORRECTION_A, CORRECTION_B, DEMO_EXHIBITS
from .parsing import (
    MAX_EXHIBITS,
    InputError,
    coerce_path_id,
    extract_query_payload,
    parse_exhibit,
    parse_transcription,
    query_item_to_raw,
)
from .store import ConflictError, DictionaryStore, LimitReachedError, conflict_response_body

store = DictionaryStore(max_exhibits=MAX_EXHIBITS)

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
"""

TAGS_METADATA = [
    {"name": "exhibits", "description": "展品读法的录入、替换、查询与删除"},
    {"name": "query", "description": "用拼音音节串查询命中的展品"},
    {"name": "corrections", "description": "核对与批量更正"},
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
