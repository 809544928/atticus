# Atticus 本地开发环境搭建（交给 AI 执行）

> 把本文件整篇发给你电脑上的 AI（Cursor / Claude 等），让它按步骤帮你在 **macOS** 上搭建 Atticus 本地开发环境。
> 最终目标：在项目根目录跑 `bash .venv/start.sh` 就能一条命令拉起 MongoDB + Langfuse(含 Redis) + 后端(8000) + 前端(3762)。
> 执行约定：每一步遇到报错先停下来排查，解决后再继续，不要跳过。

---

## 给 AI 的任务说明

请帮我在 macOS 上搭建 Atticus 项目（Python FastAPI/LangChain 后端 + Vue3 前端）的本地开发环境。仓库已经克隆好，根目录有 `pyproject.toml`、`Makefile`、`.env.example`，以及启动脚本 `.venv/start.sh`（它只负责"启动"，不负责"安装依赖"，所以你需要先把下面这些前置依赖装好）。

`start.sh` 的运行假设：
- MongoDB 用 **Homebrew 原生安装**（不是 docker），命令行要有 `mongosh`；
- Docker Desktop 装在 `/Applications/Docker.app`；
- Langfuse 用 `~/docker/langfuse/docker-compose.yml` 这份 compose 启动（容器名含 `langfuse-langfuse-web`，Web 在 `3001` 端口），**这份 compose 同时自带了项目需要的 Redis**（密码 `myredissecret`、端口 6379）；
- 后端虚拟环境在项目下的 `.venv`，用 `uv` 管理。

---

## 环境前提（先检查，缺啥装啥）

- **系统**：macOS，需要 Homebrew。没有先装：`/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"`
- **后端**：Python 3.11+，包管理用 `uv`（`brew install uv`）
- **前端**：Node.js 18+ 和 `pnpm`（`brew install node pnpm`）
- **容器**：Docker Desktop（`brew install --cask docker`，首次需手动打开一次完成初始化）
- **数据库**：MongoDB 走 Homebrew 原生安装 `mongodb-community@8.0`，并要有 `mongosh`
- **内网/VPN**：后端有私有 PyPI 源（`nexus.yangqianguan.com`）、前端有私有 npm 包（`@yqg/*`），安装依赖时需要能访问公司内网

---

## 搭建步骤

### 1. 安装 MongoDB（brew 原生）

```bash
brew tap mongodb/brew
brew install mongodb-community@8.0 mongosh
# 验证
mongosh --eval "db.runCommand({ping:1})" --quiet
```

### 2. 安装并启动 Docker Desktop

```bash
brew install --cask docker
open /Applications/Docker.app   # 首次打开完成初始化
# 验证（等几十秒到 docker 就绪）
docker info
```

### 3. 放置 Langfuse 的 docker-compose.yml

创建目录并写入下面这份 compose（**关键**：仓库里没有这个文件，必须手动创建）。这份 compose 自带 Redis，并预置了 Langfuse 的 org/project/API Key/登录账号，所以无需再单独起 Redis、也无需登录网页手动创建 Key。

```bash
mkdir -p ~/docker/langfuse
```

把以下内容写入 `~/docker/langfuse/docker-compose.yml`：

