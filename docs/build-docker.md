# DataSail Docker 多架构镜像构建指南

DataSail 服务端（`backend/`）与前端静态站（`frontend/`）均可构建为 Docker 镜像，
支持 **linux/amd64** 与 **linux/arm64** 两种架构（Intel/AMD 服务器与 ARM 架构 NAS
如飞牛OS 均可部署）。本文说明本地多架构构建、QEMU 模拟、NAS 部署与 ghcr.io 推送。

> 2026-08-09 已在 macOS (Apple Silicon) + Docker Desktop 上实测通过全部 4 种组合，
> 结果见文末「验证记录」。

## 1. 前置条件

- **Docker Desktop**（macOS/Windows）或 Docker Engine ≥ 20.10（Linux）
- **buildx 插件**：Docker Desktop 自带；Linux 发行版需 `docker buildx install` 或
  使用 `docker buildx create` 创建的构建器
- **QEMU 模拟**（构建非本机架构时必需）：
  - Docker Desktop 4.x 已内置 `binfmt` 注册，开箱即用
  - Linux 主机需手动注册：`docker run --privileged --rm tonistiigi/binfmt --install all`

### 国内网络（可选但强烈建议）

构建时 buildx 的 RUN 步骤需要访问 PyPI / npm registry。若拉取超时：

- 在 `~/.docker/config.json` 配置代理，buildx 会自动注入构建容器：

```json
{
  "proxies": {
    "default": {
      "httpProxy": "http://host.docker.internal:7890",
      "httpsProxy": "http://host.docker.internal:7890",
      "noProxy": "localhost,127.0.0.1,host.docker.internal,*.local"
    }
  }
}
```

> `host.docker.internal` 在构建容器内指向宿主机；不要写 `127.0.0.1`（构建沙箱里
> 它不是宿主回环地址，会报 ProxyError: Connection refused）。

## 2. 多架构构建命令

以下命令在仓库根目录执行，`--load` 会把单架构产物导入本地 Docker（便于直接
`docker run` 验证）；多架构推送请用第 4 节的 `--push` 形式。

### backend

```bash
# amd64（Intel/AMD 服务器）
docker buildx build --platform linux/amd64 -t datasail/backend:test-amd64 ./backend --load

# arm64（ARM NAS / Apple Silicon）
docker buildx build --platform linux/arm64 -t datasail/backend:test-arm64 ./backend --load
```

### frontend

```bash
# amd64
docker buildx build --platform linux/amd64 -t datasail/frontend:test-amd64 ./frontend --load

# arm64
docker buildx build --platform linux/arm64 -t datasail/frontend:test-arm64 ./frontend --load
```

> `--platform linux/arm64` 在本机为 amd64 时会走 QEMU 模拟，首次构建约 5-15 分钟；
> 后续构建命中 BuildKit 缓存会快很多。依赖已用 `--only-binary=:all:` 强制 wheel
> 安装，arm64 下不会触发源码编译，速度与稳定性都有保障。

### 构建产物与验证

```bash
# 后端镜像可导入（会真正执行到 FastAPI 应用装配）
docker run --rm datasail/backend:test-amd64 python -c "import app.main"

# 前端镜像 nginx 可启动
docker run --rm datasail/frontend:test-amd64 nginx -v

# 完整启动验证（nginx.conf 反代 upstream "backend"，单容器无该主机名会
# emerg 退出；compose 网络下由服务名解析，无此问题）：
docker run --rm -d -p 8080:80 --add-host backend:host-gateway \
  datasail/frontend:test-amd64 && curl -I localhost:8080
```

## 3. 一次构建双架构（manifest 推送）

不 `--load`，直接构建并推送带双架构 manifest 的镜像（需要 registry 登录）：

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-backend:0.1.0 ./backend --push
```

拉取时 Docker 会自动按运行平台选择对应架构的层，无需在 compose 里写 `platform:`。

## 4. 推送到 ghcr.io（可选）

```bash
# 登录（Token 需 repo 权限；可在 GitHub → Settings → Developer settings → PAT 生成）
echo <PAT> | docker login ghcr.io -u <github用户名> --password-stdin

