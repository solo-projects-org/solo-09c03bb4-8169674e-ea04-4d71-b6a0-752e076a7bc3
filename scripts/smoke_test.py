#!/usr/bin/env python3
"""端到端自测脚本（仅用 Python 标准库）。

用法：
    python3 scripts/smoke_test.py                         # 默认 http://127.0.0.1:8000
    python3 scripts/smoke_test.py --base-url http://localhost:8000

每次运行使用唯一河段号，因此可反复试跑；脚本内置断言，
全部通过时退出码为 0，任一不符则非 0。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DAY = "2026-07-15"


class Client:
    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")

    def call(self, method: str, path: str, body=None):
        url = self.base + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                payload = json.loads(e.read().decode("utf-8"))
            except Exception:
                payload = None
            return e.code, payload

    def get(self, path: str):
        return self.call("GET", path)

    def put(self, path: str, body=None):
        return self.call("PUT", path, body)

    def wait_healthy(self, timeout: float = 30.0) -> None:
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(self.base + "/healthz", timeout=3) as r:
                    if r.status == 200:
                        return
            except Exception as e:  # noqa: BLE001
                last_err = e
                time.sleep(1)
        raise SystemExit(f"服务在 {timeout}s 内未就绪: {last_err}")


def empty_hours_except(*omit: int):
    omitted = set(omit)
    return [h for h in range(24) if h not in omitted]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    cli = Client(args.base_url)
    cli.wait_healthy()

    section = f"smoke-{datetime.now(timezone.utc).strftime('%H%M%S')}"
    base = f"/api/sections/{section}/days/{DAY}"
    failures: list[str] = []
    checks = 0

    def check(name: str, cond: bool, detail="") -> None:
        nonlocal checks
        checks += 1
        mark = "PASS" if cond else "FAIL"
        print(f"[{mark}] {name}" + (f" -- {detail}" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    # 1) 应报表 v1 ------------------------------------------------------
    status, body = cli.put(base + "/obligation", {
        "version": 1,
        "default_teams": ["team-1"],
        "hours": {
            "8": ["team-1", "team-2"],
            "9": ["team-2"],
            "10": ["team-1", "team-3"],
            "11": ["team-1", "team-2", "team-3"],
        },
    })
    check("受理应报表 v1 -> 200", status == 200, f"status={status} body={body}")
    check("首次应报表重算全部 24 小时",
          body and body.get("recomputed_hours") == list(range(24)))

    status, _ = cli.put(base + "/obligation", {"version": 1, "default_teams": ["team-1"]})
    check("重复版号 v1 -> 409", status == 409, f"status={status}")

    # 2) 三份报单 ------------------------------------------------------
    status, b1 = cli.put(base + "/reports/team-1", {
        "version": 1,
        "empty_hours": "all",
        "hours": {
            "8": [{"number": "X-8", "level": 2}],
            "10": [{"number": "X-10", "level": 2}],
            "11": [{"number": "X-11", "level": 1}],
        },
    })
    check("受理 team-1 报单", status == 200, f"{status} {b1}")

    status, b2 = cli.put(base + "/reports/team-2", {
        "version": 1,
        "empty_hours": empty_hours_except(9),   # 9 时漏填
        "hours": {
            "8": [{"number": "X-8", "level": "2"}],   # 同号同级 -> 去重
            "11": [{"number": "X-11", "level": 2}],   # 与 team-1 的 1 冲突
        },
    })
    check("受理 team-2 报单", status == 200, f"{status} {b2}")

    status, b3 = cli.put(base + "/reports/team-3", {
        "version": 1,
        "empty_hours": empty_hours_except(11),  # 11 时漏填
        "hours": {"10": [{"number": "X-10", "level": 3}]},  # 与 team-1 冲突
    })
    check("受理 team-3 报单", status == 200, f"{status} {b3}")

    # 3) 日报断言 ------------------------------------------------------
    status, rep = cli.get(base + "/daily-report")
    check("GET 日报 -> 200", status == 200)
    by = rep["hours_by_hour"]

    check("3 时：显式零报 => ok / 0",
          by["3"]["status"] == "ok" and by["3"]["danger_count"] == 0)
    check("5 时：一队零报 => ok / 0",
          by["5"]["status"] == "ok" and by["5"]["danger_count"] == 0)

    h8 = by["8"]
    check("8 时：同号同级跨队只算一次 => count=1",
          h8["status"] == "ok" and h8["danger_count"] == 1, json.dumps(h8, ensure_ascii=False))

    h9 = by["9"]
    check("9 时：二队漏填 => missing[team-2] 且 count=null（不是 0）",
          h9["status"] == "missing"
          and h9["missing_teams"] == ["team-2"]
          and h9["danger_count"] is None,
          json.dumps(h9, ensure_ascii=False))

    h10 = by["10"]
    check("10 时：等级冲突 => conflict / [X-10] / count=null",
          h10["status"] == "conflict"
          and h10["conflict_numbers"] == ["X-10"]
          and h10["danger_count"] is None,
          json.dumps(h10, ensure_ascii=False))

    h11 = by["11"]
    check("11 时：三队漏填 + X-11 冲突并存",
          h11["status"] == "missing_and_conflict"
          and h11["missing_teams"] == ["team-3"]
          and h11["conflict_numbers"] == ["X-11"]
          and h11["danger_count"] is None,
          json.dumps(h11, ensure_ascii=False))

    # 4) 整日更正：5 时加派 team-2（其 5 时为零报） ---------------------
    status, corr = cli.put(base + "/obligation", {
        "version": 2,
        "default_teams": ["team-1"],
        "hours": {
            "5": ["team-1", "team-2"],
            "8": ["team-1", "team-2"],
            "9": ["team-2"],
            "10": ["team-1", "team-3"],
            "11": ["team-1", "team-2", "team-3"],
        },
    })
    check("更正 v2 -> 200", status == 200, f"{status} {corr}")
    check("只有 5 时应报队伍发生变化 => recomputed=[5]",
          corr.get("recomputed_hours") == [5], str(corr.get("recomputed_hours")))

    _, h5 = cli.get(base + "/hours/5")
    check("更正后 5 时：两队都零报 => ok / 0（原 missing 被重算覆盖）",
          h5["status"] == "ok" and h5["danger_count"] == 0,
          json.dumps(h5, ensure_ascii=False))

    # 5) team-1 v2 只改 8 时 -------------------------------------------
    status, upd = cli.put(base + "/reports/team-1", {
        "version": 2,
        "empty_hours": "all",
        "hours": {
            "8": [],
            "10": [{"number": "X-10", "level": 2}],
            "11": [{"number": "X-11", "level": 1}],
        },
    })
    check("team-1 v2 -> 200", status == 200, f"{status} {upd}")
    check("只重算实报内容变化的 8 时", upd.get("recomputed_hours") == [8],
          str(upd.get("recomputed_hours")))

    _, h8b = cli.get(base + "/hours/8")
    check("8 时：team-1 改零报，team-2 仍报 X-8/2 => count=1（只采最新报单）",
          h8b["status"] == "ok" and h8b["danger_count"] == 1,
          json.dumps(h8b, ensure_ascii=False))

    # 6) 扁平 query 路径 -----------------------------------------------
    status, flat = cli.call(
        "GET", f"/api/daily-report?section={section}&day={DAY}"
    )
    check("扁平 GET /api/daily-report 可用", status == 200 and len(flat["hours"]) == 24)

    print()
    if failures:
        print(f"共 {checks} 项检查，{len(failures)} 项失败: {failures}")
        return 1
    print(f"全部 {checks} 项端到端检查通过 ✅  (section={section})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
