"""补测单：旧用例核对 + 最少相邻搭配覆盖的端到端与算法测试。"""

from __future__ import annotations

import itertools
import random

import pytest
from fastapi.testclient import TestClient

from app.coverage import distinct_levels, evaluate_cases, minimum_cover_paths
from app.main import app, order_store, store

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset():
    store.clear()  # hook 会同时 order_store.clear()
    order_store.clear()
    yield
    store.clear()
    order_store.clear()


R1_SEGMENTS = [
    [["zeng"], ["ceng"]],
    [["yue"], ["yin"]],
    [["zhong"], ["nao"]],
]
CASES = [
    [["zeng"], ["yue"], ["zhong"]],
    [["ceng"], ["yin"], ["nao"]],
]
CORRECTED = [
    [["zeng"], ["cheng"]],
    [["yue"], ["yin"]],
    [["zhong"], ["nao"]],
]


def _seed_r1():
    r = client.post("/api/exhibits", json={"id": "R1", "segments": R1_SEGMENTS})
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------- #
# 纯算法
# --------------------------------------------------------------------------- #


def test_worked_example_before_and_after_correction():
    before = evaluate_cases(
        tuple(tuple(tuple(r) for r in seg) for seg in R1_SEGMENTS), CASES
    )
    assert before["invalid_indices"] == []
    assert before["valid_count"] == 2
    assert before["min_count"] == 2
    covered_pairs = set()
    maps = [{"zeng": 0, "ceng": 1}, {"yue": 0, "yin": 1}, {"zhong": 0, "nao": 1}]
    for case in before["supplement_cases"]:
        ids = [maps[i][seg[0]] for i, seg in enumerate(case)]
        for i in range(2):
            covered_pairs.add((i, ids[i], ids[i + 1]))
    # 两条补测正好补上其余 4 个缺失搭配
    assert covered_pairs == {(0, 0, 1), (0, 1, 0), (1, 0, 1), (1, 1, 0)}

    after = evaluate_cases(
        tuple(tuple(tuple(r) for r in seg) for seg in CORRECTED), CASES
    )
    assert after["invalid_indices"] == [1]
    assert after["invalid_cases"] == [2]  # 1 基序号
    assert after["min_count"] == 3


def test_single_segment_covers_each_reading_once():
    segments = ((("a",), ("b",), ("c",)),)
    rep = evaluate_cases(segments, [[["a"]]])
    assert rep["min_count"] == 2
    rendered = [" ".join(c[0]) for c in rep["supplement_cases"]]
    assert rendered == ["b", "c"] or set(rendered) == {"b", "c"}


def test_identical_syllable_readings_dedup_as_one():
    # 同段两个读法音节序列完全相同 -> 只算一种；一条用例即全覆盖
    segments = ((("a", "b"), ("a", "b")), ("c",))
    levels = distinct_levels(segments)
    assert levels[0] == [("a", "b")]
    rep = evaluate_cases(segments, [[["a", "b"], ["c"]]])
    assert rep["min_count"] == 0
    assert rep["coverage"]["total_combinations"] == 1


def test_reading_order_swap_within_segment_does_not_matter():
    segments = ((("a",), ("b",)), (("c",), ("d",)))
    # 多读法用例，两种读法顺序对调，核对与覆盖应完全一致
    case_ab = [[["a"], ["b"]], [["c"]]]
    case_ba = [[["b"], ["a"]], [["c"]]]
    r1 = evaluate_cases(segments, [case_ab])
    r2 = evaluate_cases(segments, [case_ba])
    assert r1["valid_indices"] == [0]
    assert r2["valid_indices"] == [0]
    assert r1["min_count"] == r2["min_count"]
    assert r1["coverage"]["covered_combinations"] == r2["coverage"]["covered_combinations"] == 2