# 推送双架构镜像
docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-backend:0.1.0 \
  -t ghcr.io/<org>/datasail-backend:latest ./backend --push

docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-frontend:0.1.0 \
  -t ghcr.io/<org>/datasail-frontend:latest ./frontend --push
```

拉取：

```bash
docker pull ghcr.io/<org>/datasail-backend:0.1.0
```

## 5. NAS（飞牛OS）部署提示

飞牛OS 内置 Docker 管理界面，支持导入 `docker-compose.yml`：

1. **选对架构**：飞牛OS 在 x86 设备上自动拉取 amd64 镜像、在 ARM 设备上自动拉取
   arm64 镜像——只要镜像 manifest 是双架构的（`--push` 构建），无需手工指定。
2. **导入编排**：飞牛 Docker → 编排/Compose → 导入仓库根目录的 `docker-compose.yml`。
   该文件 5 个 service（postgres / redis / backend / worker / frontend，其中 backend
   与 worker 共用 backend 镜像）均无 `platform:` 硬编码，双架构通用。
3. **数据持久化**：确认 `docker-compose.yml` 中 postgres/redis 数据卷挂载到 NAS
   存储池路径（飞牛界面可改卷位置），容器重建不丢数据。
4. **端口映射**：默认前端 80、后端 8000。如与 NAS 其他服务冲突，在界面调整
   host 端口即可，无需改代码。
5. **自建镜像时**：在 NAS 上执行第 2 节命令（需在 NAS 上安装 buildx/QEMU），或
   在开发机 `--push` 到 ghcr.io 后在飞牛界面直接拉取，推荐后者。
6. **数据保留策略（Q2）**：后端每日自动清理早于保留窗口的运行历史与过期分享
   （调度器 tick 内执行，每日一次幂等，删除均落审计）。保留窗口由环境变量
   `DATASAIL_DATA_RETENTION_DAYS` 控制，默认 90 天，设为 `0` 关闭自动清理
   （仅保留手动清理接口）。如需调整，在 compose 的 backend 服务 environment
   中追加该变量即可；`docker-compose.yml` 未显式列出时使用默认值 90。

### 5.1 多实例运行互斥（Run27-A，roadmap #12）

默认 `docker-compose.yml` 为 backend 单副本 + worker 单副本：同一流程的并发
运行互斥走进程内实现即可满足（backend 的 API 六入口、worker 的定时调度各自
进程内互斥）。当 backend 以多 worker（`uvicorn --workers N`）或 Docker 多副本
（`docker compose up --scale backend=N`）部署时，各进程互不感知，同一流程可能
被并发触发（重 SQL 双跑、HTTP/写库节点双写）。此时开启 DB 级认领：

- 在 compose 同目录 `.env` 设置 `DATASAIL_MULTI_INSTANCE_LOCK=true`（backend 与
  worker 两个服务均已注入该变量，同时生效）。
- 开启后 `acquire_flow_run/release_flow_run` 走 `flow_run_locks` 表认领
  （claimed_by = 实例 id，默认进程 uuid，可用 `DATASAIL_INSTANCE_ID` 固定为
  容器名便于排查），跨进程/跨容器互斥同一流程。
- 孤儿锁自动回收：进程启动（init_db）时回收本实例遗留锁与全部超时锁；
  认领时 `claimed_at` 超过 `DATASAIL_MULTI_INSTANCE_LOCK_TIMEOUT_SECONDS`
  （默认 600s）的锁可被原子强占——进程崩溃残留不阻塞流程重新触发。
- 开关关闭时保持既有进程内互斥行为，互不干扰；DB 认领失败（如锁表缺失）
  自动降级进程内互斥，不阻断运行。

### 5.2 部署自愈（restart 策略与健康检查）

`docker-compose.yml` 中 5 个服务（postgres / redis / backend / worker / frontend）
均配置了 `restart: unless-stopped`：

- **语义**：容器因异常退出（OOM、进程崩溃、`docker kill` 之外的错误）或宿主机
  重启后，Docker 会自动重新拉起，服务不会静默下线；仅当用户主动
  `docker compose stop` 时才保持停止，不会违背运维意图。
- **适用场景**：NAS 断电重启、容器 OOM、进程异常退出——无需人工 `docker compose up`
  即可恢复。

**worker 健康检查口径**：worker（celery -B 调度心跳）无 HTTP 端口，无法像 backend
那样探测 `/api/health`，因此 healthcheck 探测其唯一硬依赖 **Redis**（broker/backend
双用）——Redis 不可达则 worker 必然不可用。这是「依赖链判活」：能发现 Redis 挂掉或
网络异常导致的 worker 不可用；如需进程级判活（worker 进程僵死但 Redis 正常），
人工复核：

```bash
docker compose ps                    # STATUS 列：healthy / unhealthy / Restarting
docker compose logs -f worker        # 观察 celery beat 心跳与任务执行日志
docker compose exec worker celery -A app.tasks.celery_app inspect ping   # 进程级应答
```

`docker compose ps` 中 worker 显示 `unhealthy` 时，配合 `docker compose logs worker`
排查；显示 `Restarting` 说明容器反复拉起失败，查看日志定位启动报错。

## 6. 密钥持久化（P0 必读）

数据源密码用 **Fernet 密钥**加密后存入元数据库（`backend/app/config.py` 的
`DATASAIL_SECRET_KEY`）。密钥取值优先级：`DATASAIL_SECRET_KEY` 环境变量 →
`backend/.secret_key` 文件 → 首次启动自动生成并写入该文件。

**不配置 `DATASAIL_SECRET_KEY` 的后果（生产 Docker 部署必然踩坑）：**

1. **密钥丢失**：自动生成的密钥只落在容器可写层（容器内 `/app/.secret_key`），
   `docker compose up --force-recreate` 或升级镜像重建容器后密钥被丢弃 → 所有
   已保存的数据源密码**永久不可解密**，用户必须全部重填；
2. **双密钥撕扯**：backend 与 worker 是**两个独立容器**，未配置时各自自动生成一把
   随机密钥 → backend 加密保存的密码，worker 用自己的密钥解密必然失败 → 所有
   定时任务/调度执行（Celery）全挂。

**正确配置（部署前必做）：**

```bash
# 1. 生成一把 Fernet 密钥（任一本机 Python 环境，需已安装 cryptography）
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# 输出示例：P9vQ8X...（44 字符 base64，保存好，丢失 = 密码不可恢复）

