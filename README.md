# 河段防汛日报 API（FastAPI + SQLite）

防汛日报里，**巡查队没交单的小时绝不能记成零险情**。本服务按「河段 + UTC 日」管理：

- **应报表**：整日一份、递增版号；为每个小时（0–23 UTC）指定至少一支负责队伍，可整日更正。
- **各队报单**：每队每日整份报送、递增版号；逐小时给险情号与等级。
  - 小时键存在且为 `[]` → **零报**（该队确认无险情）；
  - 小时键缺失（漏填）或该队无任何报单 → **缺报**。
- **逐小时采信规则**：只取该小时每支负责队伍的**最新版**报单；
  - 同号同级跨队重复 → 只算一次；
  - 同号等级不一致 → 列为冲突号；
  - 有缺报或冲突的小时：`danger_count = null`，只给 `missing_teams` 与 `conflict_numbers`，**不沿用任何旧险情数**。

应报表/报单写入后，在**同一个 SQLite 事务**内增量重算受影响小时并更新物化结果表；
**查日报只读物化表，不重扫报单**（有 SQL 追踪测试佐证）。

### 同进程多套库（文件库 + 演练内存库）

`create_app(db_path)` 可在**一个进程内开多套互不串库的 API**：每套 app 在创建时
选定自己的库实例（文件库或 `:memory:` 内存库），路由通过依赖注入闭包绑定该库，
请求只在本库内受理应报表/报单、核对版号、更新与查询物化日报：

- 文件库与内存库、内存库与内存库之间数据完全隔离；同一河段+日期+队伍可在两库
  **各自从第 1 版填报**，版号序列互不影响（重提旧版各自返回 409）；
- 每个库实例独占连接工厂与**自己的写锁**：一套库的写事务未提交时，另一套独立
  库仍能完成填报与查询；
- 每个 `:memory:` 实例使用独占命名的共享 cache 内存库 + 常驻 anchor 连接，
  再开一套内存库不会冲掉先开的内存库数据；
- 模块级 `app.db` 的 `init_db/connect/write_transaction` 旧 API 仍保留，
  作用于“默认库”，方便历史脚本与直接调用 `app.service` 的测试；多套 API 并存时
  请显式持有各自的 `Database` 实例（service 函数均支持 `database=` 参数）。

同进程双库填报/查日报的可运行示例（TestClient 走完整 HTTP 链路，含三套库与断言）：

```bash
python3 scripts/multi_db_demo.py
```

代码层面最小用法：

```python
from app.main import create_app
from fastapi.testclient import TestClient

file_app  = create_app("data/flood.db")   # 正式文件库
drill_app = create_app(":memory:")        # 演练内存库
file_client, drill_client = TestClient(file_app), TestClient(drill_app)
# 两个 client 路由完全相同，但各自只读写自己的库，互不串库。
```

---

## 1. Docker Compose 启动（推荐）

```bash
docker compose up --build
# 服务监听 http://localhost:8000 ，交互文档 http://localhost:8000/docs
```

SQLite 文件位于容器卷 `flood-data` 的 `/data/flood.db`（可用环境变量
`FLOOD_DB_PATH` 覆盖），重启不丢数据。

健康检查：

```bash
curl http://localhost:8000/healthz      # {"status":"ok"}
```

## 2. 不用 Docker 的本地运行

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
FLOOD_DB_PATH=data/flood.db uvicorn app.main:app --reload --port 8000
# 或：python main.py ；或：uvicorn main:app
```

跑自动化自测（65 个用例，覆盖全部业务规则与多库隔离）：

```bash
pip install -r requirements-dev.txt
pytest
```

## 3. 直接试跑的 API 请求

三种方式，均为开箱即用：

1. **`requests.http`**（仓库根目录）：VS Code REST Client / JetBrains HTTP Client
   可逐条 “Send Request”，含完整场景与中文示例。
2. **curl 演示脚本**：
   ```bash
   bash scripts/demo.sh                 # 默认 http://127.0.0.1:8000
   ```
3. **零依赖端到端断言脚本**（仅用 Python 标准库，可反复运行，河段号带时间戳）：
   ```bash
   python3 scripts/smoke_test.py --base-url http://127.0.0.1:8000
   ```

最短 curl 流程：

```bash
B=http://localhost:8000/api/sections/demo/days/2026-07-15

# 应报表：兜底一队；8 时一队+二队
curl -X PUT $B/obligation -H 'Content-Type: application/json' -d '{
  "version": 1, "default_teams": ["team-1"],
  "hours": {"8": ["team-1", "team-2"]}
}'

# team-1：全天显式零报，8 时报 X-8/2
curl -X PUT $B/reports/team-1 -H 'Content-Type: application/json' -d '{
  "version": 1, "empty_hours": "all",
  "hours": {"8": [{"number": "X-8", "level": 2}]}
}'

