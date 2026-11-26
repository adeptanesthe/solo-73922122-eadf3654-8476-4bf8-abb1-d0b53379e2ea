"""对已启动的服务（默认 http://127.0.0.1:8000）试跑关键请求。

用法：
    python3 scripts/smoke_live.py [base_url]
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PASS = 0
FAIL = 0


def show(title, resp):
    global PASS, FAIL
    ok = resp.status_code < 500
    print(f"\n### {title}")
    print(f"HTTP {resp.status_code}")
    try:
        print(json.dumps(resp.json(), ensure_ascii=False, indent=2)[:1600])
    except Exception:
        print(resp.text[:500])
    return resp


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name}")


c = httpx.Client(base_url=BASE, timeout=10)

# 0. docs / openapi
r = c.get("/docs")
check("/docs 200 且含 Swagger", r.status_code == 200 and "swagger" in r.text.lower())
r = c.get("/openapi.json")
check("/openapi.json 200", r.status_code == 200 and len(r.json()["paths"]) >= 8)

# 1. seed
r = c.post("/api/demo/seed")
show("POST /api/demo/seed", r)
check("seed 3 件", r.json()["count"] == 3)

# 2. queries
r = show("查询全称 qing tong ding", c.post("/api/query", json={"transcription": ["qing", "tong", "ding"]}))
check("全称命中 E01/exact", r.json()["exhibit_id"] == "E01" and r.json()["match_type"] == "exact")

r = show("查询漏音节 qing ding", c.post("/api/query", json={"syllables": ["qing", "ding"]}))
check("漏音节命中 E01/omission", r.json()["exhibit_id"] == "E01"
      and r.json()["match_type"] == "one_syllable_omitted")

r = c.get("/api/query?q=qing,ding")
check("GET ?q=qing,ding 命中", r.json()["exhibit_id"] == "E01")

r = show("无匹配 wan wu", c.post("/api/query", json={"text": "wan wu"}))
check("无匹配 matched=false", r.json()["matched"] is False and r.json()["exhibit_id"] is None)

# 3. conflict create
r = show("冲突录入 E04 -> 409", c.post("/api/exhibits", json={
    "id": "E04", "segments": [[["qing", "ding"]]]}))
body = r.json()
check("409", r.status_code == 409)
check("返回冲突音节 qing ding", body.get("transcription") == ["qing", "ding"])
check("返回两件编号 E04/E01", set(map(str, body.get("exhibit_ids", []))) == {"E04", "E01"})

r = c.get("/api/exhibits/E04")
check("失败变更未生效(E04 404)", r.status_code == 404)
r = c.get("/api/exhibits")
check("词典仍为 3 件", r.json()["count"] == 3)

# 4. verify dry run
r = show("POST /api/verify 只核对不变更", c.post("/api/verify", json={
    "id": "V1", "segments": [[["qing", "ding"]]]}))
check("verify valid=false 且不写入", r.json()["valid"] is False
      and c.get("/api/exhibits/V1").status_code == 404)

# 5. batch corrections
r = show("批量两笔互相冲突的更正", c.post("/api/corrections", json={"corrections": [
    {"id": "E02", "segments": [[["hou", "mu", "wu", "ding"]]]},
    {"id": "E03", "segments": [[["hou", "mu", "wu", "ding"]]]},
]}))
b = r.json()
check("最多一笔生效 applied_count=1", b["applied_count"] == 1 and b["failed_count"] == 1)
check("第二笔返回音节与 E03/E02",
      b["results"][1]["transcription"] == ["hou", "mu", "wu", "ding"]
      and set(map(str, b["results"][1]["exhibit_ids"])) == {"E03", "E02"})
r = c.post("/api/query", json={"syllables": ["hou", "mu", "wu", "ding"]})
check("生效的 E02 可查到", r.json()["exhibit_id"] == "E02")
r = c.post("/api/query", json={"syllables": ["jin", "mian", "ju"]})
check("失败的 E03 保留旧读法", r.json()["exhibit_id"] == "E03")

# 6. 两笔“各自可行”的独立 HTTP 更正并发提交
c.post("/api/demo/seed")  # 还原
payload_a = {"id": "E02", "segments": [[["hou", "mu", "wu", "ding"]]]}
payload_b = {"id": "E03", "segments": [[["hou", "mu", "wu", "ding"]]]}


def put_a(_):
    return httpx.post(BASE + "/api/exhibits", json=payload_a, timeout=10)


def put_b(_):
    return httpx.post(BASE + "/api/exhibits", json=payload_b, timeout=10)


with ThreadPoolExecutor(max_workers=2) as pool:
    ra, rb = list(pool.map(lambda f: f(0), [put_a, put_b]))
codes = sorted([ra.status_code, rb.status_code])
print("\n### 并发两笔更正状态码:", codes)
check("并发结果为 200 + 409", codes == [200, 409])
r = c.get("/api/exhibits")
check("并发后词典仍为 3 件且唯一命中", r.json()["count"] == 3)
q = c.post("/api/query", json={"syllables": ["hou", "mu", "wu", "ding"]}).json()
check("共同读音只命中一件", q["matched"] and len(q["matches"]) == 1)

# 7. 约束 / 上限快查
r = c.post("/api/exhibits", json={"id": "BAD", "segments": []})
check("0 段 -> 422", r.status_code == 422)
r = c.post("/api/query", json={"transcription": []})
check("空转写 -> 422", r.status_code == 422)

print(f"\n==== SMOKE RESULT: {PASS} passed, {FAIL} failed ====")
sys.exit(1 if FAIL else 0)
