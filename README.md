# 钢琴整音频带压缩

木阶音乐厅整音室的纯后端工作流。汇总不同琴槌触键下五个频带能量，给外场探头降低回传的维度。交付解释方差、频带载荷和需要复测的高重构残差触键。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18234/healthz
curl --fail http://127.0.0.1:18234/api/workflow
```

直接访问 API 使用端口 19234，通过网关使用 18234，PostgreSQL 映射至 17734。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `grand-piano-a15.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-piano-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/hammer-sweeps` 定位 `grand-piano-a15.csv`。自有批次通过 `POST /api/hammer-sweeps` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/hammer-sweeps/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 主成分分析 PCA 指标 `variance_kept`。门槛为 ≥ 0.82，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18234/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-piano-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 共享回传额度（琴房分配）

一个班次（transmission shift）持有共享回传额度 `quota`，多个琴房（studio room，对应一个观测批次）共用。每房占额 = `触键数 key_count × 压缩维数 components`。加房与收样都在班次行锁内串行化，并发绝不超卖。

每房在加入时按固定种子把触键确定性划分为训练集与留出集，在留出集上计算各维数（1–5）的解释方差曲线 `curve`，沿用 PCA 交接门槛 `variance_kept ≥ 0.82`。求解器先为每房取过门槛的最低维数，再在剩余额度内贪心抬升当前最弱一房（max-min 公平），只对仍处 `allocated` 的房重排；已 `collected` 的房其维数与占额冻结，计入固定成本且不参与重排。

| 端点 | 角色 | 说明 |
|---|---|---|
| `POST /api/transmission-shifts` | analyst | 建班次，给定 `name` 与 `quota` |
| `GET /api/transmission-shifts` / `/{id}` | 任意登录用户 | 列班次 / 查班次详情（各房维数、占额、余量、解释方差） |
| `POST /api/transmission-shifts/{id}/rooms` | analyst | 加房；可带 `Idempotency-Key` 幂等去重，放不下返回 409 `quota_exhausted` |
| `GET /api/transmission-shifts/rooms/{room_id}` | 任意登录用户 | 回读单房维数与班次余量 |
| `POST /api/transmission-shifts/rooms/{room_id}/samples` | analyst | 收样冻结；校验 `allocation_token` 与 `components`，过期/撤销/维数不符返回 409 `allocation_stale`（退回） |
| `POST /api/transmission-shifts/rooms/{room_id}/revoke` | analyst | 撤销未收样房，释放占额并重排其余未收样房；整笔事务回滚保证原子性 |

收样重试不重复扣额（已收样房重复送样幂等返回）；房被重排会轮换 `allocation_token`，照旧 token 或已撤销分配送来的样一律退回。余量始终由各房占额派生：`remaining = quota − Σ 非撤销房 cost`。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `band_125` | 0–100 |
| `band_250` | 0–100 |
| `band_500` | 0–100 |
| `band_1000` | 0–100 |
| `band_2000` | 0–100 |

调优字段为 `components`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