# 日报：此时 8 时二队未交单 -> status=missing, danger_count=null（不是 0）
curl $B/daily-report | python3 -m json.tool
```

---

## 4. API 一览

主路径（REST 嵌套风格）：

| 方法 | 路径 | 说明 |
|---|---|---|
| `PUT/POST` | `/api/sections/{section}/days/{day}/obligation` | 提交应报表新版（整日） |
| `GET` | `/api/sections/{section}/days/{day}/obligation` | 取最新应报表 |
| `PUT/POST` | `/api/sections/{section}/days/{day}/reports/{team}` | 提交某队整日新版报单 |
| `GET` | `/api/sections/{section}/days/{day}/reports/{team}?all=true` | 取最新报单 / 全部版本 |
| `GET` | `/api/sections/{section}/days/{day}/daily-report[?hour=H]` | **查日报（不重扫报单）** |
| `GET` | `/api/sections/{section}/days/{day}/hours/{hour}` | 查单个小时结果 |
| `GET` | `/healthz` `/docs` | 健康检查 / Swagger |

等价的扁平/别名风格（query 或 body 给 `section`、`day`/`date`、`team`）：

```text
PUT/POST /api/obligations | /api/obligation
PUT/POST /api/reports     | /api/report
GET      /api/daily-report?section=...&day=...
GET      /api/hour?section=...&day=...&hour=8
GET      /api/reports?section=...&day=...&team=...
```

`day` 为 UTC 日 `YYYY-MM-DD`（也容忍 `2026-7-1`、ISO 时间串、`today`）；
`hour` 为 UTC 0–23，也接受 `"8时"`、`"08:00"`。中文河段/队伍/字段名同样可用。

### 请求体要点

应报表（`default_teams` 可作为未单列小时的兜底；不用兜底则 24 小时都要列，每小时 ≥1 队）：

```json
{
  "version": 1,
  "default_teams": ["team-1"],
  "hours": { "8": ["team-1", "team-2"], "9": ["team-2"] }
}
```

报单（`empty_hours: "all"` 是「其余小时全部显式为 `[]`」的简写，不是缺填）：

```json
{
  "version": 1,
  "empty_hours": "all",
  "hours": {
    "8": [{"number": "X-8", "level": 2}],
    "9": []
  }
}
```

- `version` 必须比该聚合（应报表按 河段+日；报单按 河段+日+队）当前最新版**严格递增**，
  否则 `409 version_conflict`；不传则服务端自增。
- 字段名兼容常见别名：险情号支持 `number/danger_number/id/danger_id/code/险情号/编号`，
  等级支持 `level/grade/severity/等级/级别`，标识支持 `day/date` 等；
  也接受 `[{"hour": 8, "dangers": [...]}]` 列表式、`{"8": {"X1": 2}}` 号级映射等写法。

### 小时结果结构

```json
{
  "hour": 10,
  "status": "conflict",          // ok | missing | conflict | missing_and_conflict
  "ok": false,
  "has_missing": false,
  "has_conflict": true,
  "danger_count": null,          // 异常小时恒为 null；正常小时为去重后的险情数
  "count": null,
  "dangers": [],                 // 仅 ok 小时给出
  "missing_teams": [],
  "conflict_numbers": ["X-10"],
  "conflicts": ["X-10"],
  "conflict_details": [{"number": "X-10", "levels": ["2", "3"]}]
}
```

日报顶层另含 `summary`（ok/零报/缺报/冲突小时数、险情总数）与
`hours`（24 项有序数组）、`hours_by_hour`（按小时键的对象）。

---

## 5. 设计与需求对照

| 需求 | 实现 |
|---|---|
| 没交单 ≠ 零险情 | 无最新报单 / 缺小时键 ⇒ `status=missing`、`danger_count=null`、列 `missing_teams`；只有显式 `[]` 才得 0 |
| 只采负责队最新报单 | `report_versions` 按 `(section,day,team,version)` 存全版本，计算只取 `MAX(version)`；应报表决定负责队 |
| 同号同级一次 / 等级冲突列号 | `app/core.py` 按号归组等级集合：单一等级（含跨队 `2`/`"2"` 归一）计一次；>1 等级进 `conflict_numbers` |
| 缺报/冲突不沿用旧数 | 重算用 `INSERT ... ON CONFLICT DO UPDATE` **整体覆盖** `result_json/count/status`，异常小时 count 写 NULL |
| 递增版号受理 | 事务内读最新版号 → 校验 `provided > latest`，冲突返回 409；主键兜底并发 |
| 只重算有变小时 | 应报表比对各小时负责队集合；报单比对该队每小时内容指纹（顺序无关，且区分「漏填哨兵」与 `[]`）；响应回显 `recomputed_hours` |
| 更正与日报同时生效、失败保留原状 | 写新版 + 重算 + 读新日报在 `BEGIN IMMEDIATE` 同一事务，异常 `ROLLBACK`（有 monkeypatch 故障注入测试） |
| 查日报不重扫报单 | 读路径仅 `SELECT hourly_result / obligation_versions`；测试用 SQLite trace 断言 SQL 不出现 `report_versions` |
| 查日报快 | 每 河段+日 固定 24 行物化结果，与报单版本数量无关 |
| 同进程多套库不串库 | `app/db.py` 改为 `Database` 类：每实例独占库路径/内存 anchor/写锁；`create_app` 每套 app 建独立实例，`app/api.py` 用 `build_router(database)` + FastAPI 依赖注入把本库传给每个端点；service 函数显式接收 `database` 参数 |
| 一套库长事务不阻塞另一套 | 写锁是 `Database` 实例级 `RLock` 而非进程全局；文件库/内存库实例之间无共享锁，测试用线程 + 事件屏障验证 A 库事务挂起时 B 库照常填报查询 |

### 目录

```text
app/
  main.py           # FastAPI 工厂：每套 app 独占一个 Database 实例
  api.py            # build_router(database) 路由工厂 + 依赖注入 + 路径别名
  normalization.py  # 宽容输入解析/校验 -> 规范结构
  core.py           # 纯领域逻辑：指纹、增量差异、去重/冲突/缺报判定
  service.py        # 用例（显式 database 参数）+ SQLite 事务 + 物化读写
  db.py             # Database 类（每实例独立连接/内存 anchor/写锁）+ 默认库兼容层
  errors.py         # 404/409/422 统一错误体
