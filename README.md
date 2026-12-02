# 链纹 · 自行车链条润滑台拆机复勘

衡川修车合作社用两台测试架抽检润滑批次。夹具重装后，操作员须用本台、本版夹具的已知正常样本校准。链纹用空转张紧力和启停力矩识别异常跑次，保留拆机观察，并由一名独立复核员封存可疑润滑批次的量测和复勘记录。

此前组员抄录台架档位、手工找旧样本、用袋签记录拆机经过。换夹具后沿用旧参考谱、整批参考只覆盖一个良品批次、封袋后找不到证物编号，都会让复勘无法确认。输入来自台架读数和合格参考批，输出给检修负责人的封存包保存台架版本和复勘记录。

## 启动与访问

```sh
cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl -fsS http://127.0.0.1:18425/health
```

网关在 `127.0.0.1:18425`，API 直接地址为 `127.0.0.1:19425`，数据库监听 `127.0.0.1:17925`。网关提供真实 JSON 响应和 `/openapi.json`。FastAPI 和 worker 访问 PostgreSQL，worker 读取持久化作业并向 Redis 报告心跳。

| 账号 | 演示密码 | 业务操作 |
|---|---|---|
| `admin` | `admin-wangxu-demo` | 登记、修改夹具版次、冻结参考谱、确认独立封存、查审计 |
| `operator` | `operator-wangxu-demo` | 登记参考批空转读数、提交跑次、留拆机观察 |
| `viewer` | `viewer-wangxu-demo` | 查询台架、参考集、实时状态和封存档案 |

```sh
curl -fsS http://127.0.0.1:18425/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"operator","password":"operator-wangxu-demo"}'
```

业务请求使用登录返回的 `access_token`，以 `Authorization: Bearer <access_token>` 提交。

## 工作台操作

1. 08:10，管理员登记 `BENCH-T4` 的 `CLAMP-850` 夹具，设置转速 65 RPM，张紧力范围 70–115 N。
2. 08:20，操作员将 `CLEAN-1`、`CLEAN-2` 两个确认合格的润滑参考批录入，记录静起、稳态与波动的力矩读数。
3. 08:45，管理员冻结 48 张参考谱。校准不够两批、24 条及四种张紧读数时无法冻结。
4. 09:15，操作员登记 `OIL-521` 的一张观测，稳态 0.32 N·m、波动 0.044 N·m。任务进程算出正边界距离，留普通跑次。
5. 09:30，同批另一张观测稳态达到 1.2 N·m、波动为 0.42 N·m，模型将其转拆机复勘。南间 `BENCH-T7` 仍缺冻结标样，不能引用北间参考谱自行评分。
6. 09:55，操作员记下左侧划线和 130 μm 轴承游隙，档案将量测原因归入轴承游隙。
7. 10:10，班长核对后封进 `SEAL-521`，向检修交付批号、作业结果和拆机见证。换上新版夹具后，旧跑次仍显示当时版次。
8. 10:30，班长锁定润滑批 `OIL-521` 的送测名单。锁名单后提交的跑次不在本轮，自动归入下一次抽检；名单里仍在 `queued` 或判分失败的跑次按原跑次重新入队评分，不更换样本。
9. 名单内跑次全部判完后，班长发起抽签：系统只从模型判正常（`routine`）的跑次里等概率抽三条，不足三条全抽；没有正常跑次则记为无样本。两人同时提交也只出一张抽签单，重复抽签返回同一张单。
10. 操作员对抽中的跑次逐条留抽样拆机记录并判定有无缺陷。原判和 `torque_findings` 保留不动，抽中跑次以 `sampled` 阶段叠加抽样结论；全部样本拆完判明后才出结果，轮次记录样本缺陷占比。

| 业务模块 | HTTP 接口 |
|---|---|
| 台架档案 | `GET/POST /benches`、`GET /benches/{code}`、`POST /benches/{code}/revisions` |
| 参考谱 | `GET/POST /benches/{code}/revisions/{revision}/references`、`POST /benches/{code}/revisions/{revision}/freeze` |
| 空转力矩 | `GET/POST /runs`、`GET /runs/{code}`、`GET /jobs/{job_id}` |
| 复勘登记 | `POST /runs/{code}/teardown`、`POST /runs/{code}/seal`、`GET /runs/{code}/case` |
| 润滑批抽样 | `POST /sampling/rounds/lock`、`POST /sampling/rounds/draw`、`GET /sampling/rounds/{lubricant_batch}`、`GET /sampling/rounds`、`POST /runs/{code}/sample-teardown` |

