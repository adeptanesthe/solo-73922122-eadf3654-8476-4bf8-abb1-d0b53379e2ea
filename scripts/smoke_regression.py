"""补测单功能的真实 HTTP 断言式冒烟。

先启动服务（docker compose up --build 或
PYTHONPATH=.pydeps:. python3 -m uvicorn app.main:app --port 8000），然后：

    PYTHONPATH=.pydeps:. python3 scripts/smoke_regression.py http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(name)
        print(f"  ❌ {name} {extra}")


def covered_pair_count(report: dict) -> int:
    """根据响应里的有效旧用例 + 补测用例，独立重算被覆盖的相邻搭配数。"""
    segments = report["exhibit"]["segments"]
    maps = [[tuple(reading) for reading in seg] for seg in segments]
    positions = [{r: i for i, r in enumerate(m)} for m in maps]
    n = len(segments)
    covered: set[tuple[int, int, int]] = set()

    for detail in report.get("case_results", []):
        if not detail.get("valid"):
            continue
        sets = detail["segment_indices"]
        if n == 1:
            covered.add((-1, sets[0][0], 0))
        else:
            for i in range(n - 1):
                for a in sets[i]:
                    for b in sets[i + 1]:
                        covered.add((i, a, b))

    for case in report["supplement_cases"]:
        ids = [positions[i][tuple(seg)] for i, seg in enumerate(case)]
        if n == 1:
            covered.add((-1, ids[0], 0))
        else:
            for i in range(n - 1):
                covered.add((i, ids[i], ids[i + 1]))
    return len(covered)


c = httpx.Client(base_url=BASE, timeout=10)

r = c.get("/docs")
check("/docs 200 且含 Swagger", r.status_code == 200 and "swagger" in r.text.lower())
paths = c.get("/openapi.json").json()["paths"]
check(
    "openapi 含补测单与演示路径",
    "/api/regression/orders" in paths and "/api/demo/regression-flow" in paths,
)

# 1. 一键“更正前”演示
r = c.post("/api/demo/regression-seed")
check("POST /api/demo/regression-seed 200", r.status_code == 200, r.text[:200])
seed = r.json()
oid = seed["order_id"]
check("更正前最少补 2 条", seed["before"]["min_count"] == 2)
check("更正前无失效用例", seed["before"]["invalid_indices"] == [])

# 2. 标准开单 + 查单 + 别名
r = c.post(
    "/api/regression/orders",
    json={
        "exhibit_id": "R1",
        "cases": [
            [["zeng"], ["yue"], ["zhong"]],
            [["ceng"], ["yin"], ["nao"]],
        ],
    },
)
check("POST /api/regression/orders 200", r.status_code == 200, r.text[:200])
check("开单响应即报告 K=2", r.json()["min_count"] == 2)

r = c.get(f"/api/regression/orders/{oid}")
check("GET  canonical 查单 200/K=2", r.status_code == 200 and r.json()["min_count"] == 2)
r = c.get(f"/api/orders/{oid}")
check("GET  /api/orders/{id} 别名", r.status_code == 200 and r.json()["min_count"] == 2)
r = c.post("/api/orders/query", json={"order_id": oid})
check("POST /api/orders/query 别名", r.status_code == 200 and r.json()["min_count"] == 2)

report = c.get(f"/api/regression/orders/{oid}").json()
check("更正前有效旧用例+补测覆盖全部 8 个搭配", covered_pair_count(report) == 8)

# 3. 更正词典后查同一单
r = c.put(
    "/api/exhibits/R1",
    json={
        "id": "R1",
        "segments": [
            [["zeng"], ["cheng"]],
            [["yue"], ["yin"]],
            [["zhong"], ["nao"]],
        ],
    },
)
check("PUT /api/exhibits/R1 更正 200", r.status_code == 200, r.text[:200])
after = c.get(f"/api/regression/orders/{oid}").json()
check("更正后 invalid_indices=[1]", after["invalid_indices"] == [1], str(after["invalid_indices"]))
check("更正后 1 基序号 invalid_cases=[2]", after["invalid_cases"] == [2])
check("更正后最少补 3 条", after["min_count"] == 3, str(after["min_count"]))
check("更正后仍覆盖全部 8 个搭配", covered_pair_count(after) == 8)

# 4. 删除展品：暂无读法 + 保留用例
check("DELETE /api/exhibits/R1 200", c.delete("/api/exhibits/R1").status_code == 200)
r = c.get(f"/api/regression/orders/{oid}")
check("删除后查单仍为 200", r.status_code == 200)
deleted_body = r.json()
check("提示“暂无读法”", "暂无读法" in json.dumps(deleted_body, ensure_ascii=False))
check(
    "2 条旧用例原样保留",
    len(deleted_body["cases"]) == 2 and deleted_body["cases"][1][0] == ["ceng"],
)
check("无读法时补测清单为空", deleted_body["supplement_cases"] == [])

# 5. 边界与错误
r = c.post("/api/orders", json={"exhibit_id": "GHOST", "cases": []})
check("选择不存在展品开单 -> 404", r.status_code == 404)

c.post("/api/demo/seed")  # E01..E03
r = c.post(
    "/api/orders",
    json={"exhibit_id": "E01", "cases": [[] for _ in range(65)]},
)
check("登记 65 条 -> 422", r.status_code == 422)
r = c.post(
    "/api/orders",
    json={"exhibit_id": "E01", "cases": [[["qing", "tong"], ["ding"]]]},
)
check("64 条以内且用例有效 -> K=0", r.status_code == 200 and r.json()["min_count"] == 0)

# 6. 只有一段：覆盖每种读法
c.put("/api/exhibits/SOLO", json={"segments": [[["a"], ["b"], ["c"], ["d"]]]})
r = c.post("/api/regression/analyze", json={"exhibit_id": "SOLO", "cases": [[["b"]]]})
single = r.json()
check("单段 4 读法、1 已覆盖 -> 补 3", r.status_code == 200 and single["min_count"] == 3)
got = sorted(item[0][0] for item in single["supplement_cases"])
check("单段补出 a/c/d", got == ["a", "c", "d"], str(got))

# 7. 一次性前后对比演示端点
flow = c.post("/api/demo/regression-flow").json()
check(
    "regression-flow 给出 2 -> 3 与失效序号 [2]",
    flow["before_min_count"] == 2
    and flow["after_min_count"] == 3
    and flow["after_invalid_cases"] == [2],
)

# 8. 原核心功能未受影响
c.post("/api/demo/seed")
q = c.post("/api/query", json={"syllables": ["qing", "ding"]}).json()
check(
    "原有漏音节查询仍命中 E01",
    q.get("exhibit_id") == "E01" and q.get("match_type") == "one_syllable_omitted",
)

print(f"\n==== REGRESSION SMOKE RESULT: {PASS} passed, {FAIL} failed ====")
if FAILURES:
    print("失败项:", FAILURES)
sys.exit(1 if FAIL else 0)
