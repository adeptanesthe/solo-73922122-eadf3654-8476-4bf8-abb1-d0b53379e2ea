"""Store 不变量、并发与 FastAPI 接口的端到端测试。"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.automaton import find_conflict_witness
from app.main import app, store
from app.parsing import InputError, parse_exhibit
from app.store import DictionaryStore

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_store():
    store.clear()
    yield
    store.clear()


def ex(id_, segments):
    return parse_exhibit({"id": id_, "segments": segments})


# --------------------------------------------------------------------------- #
# Store 级
# --------------------------------------------------------------------------- #


def test_upsert_query_and_replacement_excludes_self():
    s = DictionaryStore()
    s.upsert(ex("A", [[["qing", "tong"]], [["ding"]]]))
    assert s.query(("qing", "tong", "ding"))["exhibit_id"] == "A"
    assert s.query(("qing", "ding"))["match_type"] == "one_syllable_omitted"

    # 同编号替换成全新读法应当允许（旧读法不参与冲突核对）
    exhibit, created = s.upsert(ex("A", [[["hou", "mu"]]]))
    assert created is False
    assert s.query(("qing", "ding"))["matched"] is False
    assert s.query(("hou", "mu"))["exhibit_id"] == "A"


def test_conflict_returns_witness_and_two_ids():
    s = DictionaryStore()
    s.upsert(ex("E01", [[["qing", "tong"]], [["ding"]]]))
    with pytest.raises(Exception) as ei:
        s.upsert(ex("E04", [[["qing", "ding"]]]))
    err = ei.value
    assert tuple(err.transcription) == ("qing", "ding")
    assert {str(err.id_a), str(err.id_b)} == {"E04", "E01"}
    # 失败后词典仍只有 E01
    assert s.count() == 1


def test_pairwise_invariant_under_concurrent_writes():
    s = DictionaryStore()
    barrier = threading.Barrier(8)
    errors = []

    def worker(i):
        barrier.wait()
        try:
            # 所有线程都尝试写入同一个冲突读法 hou mu wu ding，编号不同
            s.upsert(ex(f"C{i}", [[["hou", "mu", "wu", "ding"]]]))
        except Exception as exc:  # ConflictError
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(8)))

    assert s.count() == 1  # 恰好一笔生效
    assert len(errors) == 7
    # 全词典两两无冲突
    items = s.list_exhibits()
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            assert find_conflict_witness(items[i].graph, items[j].graph) is None


def test_max_40_exhibits():
    s = DictionaryStore(max_exhibits=40)
    for i in range(40):
        # 每件使用互不共享的音节，避免漏音节后产生跨展品碰撞
        s.upsert(ex(i, [[[f"x{i}a", f"x{i}b"]]]))
    assert s.count() == 40
    with pytest.raises(Exception):
        s.upsert(ex(41, [[["new", "one"]]]))
    # 替换已有编号不受上限影响
    s.upsert(ex(0, [[["x0a", "renewed"]]]))
    assert s.count() == 40


def test_batch_two_mutually_conflicting_corrections_max_one_effective():
    s = DictionaryStore()
    s.upsert(ex("E02", [[["yu"]], [["bi"]]]))
    s.upsert(ex("E03", [[["jin"]], [["mian"]], [["ju"]]]))

    a = ex("E02", [[["hou", "mu", "wu", "ding"]]])
    b = ex("E03", [[["hou", "mu", "wu", "ding"]]])
    result = s.apply_corrections([a, b])

    assert result["applied_count"] == 1
    assert result["failed_count"] == 1
    assert result["results"][0]["ok"] is True
    assert result["results"][1]["status"] == "conflict"
    assert result["results"][1]["exhibit_ids"] == ["E03", "E02"]
    # 词典里 E02 已更新，E03 仍是旧读法
    assert s.query(("hou", "mu", "wu", "ding"))["exhibit_id"] == "E02"
    assert s.query(("jin", "mian", "ju"))["exhibit_id"] == "E03"


# --------------------------------------------------------------------------- #
# 输入边界
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "segments",
    [
        [],  # 0 段
        [[["a"]] for _ in range(13)],  # 13 段
        [[]],  # 段内 0 读法
        [[["a"] for _ in range(5)]],  # 5 种读法
        [[[]]],  # 空读法
        [[["a", "b", "c", "d", "e"]]],  # 5 音节
    ],
)
def test_constraint_boundaries_rejected(segments):
    with pytest.raises(InputError):
        parse_exhibit({"id": "X", "segments": segments})


def test_valid_boundaries_accepted():
    parse_exhibit({"id": "A", "segments": [[["a"]]]})  # 1/1/1
    parse_exhibit({"id": "B", "segments": [[["a", "b", "c", "d"]]]})  # 4 音节
    parse_exhibit({"id": "C", "segments": [[["a"] for _ in range(4)]]})  # 4 读法
    parse_exhibit({"id": "D", "segments": [[["a"]] for _ in range(12)]})  # 12 段


# --------------------------------------------------------------------------- #
# HTTP API
# --------------------------------------------------------------------------- #


def test_docs_and_openapi_available():
    r = client.get("/docs")
    assert r.status_code == 200
    assert "swagger" in r.text.lower()
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert "/api/query" in r.json()["paths"]


def test_full_demo_flow_over_http():
    # 0. 初始为空
    assert client.get("/api/exhibits").json()["count"] == 0

    # 1. 录入 E01
    payload = {"id": "E01", "name": "青铜鼎", "segments": [[["qing", "tong"]], [["ding"]]]}
    r = client.post("/api/exhibits", json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "created"
    # 公开结构必须保持 段->读法->音节 三层，音节不能被拆成字符
    assert r.json()["exhibit"]["segments"] == [[["qing", "tong"]], [["ding"]]]
    assert r.json()["exhibit"]["stats"]["theoretical_full_readings"] == 1

    # 2. 全称查询
    r = client.post("/api/query", json={"transcription": ["qing", "tong", "ding"]})
    body = r.json()
    assert body["matched"] is True
    assert body["exhibit_id"] == "E01"
    assert body["match_type"] == "exact"

    # 3. 漏音节查询
    r = client.post("/api/query", json={"syllables": ["qing", "ding"]})
    body = r.json()
    assert body["exhibit_id"] == "E01"
    assert body["match_type"] == "one_syllable_omitted"

    # GET 查询的各种写法
    assert client.get("/api/query?q=qing,ding").json()["exhibit_id"] == "E01"
    assert client.get("/api/query?q=qing%20tong%20ding").json()["match_type"] == "exact"
    assert (
        client.get("/api/query", params=[("syllables", "qing"), ("syllables", "ding")]).json()[
            "exhibit_id"
        ]
        == "E01"
    )
    assert client.post("/query", json={"text": "qing ding"}).json()["exhibit_id"] == "E01"

    # 4. 冲突录入 -> 409 且返回音节与两件编号
    conflict_payload = {"id": "E04", "segments": [[["qing", "ding"]]]}
    r = client.post("/api/exhibits", json=conflict_payload)
    assert r.status_code == 409
    body = r.json()
    assert body["transcription"] == ["qing", "ding"]
    assert set(map(str, body["exhibit_ids"])) == {"E04", "E01"}
    assert body["exhibit_ids"] == body["ids"]
    # 失败不变更：E04 不存在，E01 仍在
    assert client.get("/api/exhibits/E04").status_code == 404
    assert client.get("/api/exhibits/E01").status_code == 200

    # 5. 无匹配
    body = client.post("/api/query", json={"transcription": ["wan", "wu"]}).json()
    assert body["matched"] is False
    assert body["exhibit_id"] is None


def test_put_path_and_numeric_id_fidelity():
    r = client.put("/api/exhibits/7", json={"segments": [[["shu", "zi"]]]})
    assert r.status_code == 200
    body = r.json()
    # 路径里的纯数字编号还原为整数，方便与 JSON 数字编号的测试对齐
    assert body["exhibit"]["id"] == 7
    r = client.post("/api/query", json={"syllables": ["shu", "zi"]})
    assert r.json()["exhibit_id"] == 7

    # "07" 保留为字符串
    client.put("/api/exhibits/07", json={"segments": [[["ling"]]]})
    assert client.get("/api/exhibits/07").json()["exhibit"]["id"] == "07"


def test_batch_corrections_endpoint():
    client.post("/api/demo/seed")
    r = client.post(
        "/api/corrections",
        json={
            "corrections": [
                {"id": "E02", "segments": [[["hou", "mu", "wu", "ding"]]]},
                {"id": "E03", "segments": [[["hou", "mu", "wu", "ding"]]]},
            ]
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["applied_count"] == 1
    assert body["results"][1]["status"] == "conflict"
    assert body["results"][1]["transcription"] == ["hou", "mu", "wu", "ding"]

    # 裸数组形式
    r = client.post(
        "/api/corrections",
        json=[{"id": "E03", "segments": [[["cai", "tao"]]]}],
    )
    assert r.json()["applied_count"] == 1


def test_verify_dry_run_does_not_mutate():
    client.post("/api/demo/seed")
    r = client.post("/api/verify", json={"id": "X", "segments": [[["qing", "ding"]]]})
    assert r.status_code == 200
    assert r.json()["valid"] is False
    assert r.json()["exhibit_ids"] == ["X", "E01"]
    assert client.get("/api/exhibits/X").status_code == 404


def test_dictionary_atomic_replace_rejects_conflict_keep_old():
    client.post("/api/demo/seed")
    before = client.get("/api/exhibits").json()["count"]
    r = client.put(
        "/api/dictionary",
        json={
            "exhibits": [
                {"id": "N1", "segments": [[["a", "b"]]]},
                {"id": "N2", "segments": [[["a", "b"]]]},
            ]
        },
    )
    assert r.status_code == 409
    assert r.json()["transcription"] == ["a", "b"]
    # 整表拒绝，旧词典还在
    assert client.get("/api/exhibits").json()["count"] == before


def test_batch_query_and_empty_transcription_rejected():
    client.post("/api/demo/seed")
    r = client.post(
        "/api/query",
        json={
            "queries": [
                ["yu", "bi"],
                {"text": "jin mian ju"},
                ["missing"],
            ]
        },
    )
    body = r.json()
    assert body["count"] == 3
    assert body["results"][0]["exhibit_id"] == "E02"
    assert body["results"][1]["exhibit_id"] == "E03"
    assert body["results"][2]["matched"] is False

    r = client.post("/api/query", json={"transcription": []})
    assert r.status_code == 422
    r = client.get("/api/query")
    assert r.status_code == 422


def test_post_to_exhibit_id_path_upserts_and_static_subpaths_win():
    # POST /api/exhibits/{id} 也应能按路径编号录入/替换（不应 405）
    r = client.post("/api/exhibits/P9", json={"segments": [[["p", "o", "s", "t"]]]})
    assert r.status_code == 200, r.text
    assert r.json()["exhibit"]["id"] == "P9"
    assert client.post("/api/query", json={"syllables": ["p", "o", "s", "t"]}).json()[
        "exhibit_id"
    ] == "P9"

    # 静态子路径 corrections 不能被 {exhibit_id} 参数路由吞掉
    r = client.post(
        "/api/exhibits/corrections",
        json={"corrections": [{"id": "P9", "segments": [[["renewed"]]]}]},
    )
    assert r.status_code == 200
    assert r.json()["applied_count"] == 1
    assert client.post("/api/query", json={"syllables": ["renewed"]}).json()["exhibit_id"] == "P9"

    # /api/exhibits/match 别名同样不能被吞
    r = client.post("/api/exhibits/match", json={"syllables": ["renewed"]})
    assert r.status_code == 200
    assert r.json()["exhibit_id"] == "P9"


def test_lenient_input_shapes():
    # 对象式段/读法
    r = client.post(
        "/api/exhibits",
        json={
            "id": "L1",
            "segments": [
                {"readings": [{"syllables": ["tong", "ben"]}, "tong"]},
                "ma",
            ],
        },
    )
    assert r.status_code == 200, r.text
    assert client.post("/api/query", json={"text": "tong ben ma"}).json()["exhibit_id"] == "L1"
    assert client.post("/api/query", json={"text": "tong ma"}).json()["exhibit_id"] == "L1"

    # 顶层 readings 二维 -> 单段多变体
    r = client.post(
        "/api/exhibits",
        json={"id": "L2", "readings": [["hua", "niao"], ["yu", "chong"]]},
    )
    assert r.status_code == 200, r.text
    assert client.post("/api/query", json={"syllables": ["hua", "niao"]}).json()["exhibit_id"] == "L2"


def test_scalar_segment_string_readings_heuristic():
    # 列表中含 "qing tong" 短语串 -> 每个字符串是一种读法
    p = parse_exhibit({"id": "H", "segments": [["qing tong", "qing"], ["ding"]]})
    assert p.segments[0] == (("qing", "tong"), ("qing",))
    assert p.segments[1] == (("ding",),)

    # 全单词标量 -> 整个列表是一种读法的若干音节
    p2 = parse_exhibit({"id": "H2", "segments": [["qing", "tong"], ["ding"]]})
    assert p2.segments[0] == (("qing", "tong"),)
    assert p2.segments[1] == (("ding",),)
