# 展厅导览 · 拼音音节展品匹配服务

拿到语音转写得到的拼音音节串后，判断游客说的是哪件展品。基于 **FastAPI**，
用 **Docker Compose** 一键启动；自带 `/docs` Swagger 演示页。

- 每件展品：编号 `id` + `segments`（**1～12 段**）
- 每段：**1～4 种读法**
- 每种读法：**1～4 个音节**
- 各段任选一种读法、按序拼接 = 一个完整称呼（最多 `4^12 ≈ 1678 万` 种组合）
- 查询转写允许：与完整称呼**完全一致**，或等于完整称呼**恰好漏掉一个音节**
- 不变量：任何**非空**转写至多命中一件展品。录入/替换时若会造成一对冲突，
  返回 **409**、冲突音节串和两件编号，且**不变更现有词典**
- 核对使用紧凑音节自动机的乘积搜索，**不展开所有完整称呼**

---

## 1. Docker Compose 启动（推荐）

```bash
docker compose up --build
```

打开：

- Swagger 演示：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/health>

停止：`docker compose down`。

> 本仓库的交付沙箱里没有安装 Docker 守护进程，因此镜像/compose 未能在沙箱内
> 实际 `up`；已用等价方式验证：干净安装 `requirements.txt` 后用镜像的同一条
> `uvicorn app.main:app --host 0.0.0.0 --port 8000` 命令实跑通过。详见
> [DELIVERY.md](./DELIVERY.md)。

### 本地直接运行（无需 Docker）

```bash
python3 -m pip install -r requirements.txt
python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

---

## 2. 在 /docs 上的 6 步演示

打开 <http://localhost:8000/docs>，所有请求体都内置了可下拉选择的示例，
点 **Try it out → Execute** 即可。

1. `POST /api/demo/seed`：一键载入 3 件演示展品（会先清空）。
2. `POST /api/query`，示例 **“全称 qing tong ding”** → 命中 `E01`，
   `match_type=exact`。
3. 同接口示例 **“漏掉 tong -> qing ding”** → 仍命中 `E01`，
   `match_type=one_syllable_omitted`。
4. 示例 **“无匹配”** → `matched=false`。
5. `POST /api/exhibits`，示例 **“冲突录入 E04”**（`qing ding`）→
   **409**，响应含
   `"transcription": ["qing","ding"]` 与 `"exhibit_ids": ["E04","E01"]`；
   `GET /api/exhibits/E04` 为 404，词典仍是 3 件（失败不变更）。
6. `POST /api/corrections`，示例 **“两笔互相冲突的更正”**：
   `E02`、`E03` 都改成 `hou mu wu ding`。结果 `applied_count=1`：
   第一笔 E02 生效，第二笔 E03 被拒并返回冲突音节与两个编号。

也可以在终端跑：

```bash
bash scripts/demo_requests.sh
# 或对运行中的服务做 22 项断言式冒烟：
PYTHONPATH=.pydeps:. python3 scripts/smoke_live.py http://127.0.0.1:8000
```

---

## 3. 数据格式

### 标准三层嵌套（段 → 读法 → 音节）

```json
{
  "id": "E01",
  "name": "青铜鼎",
  "segments": [
    [["qing", "tong"]],
    [["ding"]]
  ]
}
```

更复杂的例子：第 1 段有 2 种读法，第 2 段有 1 种读法。

```json
{
  "id": "E02",
  "segments": [
    [["qing", "tong"], ["qing"]],
    [["ding"]]
  ]
}
```

完整称呼为 `qing tong ding` 或 `qing ding`。

### 也兼容这些宽松写法

- 段对象：`{"segments":[{"readings":[{"syllables":["qing","tong"]},"qing"]}]}`
- 字符串读法：`"qing tong"`（空格/逗号分隔音节）
- 字符串段内用 `/` 或 `|` 分隔多种读法：`"qing tong / qing"`
- 顶层 `readings: [["hua","niao"],["yu","chong"]]`（二维 = 单段多变体）
- 编号字段别名：`id / exhibit_id / exhibitId / code / number / 编号`
- 外层信封 `{"data": {...}}` / `{"exhibit": {...}}`

约束（超出返回 422）：段数 1～12；每段读法 1～4；每种读法音节 1～4；
展品总数 ≤ 40（新编号第 41 件返回 422 `EXHIBIT_LIMIT_REACHED`，替换已有编号不受限）。

---

## 4. HTTP 接口一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/demo/seed` | 载入演示数据 |
| GET | `/health` | 健康检查与当前展品数 |
| GET | `/api/exhibits` | 列出已生效词典（含图规模/组合数统计） |
| POST | `/api/exhibits` | 录入/替换单件并做冲突核对；也接受数组做顺序批量处理 |
| GET/PUT/PATCH/DELETE | `/api/exhibits/{id}` | 详情 / 替换 / 删除（PUT 以路径编号为准） |
| POST | `/api/query` | 单条或批量查询转写 |
| GET | `/api/query?q=qing,ding` | 查询的 GET 写法（也支持 `?syllables=qing&syllables=ding`） |
| POST | `/api/queries` | 显式批量查询 |
| POST | `/api/verify` | 只核对不写入（dry-run） |
| POST | `/api/corrections` | 顺序逐笔应用更正，逐笔返回成败 |
| PUT/POST | `/api/dictionary` | 整表原子替换/初次批量导入（内部两两冲突则整表拒绝） |