scripts/smoke_test.py, scripts/demo.sh, scripts/multi_db_demo.py
requests.http
tests/              # 65 个 pytest 用例（含 test_multi_database.py 多库隔离）
Dockerfile, docker-compose.yml, requirements*.txt
```

---

## 6. 实测结果

在本仓库开发环境（Python 3.11，独立安装 `requirements-dev.txt` 同版本依赖）实测：

- `pytest`：**65 passed**。其中原有 56 个用例全部保持通过（仅把读路径 SQL 追踪
  测试的 monkeypatch 目标从模块级 `db.connect` 调整为 `db.Database.connect`，
  夹具改为每用例独立内存库）；新增 `tests/test_multi_database.py` 9 个用例覆盖：
  - 文件库与内存库同进程并存，文件库原日报在内存库创建后仍可查、续报不串库；
  - 同一河段+日期+队伍在两库各自从 v1 填报，版号 409 各自独立计数；
  - 两套内存库先后创建，先开的内存库数据不被后开的覆盖，anchor URI 各自唯一；
  - 线程屏障验证 A 库写事务挂起未提交时，B 库仍能完成填报与查询；
  - 两个线程并发写两套独立库均成功，service 层 `database=` 显式传库同样隔离。
- 真实 `uvicorn` 进程（同进程两个 server 分别监听 18001/18002，一套文件库一套
  内存库）HTTP 实测：两库 PUT/GET/409/报单/日报全部按库隔离，符合预期。
- 真实 `uvicorn` 进程 + 文件 SQLite：`scripts/smoke_test.py`
  **20 项端到端断言全部通过**；`scripts/demo.sh` 输出的 3/8/9/10/11 时结果、
  `recomputed=[5]`、409 均符合预期。
- `scripts/multi_db_demo.py` 同进程双库（+第三套内存库）示例断言全部通过。
- 文件库持久化：丢弃 app 后用同路径重新 `create_app`，原 v1 数据仍在、可续报 v2。
- 根级 `main:app` 入口与 `app.main:app` 均可用；`from app.api import router`、
  `app.db.init_db/connect/write_transaction` 等旧导入路径保持兼容。
- `docker-compose.yml` YAML 解析通过，配置（卷、`FLOOD_DB_PATH`、healthcheck）未改动；
  全部 Python 源文件 `py_compile` 通过。

## 7. 未完成项 / 限制（如实说明）

- 当前沙箱内**没有 docker / compose / podman 守护进程，也无法用 apt 装包**，因此
  `docker compose up --build` 未能在本机真实构建运行；已用同版本
  Python 3.11 + 锁定依赖 + 真实 uvicorn/SQLite 完成等价运行验证（含同进程双
  uvicorn 双库 HTTP 实测），Compose 文件仅通过 YAML 与配置检查。首次在有 Docker
  的机器上构建时，需联网拉取 `python:3.11-slim` 与 pip 包。
- Compose 默认仍是单 app、单文件库的正式部署形态；“同进程多套库”面向演练/嵌入
  场景，通过多次 `create_app` 在进程内构建（示例见 `scripts/multi_db_demo.py`，
  含分别起 uvicorn 监听不同端口的注释代码），未在 Compose 里增加第二套服务。
- 未做鉴权/多租户/限流；按题设是内部日报 API。SQLite 写事务已按库串行化，
  Compose 默认单 uvicorn 进程；若要多 worker/多实例，建议换 Postgres。
- 未保留日报的历史快照版本（只保留应报表与报单的全版本，以及当前物化结果）；
  题目未要求日报本身的历史版本查询。