def test_flat_syllable_string_aligns_to_segments():
    # 一维音节串（无显式段边界）按当前读法精确对齐：
    # R1 全单音节段 -> zeng/yue/zhong 应判有效
    segs = tuple(tuple(tuple(r) for r in seg) for seg in R1_SEGMENTS)
    rep = evaluate_cases(segs, [["zeng", "yue", "zhong"], "ceng yin nao"])
    assert rep["valid_indices"] == [0, 1]
    assert rep["min_count"] == 2
    # 多音节读法也能对齐
    segs2 = ((("qing", "tong"), ("qing",)), (("ding",),))
    rep2 = evaluate_cases(segs2, [["qing", "tong", "ding"], "qing ding"])
    assert rep2["valid_indices"] == [0, 1]
    assert rep2["min_count"] == 0


def test_explicit_wrong_segment_boundaries_not_rescued():
    # 显式 2 段对 3 段展品：即使拍平后音节恰好能对齐，仍按段数不符判失效
    segs = tuple(tuple(tuple(r) for r in seg) for seg in R1_SEGMENTS)
    rep = evaluate_cases(segs, [[["zeng", "yue"], ["zhong"]]])
    assert rep["invalid_indices"] == [0]


def test_segment_count_mismatch_and_unknown_reading_invalid():
    segments = ((("a",), ("b",)), (("c",),))
    rep = evaluate_cases(
        segments,
        [
            [["a"]],  # 只有 1 段
            [["a"], ["x"]],  # 第二段读法不存在
            [["a"], ["c"]],  # 正确
            "not-a-case",
        ],
    )
    assert rep["valid_indices"] == [2]
    assert rep["invalid_indices"] == [0, 1, 3]
    assert rep["invalid_cases"] == [1, 2, 4]


def test_concentration_trap_true_minimum_is_four():
    # 两个必选入边都聚在 b0、两个必选出边都从 b1 出发：
    # 2 条路径无法同时满足，真正最少是 4。
    levels = [[("a0",), ("a1",)], [("b0",), ("b1",)], [("c0",), ("c1",)]]
    required = [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 1, 1)]
    paths = minimum_cover_paths(levels, required)
    assert len(paths) == 4
    covered = {(i, p[i], p[i + 1]) for p in paths for i in range(2)}
    assert set(required) <= covered


def test_solver_matches_exact_oracle_small_random():
    rng = random.Random(123)

    def oracle(levels, required):
        paths = list(itertools.product(*[range(len(lv)) for lv in levels]))
        req = list(required)
        index = {e: j for j, e in enumerate(req)}
        full = (1 << len(req)) - 1
        if full == 0:
            return 0
        masks = set()
        for p in paths:
            mask = 0
            for i in range(len(levels) - 1):
                j = index.get((i, p[i], p[i + 1]))
                if j is not None:
                    mask |= 1 << j
            masks.add(mask)
        best = [len(req)]

        def dfs(covered, used):
            if used >= best[0]:
                return
            if covered == full:
                best[0] = used
                return
            bit = (~covered) & full
            bit &= -bit
            for mask in masks:
                if mask & bit:
                    dfs(covered | mask, used + 1)

        dfs(0, 0)
        return best[0]

    for _ in range(120):
        n = rng.randint(2, 3)
        levels = [
            [tuple(f"s{i}_{j}_{k}" for k in range(rng.randint(1, 2)))
             for j in range(rng.randint(1, 3))]
            for i in range(n)
        ]
        required = [
            (i, a, b)
            for i in range(n - 1)
            for a in range(len(levels[i]))
            for b in range(len(levels[i + 1]))
            if rng.random() < 0.6
        ]
        got = minimum_cover_paths(levels, required)
        assert len(got) == oracle(levels, required)
        covered = {(i, p[i], p[i + 1]) for p in got for i in range(n - 1)}
        assert set(required) <= covered


# --------------------------------------------------------------------------- #
# HTTP / 单据
# --------------------------------------------------------------------------- #


def test_create_and_get_order_report_before_correction():
    _seed_r1()
    r = client.post("/api/regression/orders", json={"exhibit_id": "R1", "cases": CASES})
    assert r.status_code == 200, r.text
    body = r.json()
    oid = body["order_id"]
    assert body["min_count"] == 2
    assert body["invalid_indices"] == []
    assert len(body["supplement_cases"]) == 2

    r = client.get(f"/api/regression/orders/{oid}")
    assert r.status_code == 200
    assert r.json()["min_count"] == 2

    # 常见别名路径
    assert client.get(f"/api/orders/{oid}").status_code == 200
    assert client.get(f"/api/regression-orders/{oid}").status_code == 200
    assert client.post("/api/orders/query", json={"order_id": oid}).status_code == 200