常见路径别名（隐藏于 Swagger）：`/query`、`/match`、`/api/match`、
`/api/search`、`/api/correct`、`/corrections`、`/exhibits` 等。

### 查询响应

命中：

```json
{
  "ok": true,
  "matched": true,
  "exhibit_id": "E01",
  "id": "E01",
  "match_type": "exact",
  "transcription": ["qing", "tong", "ding"],
  "syllables": ["qing", "tong", "ding"],
  "matches": [{"exhibit_id": "E01", "match_type": "exact"}]
}
```

未命中：`matched=false`、`exhibit_id=null`、`result="no_match"`。
因为录入侧维护唯一性不变量，`matches` 至多 1 个。

### 冲突响应（HTTP 409）

```json
{
  "ok": false,
  "error": "ambiguous_transcription",
  "code": "AMBIGUOUS_TRANSCRIPTION",
  "conflict_type": "one_syllable_omitted",
  "transcription": ["qing", "ding"],
  "syllables": ["qing", "ding"],
  "exhibit_ids": ["E04", "E01"],
  "ids": ["E04", "E01"],
  "exhibit_id": "E04",
  "conflicts_with": "E01"
}
```

同时提供 `conflict_syllables / word / two_ids / conflicting_ids / id_a / id_b`
等别名字段，便于不同调用约定取值。

---

## 5. “不展开所有完整称呼”是怎么核对的

见 [`app/automaton.py`](./app/automaton.py)。

1. 每件展品编码成一个很小的有向音节图：段边界节点 `B_0…B_n`，
   每种读法是 `B_i → B_{i+1}` 的一条音节边链。满规模（12×4×4）也只有
   **157 个节点、192 条边**。
2. “漏一个音节”= 允许在图上**跳过恰好一条边**（一次 ε 移动，状态里记录
   已跳过次数 0/1）。
3. 两件展品是否会被同一非空转写命中，等价于两个 NFA 的语言是否有非空交集。
   在乘积状态 `(u1,d1,u2,d2,moved)` 上做 BFS 即可找到并还原冲突音节串。
4. 见证优先级：先找**共同完整称呼**（重复录入时返回调用方那串全称），
   再找单边漏音节，最后双边各漏一个音节。`moved=1` 用于排除“两边都只有
   一个音节、漏完为空串”的假冲突。

实测规模数据见 [DELIVERY.md](./DELIVERY.md#性能与规模实测)。

### 并发与“两笔更正最多一笔生效”

所有“核对 + 写入”都在同一把 `threading.RLock` 内完成，因此两个并发的
单件 POST/PUT 也会被串行化：先提交者生效，后提交者按最新词典核对并收到
409。`POST /api/corrections` 则在一次加锁内按顺序逐笔处理，每笔基于
“包含此前已生效更正”的最新词典核对，失败条目只记录结果、不影响其它条目。
任何 `ConflictError`/`LimitReachedError` 都在真正改字典之前抛出，因此
变更失败时线上词典保持不变。

---

## 6. 测试

```bash
PYTHONPATH=.pydeps:. python3 -m pytest tests/ -q
```

- `tests/test_automaton_oracle.py`：3000 对随机展品 × 暴力展开 oracle，
  验证冲突存在性与见证串确实命中两边；2000 组单展品查询一致性；
  以及空串排除、状态回归、解析等价性。
- `tests/test_api_and_store.py`：约束边界、40 上限、替换排除自身、
  批量更正、8 线程并发唯一生效、完整 HTTP 演示流、GET 查询、
  原子整表替换、dry-run、宽松格式等。

当前结果：**28 passed**。

## 目录

```
app/
  main.py        # FastAPI 路由 / 异常信封 / OpenAPI 示例
  parsing.py     # 约束常量与宽松 JSON 解析
  automaton.py   # 音节图 + 乘积自动机冲突核对（核心算法）
  store.py       # 线程安全词典、查询、批量更正、整表替换
  demo.py        # /docs 演示数据
tests/           # oracle 算法测试 + API/存储测试
scripts/         # 冒烟、curl 演示、规模基准
Dockerfile  docker-compose.yml  requirements.txt
```
