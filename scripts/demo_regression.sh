#!/usr/bin/env bash
# 补测单 /docs 演示的命令行等价流程：
#   准备 R1+旧用例 -> 查“更正前”清单 -> 更正词典 -> 查“更正后”清单 -> 删除展品看暂无读法
# 用法：
#   bash scripts/demo_regression.sh
#   BASE=http://127.0.0.1:8020 bash scripts/demo_regression.sh
set -u
BASE="${BASE:-http://127.0.0.1:8000}"
J='-H Content-Type:application/json'

line() { printf '\n\033[1;36m== %s ==\033[0m\n' "$1"; }

line "0) 一键准备更正前状态 POST /api/demo/regression-seed"
curl -s -X POST "$BASE/api/demo/regression-seed" $J -d '{}' \
  | python3 -c 'import sys,json; d=json.load(sys.stdin); b=d["before"]; print("order_id =",d["order_id"]); print("更正前 invalid =",b["invalid_indices"]," min_count =",b["min_count"]); [print("  补测:",x) for x in b["supplement_cases"]]'

line "1) 直接开单（等价示例）POST /api/regression/orders"
curl -s -X POST "$BASE/api/regression/orders" $J -d '{
  "exhibit_id":"R1",
  "cases":[
    [["zeng"],["yue"],["zhong"]],
    [["ceng"],["yin"],["nao"]]
  ]
}' | python3 -c 'import sys,json; d=json.load(sys.stdin); print("order id =",d["id"],"min_count =",d["min_count"])'

line "2) 更正词典 PUT /api/exhibits/R1  (ceng -> cheng)"
curl -s -X PUT "$BASE/api/exhibits/R1" $J -d '{
  "id":"R1",
  "segments":[[["zeng"],["cheng"]],[["yue"],["yin"]],[["zhong"],["nao"]]]
}' | python3 -c 'import sys,json; d=json.load(sys.stdin); print("updated:",d["status"],d["exhibit"]["segments"][0])'

line "3) 再查同一单 GET /api/regression/orders/1  -> 第2条失效、最少补3条"
curl -s "$BASE/api/regression/orders/1" \
  | python3 -c 'import sys,json; d=json.load(sys.stdin); print("invalid_indices =",d["invalid_indices"]); print("invalid_cases(1基序号) =",d["invalid_cases"]); print("min_count =",d["min_count"]); [print("  补测:",x) for x in d["supplement_cases"]]'

line "4) 删除展品后再查 -> 提示暂无读法，用例仍保留"
curl -s -X DELETE "$BASE/api/exhibits/R1" >/dev/null
curl -s "$BASE/api/regression/orders/1" \
  | python3 -c 'import sys,json; d=json.load(sys.stdin); print("exhibit_found =",d["exhibit_found"],"| message =",d["message"]); print("保留用例数 =",len(d["cases"]))'

line "5) 也可一次拿到前后两份报告 POST /api/demo/regression-flow"
curl -s -X POST "$BASE/api/demo/regression-flow" $J -d '{}' \
  | python3 -c 'import sys,json; d=json.load(sys.stdin); print("before",d["before_min_count"],"after",d["after_min_count"],"after_invalid",d["after_invalid_cases"])'

echo
echo "打开 $BASE/docs ，找到 regression 分组即可 Try it out。"
