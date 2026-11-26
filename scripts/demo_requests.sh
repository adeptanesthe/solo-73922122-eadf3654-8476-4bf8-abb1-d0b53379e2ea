#!/usr/bin/env bash
# 关键请求试跑：录入 -> 查询(全称/漏音节/无匹配) -> 冲突录入 -> 两笔冲突更正
# 用法：
#   bash scripts/demo_requests.sh                 # 默认 http://127.0.0.1:8000
#   BASE=http://127.0.0.1:8013 bash scripts/demo_requests.sh
set -u
BASE="${BASE:-http://127.0.0.1:8000}"
J='-H Content-Type:application/json'

line() { printf '\n\033[1;36m== %s ==\033[0m\n' "$1"; }

line "健康检查 GET /health"
curl -s "$BASE/health"; echo

line "载入演示数据 POST /api/demo/seed"
curl -s -X POST "$BASE/api/demo/seed" | head -c 400; echo

line "1) 录入 E01（若 seed 已含同编号则等价替换）"
curl -s -X POST "$BASE/api/exhibits" $J \
  -d '{"id":"E01","name":"青铜鼎","segments":[[["qing","tong"]],[["ding"]]]}' \
  | python3 -m json.tool 2>/dev/null | head -30 || true

line "2) 全称查询：qing tong ding -> E01 exact"
curl -s -X POST "$BASE/api/query" $J \
  -d '{"transcription":["qing","tong","ding"]}'; echo

line "3) 漏掉 tong：qing ding -> 仍命中 E01 (one_syllable_omitted)"
curl -s -X POST "$BASE/api/query" $J \
  -d '{"syllables":["qing","ding"]}'; echo

line "4) GET 查询写法 /api/query?q=qing,ding"
curl -s "$BASE/api/query?q=qing,ding"; echo

line "5) 无匹配"
curl -s -X POST "$BASE/api/query" $J -d '{"text":"wan wu"}'; echo

line "6) 冲突录入 E04=qing ding -> HTTP 409，返回音节与 E04/E01"
curl -s -w '\nHTTP_STATUS:%{http_code}\n' -X POST "$BASE/api/exhibits" $J \
  -d '{"id":"E04","segments":[[["qing","ding"]]]}'

line "7) 失败未生效：GET E04 应为 404，词典仍 3 件"
curl -s -o /dev/null -w 'GET E04 -> %{http_code}\n' "$BASE/api/exhibits/E04"
curl -s "$BASE/api/exhibits" | python3 -c 'import sys,json;print("count =",json.load(sys.stdin)["count"])'

line "8) 两笔各自可行、合在一起冲突的更正（最多一笔生效）"
curl -s -X POST "$BASE/api/corrections" $J -d '{
  "corrections":[
    {"id":"E02","segments":[[["hou","mu","wu","ding"]]]},
    {"id":"E03","segments":[[["hou","mu","wu","ding"]]]}
  ]}' | python3 -m json.tool 2>/dev/null | grep -E '"applied_count"|"failed_count"|"status"|"exhibit_id"|"conflicts_with"' || true

line "9) 打开文档：$BASE/docs"