```yaml
services:
  langfuse-worker:
    image: docker.io/langfuse/langfuse-worker:3
    restart: always
    depends_on: &langfuse-depends-on
      postgres:
        condition: service_healthy
      minio:
        condition: service_healthy
      redis:
        condition: service_healthy
      clickhouse:
        condition: service_healthy
    ports:
      - "127.0.0.1:3030:3030"
    environment: &langfuse-worker-env
      NEXTAUTH_URL: http://localhost:3001
      DATABASE_URL: postgresql://postgres:postgres@postgres:5432/postgres
      SALT: atticus-langfuse-salt
      ENCRYPTION_KEY: adf824419ef48ff89775bff487891d1c7ca3e8826a977102fe2eb0d441789ef8
      TELEMETRY_ENABLED: "false"
      LANGFUSE_ENABLE_EXPERIMENTAL_FEATURES: "true"
      CLICKHOUSE_MIGRATION_URL: clickhouse://clickhouse:9000
      CLICKHOUSE_URL: http://clickhouse:8123
      CLICKHOUSE_USER: clickhouse
      CLICKHOUSE_PASSWORD: clickhouse
      CLICKHOUSE_CLUSTER_ENABLED: "false"
      LANGFUSE_USE_AZURE_BLOB: "false"
      LANGFUSE_S3_EVENT_UPLOAD_BUCKET: langfuse
      LANGFUSE_S3_EVENT_UPLOAD_REGION: auto
      LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID: minio
      LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY: miniosecret
      LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT: http://minio:9000
      LANGFUSE_S3_EVENT_UPLOAD_FORCE_PATH_STYLE: "true"
      LANGFUSE_S3_EVENT_UPLOAD_PREFIX: events/
      LANGFUSE_S3_MEDIA_UPLOAD_BUCKET: langfuse
      LANGFUSE_S3_MEDIA_UPLOAD_REGION: auto
      LANGFUSE_S3_MEDIA_UPLOAD_ACCESS_KEY_ID: minio
      LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY: miniosecret
      LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT: http://localhost:9090
      LANGFUSE_S3_MEDIA_UPLOAD_FORCE_PATH_STYLE: "true"
      LANGFUSE_S3_MEDIA_UPLOAD_PREFIX: media/
      LANGFUSE_S3_BATCH_EXPORT_ENABLED: "true"
      LANGFUSE_S3_BATCH_EXPORT_BUCKET: langfuse
      LANGFUSE_S3_BATCH_EXPORT_PREFIX: exports/
      LANGFUSE_S3_BATCH_EXPORT_REGION: auto
      LANGFUSE_S3_BATCH_EXPORT_ENDPOINT: http://minio:9000
      LANGFUSE_S3_BATCH_EXPORT_EXTERNAL_ENDPOINT: http://localhost:9090
      LANGFUSE_S3_BATCH_EXPORT_ACCESS_KEY_ID: minio
      LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY: miniosecret
      LANGFUSE_S3_BATCH_EXPORT_FORCE_PATH_STYLE: "true"
      REDIS_HOST: redis
      REDIS_PORT: "6379"
      REDIS_AUTH: myredissecret
      REDIS_TLS_ENABLED: "false"

  langfuse-web:
    image: docker.io/langfuse/langfuse:3
    restart: always
    depends_on: *langfuse-depends-on
    ports:
      - "3001:3000"
    environment:
      <<: *langfuse-worker-env
      NEXTAUTH_SECRET: atticus-langfuse-nextauth-secret
      LANGFUSE_INIT_ORG_ID: atticus-org
      LANGFUSE_INIT_ORG_NAME: Atticus
      LANGFUSE_INIT_PROJECT_ID: atticus-project
      LANGFUSE_INIT_PROJECT_NAME: Atticus
      LANGFUSE_INIT_PROJECT_PUBLIC_KEY: pk-lf-a0cb49e9-5f99-4c60-bd7f-88fa2b89b73e
      LANGFUSE_INIT_PROJECT_SECRET_KEY: sk-lf-e342ee30-01e3-4e20-88c2-6b8e3d78b0af
      LANGFUSE_INIT_USER_EMAIL: admin@atticus.local
      LANGFUSE_INIT_USER_NAME: Admin
      LANGFUSE_INIT_USER_PASSWORD: admin123

  clickhouse:
    image: docker.io/clickhouse/clickhouse-server
    restart: always
    user: "101:101"
    environment:
      CLICKHOUSE_DB: default
      CLICKHOUSE_USER: clickhouse
      CLICKHOUSE_PASSWORD: clickhouse
    volumes:
      - langfuse_clickhouse_data:/var/lib/clickhouse
      - langfuse_clickhouse_logs:/var/log/clickhouse-server
    ports:
      - "127.0.0.1:8123:8123"
      - "127.0.0.1:9000:9000"
    healthcheck:
      test: wget --no-verbose --tries=1 --spider http://localhost:8123/ping || exit 1
      interval: 5s
      timeout: 5s
      retries: 10
      start_period: 1s

  minio:
    image: cgr.dev/chainguard/minio
    restart: always
    entrypoint: sh
    command: -c 'mkdir -p /data/langfuse && minio server --address ":9000" --console-address ":9001" /data'
    environment:
      MINIO_ROOT_USER: minio
      MINIO_ROOT_PASSWORD: miniosecret
    ports:
      - "9090:9000"
      - "127.0.0.1:9091:9001"
    volumes:
      - langfuse_minio_data:/data
    healthcheck:
      test: ["CMD", "mc", "ready", "local"]
      interval: 1s
      timeout: 5s
      retries: 5
      start_period: 1s

  redis:
    image: docker.io/redis:7
    restart: always
    command: >
      --requirepass myredissecret
      --maxmemory-policy noeviction
    ports:
      - "127.0.0.1:6379:6379"
    volumes:
      - langfuse_redis_data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "-a", "myredissecret", "ping"]
      interval: 3s
      timeout: 10s
      retries: 10

  postgres:
    image: docker.io/postgres:17
    restart: always
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 3s
      timeout: 3s
      retries: 10
    environment:
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
      POSTGRES_DB: postgres
      TZ: UTC
      PGTZ: UTC
    ports:
      - "127.0.0.1:5432:5432"
    volumes:
      - langfuse_postgres_data:/var/lib/postgresql/data

volumes:
  langfuse_postgres_data:
    driver: local
  langfuse_clickhouse_data:
    driver: local
  langfuse_clickhouse_logs:
    driver: local
  langfuse_minio_data:
    driver: local
  langfuse_redis_data:
    driver: local
```