# 2. 写入 compose 同目录的 .env（docker-compose.yml 会自动读取）
echo 'DATASAIL_SECRET_KEY=<上一步输出>' >> .env

# 3. 验证两服务注入同一把密钥（无需起容器）
docker compose config | grep DATASAIL_SECRET_KEY
```

`docker-compose.yml` 中 backend 与 worker 均已声明
`DATASAIL_SECRET_KEY: ${DATASAIL_SECRET_KEY:-}`，.env 配置后两个容器自动注入
同一把密钥。生产环境（`environment=production` 或使用 PostgreSQL）未配置时，
后端启动会打印醒目警告日志提示。

> **与 `DATASAIL_JWT_SECRET` 的区别**：JWT_SECRET 只用于签发/校验登录令牌，
> 丢失后用户重新登录即可，可随时轮换；而 `DATASAIL_SECRET_KEY` 用于**加密存量数据**
> （数据源密码），一旦丢失所有已加密密码永久不可解，**必须持久化且不可轮换**
> （轮换需全部数据源密码重填）。密钥请放入密码管理器或私有仓库备份。

## 7. 镜像内容说明（依赖修复记录）


`backend/Dockerfile` 的 `pip install` 与 `pyproject.toml dependencies` 保持一致，
并显式加了 `--only-binary=:all:`。历史上镜像曾漏装两个运行时依赖（已修复并注释）：

- **croniter**：`app/scheduler.py` 模块级导入（celery beat 周期调度），漏装会
  `ModuleNotFoundError`
- **httpx**：`app/routers/ai.py` 模块级导入（AI 辅助生成网关），漏装会导致
  `import app.main` 直接失败

`--only-binary=:all:` 的作用：强制仅安装预编译 wheel，arm64 交叉构建时不会退化为
源码编译（psycopg[binary]、cryptography、pydantic-core 等均有 cp312 双架构
manylinux wheel）；若某包缺 arm64 wheel 会在此显式报错而非构建出坏镜像。

## 8. 验证记录（2026-08-09）

以下为本机（macOS Apple Silicon + Docker Desktop，buildx docker-driver）实测结果，
镜像即文末命令构建的 `--load` 产物，随时可复验：

| 镜像 | 架构 | 结果 | 镜像 ID | 耗时 |
| --- | --- | --- | --- | --- |
| datasail/backend:test-amd64 | linux/amd64 | ✅ 构建成功 + `import app.main` OK | 4da3c2ab9c70 | ~1m |
| datasail/backend:test-arm64 | linux/arm64 | ✅ 构建成功 + `import app.main` OK | df91721bf88b | ~1m |
| datasail/frontend:test-amd64 | linux/amd64 | ✅ 构建成功 + nginx 1.31.3 启动 OK | 1368dcfd8cf3 | ~35s |
| datasail/frontend:test-arm64 | linux/arm64 | ✅ 构建成功 + nginx 1.31.3 启动 OK | 1664d1b66470 | ~19s |

复验命令：

```bash
docker run --rm datasail/backend:test-amd64 python -c "import app.main, httpx, croniter"
docker run --rm datasail/frontend:test-amd64 nginx -v
```

> 备注：镜像 ID 由构建内容决定。若重建时 RUN 步骤的代理环境变量（HTTP(S)_PROXY
> build-arg）不同，层内容会变化，ID 也会不同，属正常现象。

## 8. 告警推送配置（Q1）

定时任务执行失败、开放端口运行失败、API Key 即将过期三类事件，除站内通知外，
可同步推送到外部通道（值班人手机实时收警报）。通道由环境变量或管理端
「设置 → 告警推送」配置，全部留空 = 仅站内通知、无外部推送。

三个环境变量（`docker-compose.yml` 的 backend service 注入即可）：

```yaml
    environment:
      # 通用 Webhook：POST 结构化 JSON {app, kind, title, body, detail, time}
      - DATASAIL_ALERT_WEBHOOK_URL=https://example.com/hooks/datasail
      # 企业微信群机器人：官方 {msgtype:"text", text:{content}} 格式
      - DATASAIL_ALERT_WECOM_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx
      # 钉钉群机器人：官方 {msgtype:"text", text:{content}} 格式
      - DATASAIL_ALERT_DINGTALK_WEBHOOK_URL=https://oapi.dingtalk.com/robot/send?access_token=xxxxxxxx
      # 飞书自定义机器人：官方 {msg_type:"text", content:{text}} 格式（键名与企微/钉钉不同）
      - DATASAIL_ALERT_FEISHU_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx
```

- **任一配置即启用对应通道**，多通道同时推送；推送超时 5s，失败仅记 warning，
  绝不影响定时任务/开放端口主流程。
- **推送频率跟随站内去重窗口**（失败类 1 小时、Key 预警 7 天），不会风暴刷屏。
- 管理端「设置 → 告警推送」可运行时覆盖环境变量（写库免重启生效，URL 脱敏回显，
  改动留审计）；清空 = 删除覆盖、恢复环境变量值。
- 群机器人申请指引（一句话版）：企业微信 → 群设置 → 群机器人 → 添加机器人 → 复制
  Webhook 地址；钉钉 → 群设置 → 智能群助手 → 添加机器人 → 自定义（加签模式需把
  Secret 拼进 URL，见钉钉文档）→ 复制 Webhook 地址；飞书 → 群设置 → 群机器人 →
  添加机器人 → 自定义机器人（安全设置可选自定义关键词，如「告警」）→ 复制 Webhook 地址。