def test_same_order_changes_after_dictionary_correction():
    _seed_r1()
    oid = client.post("/api/orders", json={"exhibit_id": "R1", "cases": CASES}).json()["id"]
    assert client.get(f"/api/orders/{oid}").json()["min_count"] == 2

    r = client.put("/api/exhibits/R1", json={"id": "R1", "segments": CORRECTED})
    assert r.status_code == 200

    after = client.get(f"/api/regression/orders/{oid}").json()
    assert after["invalid_indices"] == [1]
    assert after["invalid_cases"] == [2]
    assert after["min_count"] == 3
    # 每条补测都是完整三段
    for case in after["supplement_cases"]:
        assert len(case) == 3
        assert all(isinstance(seg, list) and seg for seg in case)


def test_delete_exhibit_shows_no_readings_but_keeps_cases():
    _seed_r1()
    oid = client.post("/api/orders", json={"exhibit_id": "R1", "cases": CASES}).json()["id"]

    assert client.delete("/api/exhibits/R1").status_code == 200

    r = client.get(f"/api/orders/{oid}")
    assert r.status_code == 200  # 单据不是 404
    body = r.json()
    assert body["exhibit_found"] is False
    assert body["has_readings"] is False
    assert "暂无读法" in (body.get("message") or "") + (body.get("warning") or "")
    # 已登记用例完整保留
    assert len(body["cases"]) == 2
    assert body["cases"][0] == CASES[0]
    # 没有读法 -> 给不出补测清单
    assert body["supplement_cases"] == []


def test_create_for_unknown_exhibit_is_404():
    r = client.post("/api/orders", json={"exhibit_id": "GHOST", "cases": []})
    assert r.status_code == 404
    assert r.json()["code"] == "EXHIBIT_NOT_FOUND"


def test_at_most_64_cases():
    client.post("/api/demo/seed")  # E01
    assert client.post(
        "/api/orders", json={"exhibit_id": "E01", "cases": [[] for _ in range(64)]}
    ).status_code == 200
    r = client.post(
        "/api/orders", json={"exhibit_id": "E01", "cases": [[] for _ in range(65)]}
    )
    assert r.status_code == 422


def test_exhibit_nested_route_and_stateless_analyze():
    client.post("/api/demo/seed")
    r = client.post(
        "/api/exhibits/E01/orders",
        json={"cases": [[["qing", "tong"], ["ding"]]]},
    )
    assert r.status_code == 200
    assert r.json()["valid_indices"] == [0]
    assert r.json()["min_count"] == 0

    r = client.post(
        "/api/regression/analyze",
        json={"segments": [[["a"], ["b"]], [["c"], ["d"]]], "cases": [[["a"], ["c"]]]},
    )
    assert r.status_code == 200
    assert r.json()["min_count"] == 3  # 单边界 3 个未覆盖搭配，每路径只能盖一个

    assert client.post(
        "/api/coverage",
        json={"exhibit_id": "E01", "cases": [[["qing", "tong"], ["ding"]]]},
    ).status_code == 200


def test_demo_flow_endpoint_returns_before_and_after():
    r = client.post("/api/demo/regression-flow")
    assert r.status_code == 200
    body = r.json()
    assert body["before_min_count"] == 2
    assert body["after_min_count"] == 3
    assert body["after_invalid_indices"] == [1]
    assert body["after_invalid_cases"] == [2]
    # /docs 与 openapi 正常
    assert client.get("/docs").status_code == 200
    assert "/api/regression/orders" in client.get("/openapi.json").json()["paths"]


def test_registered_order_ids_are_discoverable_in_list():
    _seed_r1()
    client.post("/api/orders", json={"exhibit_id": "R1", "cases": CASES})
    r = client.get("/api/regression/orders")
    assert r.status_code == 200
    assert r.json()["count"] >= 1
    assert r.json()["orders"][0]["exhibit_id"] == "R1"
    # latest 便捷别名
    assert client.get("/api/orders/latest").status_code == 200
