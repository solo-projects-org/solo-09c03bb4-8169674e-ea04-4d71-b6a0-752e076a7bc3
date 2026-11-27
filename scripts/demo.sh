#!/usr/bin/env bash
# 端到端 curl 演示：构造“零报 / 缺报 / 去重 / 等级冲突 / 更正 / 最新报单”场景。
# 用法：bash scripts/demo.sh [BASE_URL]
# 仅依赖 curl 与 python3（用于美化 JSON）。每次运行使用唯一河段，可反复执行。
set -euo pipefail

BASE="${1:-${BASE_URL:-http://127.0.0.1:8000}}"
DAY="2026-07-15"
SECTION="demo-$(date +%s)"
B="$BASE/api/sections/$SECTION/days/$DAY"

j() { python3 -c 'import sys,json; print(json.dumps(json.load(sys.stdin), ensure_ascii=False, indent=2))'; }

echo "==> 等待服务就绪 $BASE/healthz"
for _ in $(seq 1 30); do
  if curl -fsS "$BASE/healthz" >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fsS "$BASE/healthz" | j

echo; echo "==> 河段=$SECTION 日=$DAY"
echo "==> 1) 提交应报表 v1（default_teams=team-1，特殊小时 8/9/10/11）"
curl -fsS -X PUT "$B/obligation" -H 'Content-Type: application/json' -d '{
  "version": 1,
  "default_teams": ["team-1"],
  "hours": {
    "8":  ["team-1","team-2"],
    "9":  ["team-2"],
    "10": ["team-1","team-3"],
    "11": ["team-1","team-2","team-3"]
  }
}' | python3 -c 'import sys,json; d=json.load(sys.stdin); print("version:",d["version"],"recomputed:",d["recomputed_hours"])'

echo; echo "==> 2) team-1 报单 v1（empty_hours=all：其余小时显式零报）"
curl -fsS -X PUT "$B/reports/team-1" -H 'Content-Type: application/json' -d '{
  "version": 1,
  "empty_hours": "all",
  "hours": {
    "8":  [{"number":"X-8","level":2}],
    "10": [{"number":"X-10","level":2}],
    "11": [{"number":"X-11","level":1}]
  }
}' | python3 -c 'import sys,json; d=json.load(sys.stdin); print("accepted v"+str(d["version"]), "recomputed:", d["recomputed_hours"])'

echo; echo "==> 3) team-2 报单 v1（9 时漏填；8 时同号同级；11 时等级冲突）"
EMPTY2=$(python3 -c 'import json; print(json.dumps([h for h in range(24) if h != 9]))')
curl -fsS -X PUT "$B/reports/team-2" -H 'Content-Type: application/json' -d "{
  \"version\": 1,
  \"empty_hours\": $EMPTY2,
  \"hours\": {
    \"8\":  [{\"number\":\"X-8\",\"level\":\"2\"}],
    \"11\": [{\"number\":\"X-11\",\"level\":2}]
  }
}" | python3 -c 'import sys,json; d=json.load(sys.stdin); print("accepted v"+str(d["version"]))'

echo; echo "==> 4) team-3 报单 v1（10 时等级冲突；11 时漏填）"
EMPTY3=$(python3 -c 'import json; print(json.dumps([h for h in range(24) if h != 11]))')
curl -fsS -X PUT "$B/reports/team-3" -H 'Content-Type: application/json' -d "{
  \"version\": 1,
  \"empty_hours\": $EMPTY3,
  \"hours\": {\"10\": [{\"number\":\"X-10\",\"level\":3}]}
}" >/dev/null
echo "accepted"

echo; echo "==> 5) 关键小时日报结果"
for h in 3 8 9 10 11; do
  echo "--- ${h}时 ---"
  curl -fsS "$B/hours/$h" | python3 -c '
import sys,json
d=json.load(sys.stdin)
print({k:d.get(k) for k in ("hour","status","danger_count","missing_teams","conflict_numbers")})'
done

echo; echo "==> 6) 应报表更正 v2：5 时加派 team-2 -> 仅 [5] 重算"
curl -fsS -X PUT "$B/obligation" -H 'Content-Type: application/json' -d '{
  "version": 2,
  "default_teams": ["team-1"],
  "hours": {
    "5":  ["team-1","team-2"],
    "8":  ["team-1","team-2"],
    "9":  ["team-2"],
    "10": ["team-1","team-3"],
    "11": ["team-1","team-2","team-3"]
  }
}' | python3 -c 'import sys,json; d=json.load(sys.stdin); print("recomputed:", d["recomputed_hours"])'
curl -fsS "$B/hours/5" | python3 -c 'import sys,json; d=json.load(sys.stdin); print("5时 =>", d["status"], "count =", d["danger_count"])'

echo; echo "==> 7) 版号倒退提交应返回 409"
CODE=$(curl -s -o /tmp/flood-409.json -w '%{http_code}' -X PUT "$B/obligation" \
  -H 'Content-Type: application/json' -d '{"version":1,"default_teams":["team-1"]}')
echo "HTTP $CODE"; cat /tmp/flood-409.json | j

echo; echo "==> 完成。完整日报：$B/daily-report"
echo "==> 自动化断言脚本：python3 scripts/smoke_test.py --base-url $BASE"