## 抽样复勘规则

抽样复勘只拆模型判正常的跑次，用来发现漏判；模型判异常的跑次仍走原拆机封存链，两条链互不干扰。

- **锁名单**：`POST /sampling/rounds/lock` 由管理员（班长）按润滑批执行，锁定时刻该批全部送测跑次写入名单。同一批次同时只允许一个进行中的轮次（`locked`/`drawing`），重复锁定幂等返回同一轮次；锁名单之后新提交的跑次不会进入本轮。
- **失败重试**：锁名单时，名单内仍是 `queued` 且评分作业已失败的跑次按原 `run_code` 重新入队（新建 `grade_torque_profile` 作业并更新 `job_id`），不替换样本；仍在排队的作业不重复入队。
- **抽签门槛**：`POST /sampling/rounds/draw` 仅在名单内没有 `queued` 跑次时执行，否则返回 409 并列出待判跑次。抽签使用 `random.sample` 对 `routine` 跑次等概率无放回抽取，数量为 `min(3, 正常跑次数)`；并发抽签借助批次级咨询锁和唯一部分索引只产生一张抽签单。
- **无样本**：名单内没有任何 `routine` 跑次时，轮次直接记为 `empty`，缺陷占比为空，该批之后可再开新一轮。
- **样本拆机**：`POST /runs/{code}/sample-teardown` 只接受本轮抽中（`sampled`）的跑次，缺陷判定复用复勘原因分组：`source_unconfirmed` 视为无缺陷，其余原因均为缺陷。所有样本拆完才把轮次置为 `completed` 并写入 `defective_count` 与样本缺陷占比。
- **原判保留**：抽样不修改 `torque_findings` 和原异常链状态；`sampled` 是叠加在跑次上的审计阶段，跑次详情同时返回原判定与抽样拆机结论。

## 模型与状态

同版次的冻结参考谱按记录号排序。特征向量使用张紧力、稳态力矩、相对稳态的启动力矩增加量和波动除以稳态力矩。用样本中位数和四分位距做稳健缩放，再拟合 RBF 核的一类 SVM，参数 `nu=0.1`、`gamma=scale`。边界距离小于零转人工拆机；距离和参考谱 SHA-256 与原跑次关联。不同润滑批次的真实分布需要单独校准，启动数据为固定种子 60213 生成的 48 条模拟正常样本及一台等待校准的台架。

跑次阶段 `Phase` 为 `queued`、`routine`、`tear_down`、`reviewed`、`sealed`、`sampled`。复勘原因 `Cause` 依轴承游隙、滚道干涩、划痕或来源未证实分组。枚举在 `backend/domain/bench_policy.py` 定义，在 `backend/migrations/030_torque_runs.sql` 和 `040_teardown_records.sql` 约束；`sampled` 阶段与抽样轮次表由 `050_sample_audit.sql` 增补。操作者必须先交拆机记录，班长才能使用不同账号封存。

## 工程布局

| 路径 | 内容 |
|---|---|
| `backend/domain/` | 夹具、参考谱、力矩运行、模型、拆机档案、润滑批抽样复勘（`sampling_audit.py`） |
| `backend/migrations/` | PostgreSQL 迁移及关联约束 |
| `backend/core/` | JWT、审计、请求标识、异常处理、任务队列与健康检查 |
| `backend/scripts/seed_demo.py` | 可重放种子、数据内容指纹 |
| `docker-compose.yml` 和 `gateway/` | 五服务部署及 HTTP 转发 |

技术栈为 Python 3.11、FastAPI、scikit-learn、PostgreSQL、Redis、Nginx。环境配置包含 `JWT_SECRET`、`DB_PASSWORD`、`SEED_DEMO` 和三组端口。独立 Python 开发时在 `backend/` 安装 `requirements.txt`，设置 `DATABASE_URL`、`REDIS_URL`、`PROJECT_ID`、`JWT_SECRET`，并启动 `uvicorn main:app` 和 `python -m core.queue_worker`。清理容器运行 `docker compose down`，许可见 [LICENSE](LICENSE)。
