# DataSail Docker 多架构镜像构建指南

DataSail 服务端（`backend/`）与前端静态站（`frontend/`）均可构建为 Docker 镜像，
支持 **linux/amd64** 与 **linux/arm64** 两种架构（Intel/AMD 服务器与 ARM 架构 NAS
如飞牛OS 均可部署）。本文说明本地多架构构建、QEMU 模拟、NAS 部署与 ghcr.io 推送。

> 2026-08-09 已在 macOS (Apple Silicon) + Docker Desktop 上实测通过全部 4 种组合，
> 结果见文末「验证记录」。

## 从仓库根目录启动

1. 首次部署把 `.env.example` 复制为 `.env`。填写独立的 `DATASAIL_SECRET_KEY`、`DATASAIL_JWT_SECRET` 和管理员密码。下方的密钥持久化一节给出了生成方法。
2. 执行 `docker compose config --quiet` 检查配置，再执行 `docker compose up -d --build`。
3. 用 `docker compose ps` 查看服务。浏览器打开 [本机 8080 端口](http://127.0.0.1:8080/)，按 [README](../README.md) 试运行 CSV 示例。需要调度时确认 worker 和 Redis 也在运行。
4. 停止服务可以执行 `docker compose down`。保留 `pgdata`、`appdata` 和 `.env` 的备份。`appdata` 存放数据密钥和表单附件，`applogs` 单独存放日志。

> **旧部署升级**　重建前先备份数据库和密钥。若一直没有配置 `DATASAIL_SECRET_KEY`，先保留旧容器的 `/app/.secret_key`，沿用其中的值。将原有的 `/app/.encryption_key`、`/app/uploads` 和 `/tmp/datasail/form_uploads` 一并备份。如有历史附件，还需保留旧记录引用的路径。新版不会自动迁移旧容器中的文件。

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
> 后续构建命中 BuildKit 缓存会快很多。依赖已用 `uv sync --no-build` 要求 wheel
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
  -t ghcr.io/<org>/datasail-backend:<version> ./backend --push
```

拉取时 Docker 会自动按运行平台选择对应架构的层，无需在 compose 里写 `platform:`。

## 4. 推送到 ghcr.io（可选）

```bash
# 登录（Token 需 repo 权限；可在 GitHub → Settings → Developer settings → PAT 生成）
echo <PAT> | docker login ghcr.io -u <github用户名> --password-stdin

# 推送双架构镜像
docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-backend:<version> \
  -t ghcr.io/<org>/datasail-backend:latest ./backend --push

docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-frontend:<version> \
  -t ghcr.io/<org>/datasail-frontend:latest ./frontend --push
```

拉取：

```bash
docker pull ghcr.io/<org>/datasail-backend:<version>
```

## 5. NAS（飞牛OS）部署提示

飞牛OS 内置 Docker 管理界面，支持导入 `docker-compose.yml`：

1. **选对架构**：飞牛OS 在 x86 设备上自动拉取 amd64 镜像、在 ARM 设备上自动拉取
   arm64 镜像——只要镜像 manifest 是双架构的（`--push` 构建），无需手工指定。
2. **导入编排**：飞牛 Docker → 编排/Compose → 导入仓库根目录的 `docker-compose.yml`。
   该文件 5 个 service（postgres / redis / backend / worker / frontend，其中 backend
   与 worker 共用 backend 镜像）均无 `platform:` 硬编码，双架构通用。
3. 把 Compose 的 `pgdata`、`appdata` 和 `applogs` 卷放在持久存储上。备份时同时保留 `.env`。
4. 通过 NAS 的 8080 端口访问前端。后端的 8000 端口仅供容器网络内的服务使用。若 8080 已被占用，调整 `frontend.ports` 的主机端口。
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

## 6. 密钥持久化

首次部署可以用以下两条命令分别生成 Fernet 密钥和 JWT 签名密钥。在 `.env` 中填写相应的值。不要把生成结果提交到版本库。已有部署继续使用原来的 Fernet 密钥。

```sh
uv run --directory backend --locked python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
uv run --directory backend --locked python -c "import secrets; print(secrets.token_urlsafe(48))"
```

- `DATASAIL_SECRET_KEY` 用于读取已保存的数据源密码。API 与调度服务需要使用相同的值。未指定时，程序会在数据目录生成 `.secret_key`。
- `DATASAIL_JWT_SECRET` 用于登录会话。更换后需要重新登录。
- `.encryption_key` 用于加密表单字段。备份数据时请包含隐藏文件。

## 7. 镜像依赖

`backend/Dockerfile` 读取 `backend/pyproject.toml` 和 `backend/uv.lock`，通过 `uv sync --locked --no-dev --no-install-project --no-build` 只安装有预编译包的运行时依赖。新增后端依赖时同步更新锁文件。如果目标架构缺少 wheel，构建会明确失败。前端镜像用 `npm ci` 安装 `frontend/package-lock.json` 中的版本。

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

## 9. 告警推送配置（Q1）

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
