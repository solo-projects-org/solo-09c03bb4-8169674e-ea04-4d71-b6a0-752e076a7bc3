#!/usr/bin/env python3
"""同进程双库（文件库 + 演练内存库）填报与查日报示例。

一个进程里用 :func:`app.main.create_app` 开两套互不串库的日报 API：

- ``file_app``：文件库（正式库），数据落盘，重启不丢；
- ``drill_app``：``:memory:`` 内存库（演练库），数据只在进程内，退出即销毁；
- 再开第三套 ``drill2_app`` 演示多套内存库也各自独立。

两套 API 路由相同、端口形态相同；本例用 FastAPI TestClient 在进程内直接
发真实 HTTP 请求（经过完整的路由/依赖注入/事务链路），不需要占用端口。
如需真实端口，可对每个 app 各起一个 uvicorn（见文件尾注释）。

运行：
    python3 scripts/multi_db_demo.py
"""
from __future__ import annotations

import os
import sys
import tempfile

# 允许从仓库根目录直接 `python3 scripts/multi_db_demo.py` 运行。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402

DAY = "2026-07-15"
SECTION = "demo-reach"
BASE = f"/api/sections/{SECTION}/days/{DAY}"


def banner(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


def show(label: str, client: TestClient) -> None:
    ob = client.get(BASE + "/obligation")
    if ob.status_code == 200:
        print(f"[{label}] 应报表 v{ob.json()['version']} 0时负责队: "
              f"{ob.json()['hours']['0']}")
    else:
        print(f"[{label}] 应报表: HTTP {ob.status_code}（{ob.json().get('detail')}）")

    rep = client.get(BASE + "/daily-report")
    if rep.status_code == 200:
        s = rep.json()["summary"]
        print(f"[{label}] 日报: ok={s['ok_hours']} 零报={s['zero_hours']} "
              f"缺报={s['missing_hours']} 冲突={s['conflict_hours']}")
    else:
        print(f"[{label}] 日报: HTTP {rep.status_code}（{rep.json().get('detail')}）")


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="flood-multidb-")
    file_db_path = os.path.join(tmp, "flood-file.db")

    # 1) 两套 API：一套文件库、一套内存演练库（同进程、同一路由形态）
    file_app = create_app(file_db_path)
    drill_app = create_app(":memory:")

    file_client = TestClient(file_app)
    drill_client = TestClient(drill_app)

    banner("① 文件库：正式填报应报表 v1 + team-1 报单 v1（全天零报）")
    r = file_client.put(BASE + "/obligation", json={
        "version": 1,
        "default_teams": ["team-1"],
        "hours": {"8": ["team-1", "team-2"]},
    })
    assert r.status_code == 200, r.text
    r = file_client.put(BASE + "/reports/team-1", json={
        "version": 1, "empty_hours": "all",
        "hours": {"8": [{"number": "X-8", "level": 2}]},
    })
    assert r.status_code == 200, r.text
    show("文件库", file_client)

    banner("② 开演练内存库后，文件库接口仍查得到原日报（不串库）")
    show("文件库", file_client)
    show("演练库（全新空库，应 404）", drill_client)

    banner("③ 演练库对同一河段+日期从 v1 独立填报（版号序列互不影响）")
    r = drill_client.put(BASE + "/obligation", json={
        "version": 1, "default_teams": ["drill-team"],
    })
    assert r.status_code == 200, r.text
    r = drill_client.put(BASE + "/reports/drill-team", json={
        "version": 1, "empty_hours": "all",
    })
    assert r.status_code == 200, r.text
    show("演练库", drill_client)
    show("文件库（仍是 file-team 数据，没被演练库污染）", file_client)

    # 版号核对各自独立：两库重提 v1 都 409
    assert file_client.put(BASE + "/obligation",
                           json={"version": 1, "default_teams": ["team-1"]}).status_code == 409
    assert drill_client.put(BASE + "/obligation",
                            json={"version": 1, "default_teams": ["drill-team"]}).status_code == 409
    print("版号核对：两库重提 v1 均返回 409（各自计数，互不借用版号）")

    banner("④ 再开第二套内存库：先开的演练库数据仍在，三套库互不影响")
    drill2_app = create_app(":memory:")
    drill2_client = TestClient(drill2_app)
    r = drill2_client.put(BASE + "/obligation", json={
        "version": 1, "default_teams": ["drill2-team"],
    })
    assert r.status_code == 200, r.text
    show("演练库1（先开，原结果仍在）", drill_client)
    show("演练库2（后开，独立空序列起步）", drill2_client)
    show("文件库（始终不变）", file_client)

    banner("⑤ 断言汇总")
    # 文件库持久化文件确实存在
    assert os.path.exists(file_db_path), "文件库 SQLite 未落盘"
    # 文件库 8 时：team-2 没交单 => 缺报，count=null
    h8 = file_client.get(BASE + "/hours/8").json()
    assert h8["status"] == "missing" and h8["danger_count"] is None
    # 演练库 8 时：drill-team 已全天零报 => ok / 0
    h8d = drill_client.get(BASE + "/hours/8").json()
    assert h8d["status"] == "ok" and h8d["danger_count"] == 0
    print("文件库 8 时:", h8["status"], "count=", h8["danger_count"],
          "missing=", h8["missing_teams"])
    print("演练库 8 时:", h8d["status"], "count=", h8d["danger_count"])
    print(f"文件库路径: {file_db_path}")
    print("全部双库隔离断言通过 ✅")

    return 0


# ---------------------------------------------------------------------------
# 想用真实 HTTP 端口分别暴露两套 API 时，可在不同线程各跑一个 uvicorn：
#
#     import uvicorn, threading
#     t1 = threading.Thread(target=uvicorn.run, args=(file_app,),
#                           kwargs={"port": 8001}, daemon=True)
#     t2 = threading.Thread(target=uvicorn.run, args=(drill_app,),
#                           kwargs={"port": 8002}, daemon=True)
#     t1.start(); t2.start()
#     # curl http://127.0.0.1:8001/api/...  -> 文件库
#     # curl http://127.0.0.1:8002/api/...  -> 演练内存库
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    sys.exit(main())