### 4. 安装后端依赖

在**项目根目录**执行（会自动创建 `.venv` 并按 `pyproject.toml` 安装；私有源已在 `pyproject.toml` 配好，需内网）：

```bash
uv sync
```

### 5. 安装前端依赖

```bash
cd frontend && pnpm install && cd ..
```

> 用到 `@yqg/max` 等私有 npm 包，registry 配置见 `frontend/.npmrc`，同样需要内网。

### 6. 配置环境变量 `.env`

```bash
cp .env.example .env
```

然后编辑 `.env`，重点填写：

- **LLM**：`ANTHROPIC_API_KEY=<你的 key>`（或改 `llm_config` 用其它 provider）；
- **MongoDB**：保持默认 `mongodb_url=mongodb://localhost:27017`、`mongodb_database=atticus`；
- **Redis**：保持默认 `redis_url=redis://:myredissecret@localhost:6379/0`（由上面的 Langfuse compose 提供）；
- **Langfuse**：见下一步，key 走 shell 环境变量。

### 7. 配置 Langfuse 环境变量（写到 shell 启动文件）

`start.sh` 是从 **shell 环境变量**读取 Langfuse 的 key（不是从 `.env`）。直接用 compose 里预置好的 key，把下面三行加到 `~/.zshrc`：

```bash
export langfuse_host="http://localhost:3001/"
export langfuse_public_key="pk-lf-a0cb49e9-5f99-4c60-bd7f-88fa2b89b73e"
export langfuse_secret_key="sk-lf-e342ee30-01e3-4e20-88c2-6b8e3d78b0af"
```

然后 `source ~/.zshrc` 生效。
（Langfuse 网页登录账号：`admin@atticus.local` / `admin123`，地址 `http://localhost:3001`。）

### 8. 启动并验证

```bash
bash .venv/start.sh
```

预期结果：
- 后端：http://localhost:8000/docs
- 前端：http://localhost:3762
- Langfuse：http://localhost:3001

`Ctrl+C` 可一并关闭所有服务。

---

## 备注 / 排错

- `start.sh` 只"启动"不"装依赖"；它假设 MongoDB 走 brew、Langfuse 走 `~/docker/langfuse` 的 compose。
- 首次启动会拉取多个 docker 镜像（postgres / clickhouse / minio / redis / langfuse），耗时较久，请耐心等待镜像就绪。
- 替代方案：仓库自带 `make infra-up`（docker 起 MongoDB+Redis）+ `make dev-local`（一键起后端+前端），不依赖 brew 版 MongoDB；但 `start.sh` 这套用的是 brew MongoDB + Langfuse compose 自带 Redis，二者别混用以免端口/数据冲突。
- 上面的 Langfuse key、密码等均为**本地开发用的初始化值**，仅限本机，不要用于任何线上/测试环境。
