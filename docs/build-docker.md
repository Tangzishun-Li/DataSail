# DataSail Docker 多架构构建与部署指南

本指南覆盖 DataSail 服务端（`backend` + `frontend`）的 Docker 多架构构建
（**linux/amd64 + linux/arm64**）、QEMU 模拟说明、飞牛 OS（fnOS）NAS 部署
以及镜像推送 ghcr.io 的可选步骤。

> 桌面端构建见 `docs/build-linux.md` / `docs/build-windows.md`；本页只讲服务端容器化。

## 1. 镜像概览

| 镜像 | 基础镜像 | 架构 |
| --- | --- | --- |
| `datasail/backend` | `python:3.12-slim` | amd64 / arm64 |
| `datasail/frontend` | `node:22-alpine`（构建）→ `nginx:alpine`（运行） | amd64 / arm64 |

两个基础镜像均为官方多架构镜像；后端依赖全部使用预编译 wheel
（`--only-binary=:all:`，见 `backend/Dockerfile` 注释），
`psycopg[binary]` / `cryptography` / `pydantic-core` / `httpx` 等
在 amd64 与 arm64 下均有 `cp312 manylinux` wheel，无需源码编译。

## 2. 前置条件

- Docker 20.10+（含 `docker buildx` 插件）
- **Docker Desktop（macOS/Windows）** 自带 buildx + QEMU 模拟，开箱即用
- **Linux**：`sudo apt install docker-buildx qemu-user-static binfmt-support`（Debian/Ubuntu）
- 国内网络：Docker 守护进程 / buildkit 需能访问 registry（配置镜像加速或代理，见 §4 常见问题）

## 3. 多架构构建

### 3.1 单架构构建（本地调试）

```bash
# 后端
cd backend
docker buildx build --platform linux/amd64 -t datasail/backend:test-amd64 . --load
docker buildx build --platform linux/arm64 -t datasail/backend:test-arm64 . --load

# 前端
cd ../frontend
docker buildx build --platform linux/amd64 -t datasail/frontend:test-amd64 . --load
docker buildx build --platform linux/arm64 -t datasail/frontend:test-arm64 . --load
```

- `--load` 将镜像载入本地 Docker 镜像库（仅支持单平台）；
- amd64 在 x86 机器上原生构建；arm64 在 x86 机器上经 QEMU 模拟，耗时约 5–15 分钟。

构建完成后验证镜像可导入：

```bash
docker run --rm datasail/backend:test-amd64 python -c "import app.main"
# 输出 "import OK"（以及一条无害的 pydantic UserWarning）即通过
```

### 3.2 多架构一次构建（发布用，推荐）

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-backend:latest \
  --push .
```

## 4. QEMU 说明

- **什么是 QEMU**：当宿主机架构与目标平台不一致时（如 M 系 Mac 构建 amd64、
  x86 机器构建 arm64），buildx 通过 `binfmt_misc` + QEMU 用户态模拟执行
  非本机架构的二进制（pip 安装、`npm ci` 等 RUN 步骤均在模拟中执行）。
- **macOS（Docker Desktop）**：已内置 QEMU，无需额外安装。
- **Linux**：需要 `qemu-user-static` + `binfmt-support`；Docker Desktop for Linux 已内置。
- **注意**：QEMU 模拟下构建明显变慢（5–15 分钟属正常），
  `pip install` 安装的包务必是预编译 wheel（见 §5），避免源码编译进一步拖慢。

## 5. Dockerfile 说明（多架构要点）

- `backend/Dockerfile`：`pip install --only-binary=:all:` 强制 wheel，
  杜绝 arm64 交叉构建时的源码编译（`psycopg[binary]`、`cryptography`、
  `pydantic-core` 等均有官方 wheel）。依赖清单与 `pyproject.toml dependencies`
  保持一致（含 `croniter`、`httpx` —— 二者为 `app/scheduler.py` 与
  `app/routers/ai.py` 的运行时依赖，漏装会导致 `import app.main` 失败）。
- `frontend/Dockerfile`：多阶段构建，`node:22-alpine` 构建前端产物后
  `nginx:alpine` 托管静态文件；两阶段基础镜像均为多架构官方镜像。
- `docker-compose.yml`：所有 service 均无 `platform` 硬编码，
  在对应架构的机器上自动拉取/构建匹配架构的镜像。

## 6. 飞牛 OS（fnOS）NAS 部署

fnOS 自带 Docker（Docker Compose 项目）。典型流程：

1. **在 x86 开发机构建并推送镜像**（或使用仓库已发布的镜像），例如推送到
   ghcr.io（见 §7）或自建 registry；
2. 在 fnOS 的「Docker → 项目」中新建 compose 项目，粘贴仓库根目录的
   `docker-compose.yml`；
3. 将 `backend` / `frontend` 的 `build:` 改为 `image:` 引用已推送的镜像
   （fnOS 是 x86_64，直接拉取 amd64 镜像即可；arm64 机型则拉取 arm64 镜像）：

   ```yaml
   backend:
     image: ghcr.io/<org>/datasail-backend:latest
     # build: ./backend   # 改为 image 后删除 build
   ```

4. 在 compose 中通过环境变量注入密钥（**不要提交到仓库**）：

   ```yaml
   environment:
     DATASAIL_JWT_SECRET: <强随机串>
     DATASAIL_ADMIN_USERNAME: admin
     DATASAIL_ADMIN_PASSWORD: <强密码>
   ```

5. 启动项目，浏览器访问 `http://<NAS-IP>:8080`（frontend 端口映射 `8080:80`）。

## 7. 推送 ghcr.io（可选）

```bash
# 1. 登录（PAT 需 read:packages / write:packages 权限）
echo <GHCR_TOKEN> | docker login ghcr.io -u <github-username> --password-stdin

# 2. 多架构构建并推送
cd backend
docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-backend:latest \
  -t ghcr.io/<org>/datasail-backend:0.1.0 --push .

cd ../frontend
docker buildx build --platform linux/amd64,linux/arm64 \
  -t ghcr.io/<org>/datasail-frontend:latest \
  -t ghcr.io/<org>/datasail-frontend:0.1.0 --push .
```

> 若用 GitHub 容器仓库组织级权限，需先在组织设置中允许匿名拉取，否则私有包
> 在 NAS 上拉取仍需登录。

## 8. 常见问题（FAQ）

**Q1：`docker pull` / 构建时 registry 超时（国内网络）**
A：Clash 等代理的系统代理不会自动传给 Docker。给 Docker Desktop
（Settings → Resources → Proxies）或 `~/.docker/config.json` 配置代理：

```json
{
  "proxies": {
    "default": {
      "httpProxy": "http://127.0.0.1:7890",
      "httpsProxy": "http://127.0.0.1:7890"
    }
  }
}
```

`docker-container` 驱动的 buildx builder 需要额外的
`--build-arg HTTP_PROXY/HTTPS_PROXY` 或创建 builder 时注入环境变量：
`docker buildx create --name <name> --driver docker-container \
  --config buildkitd.toml`（在 toml 的 `[worker.oci]` 配置代理），
或简单地在 builder 环境注入 `HTTP_PROXY=http://host.docker.internal:7890`。

**Q2：arm64 构建报「no matching distribution / 源码编译失败」**
A：确认使用的是 `--only-binary=:all:`（本项目 Dockerfile 已启用）。
若某包确实没有 arm64 wheel，需要换包或改用源码编译（并评估构建时间）。

**Q3：`docker run` 后 `ModuleNotFoundError`**
A：Dockerfile 的 pip 安装清单与 `pyproject.toml dependencies` 不一致。
本项目已内置 `croniter`（celery beat）与 `httpx`（AI 路由）；新增依赖时
务必同步修改 `backend/Dockerfile` 并跑一次 §3.1 的验证命令。
