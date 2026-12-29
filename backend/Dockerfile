# NovelGraph 服务端镜像：同一镜像用于 app / ws-gateway / migrate / cron / backup。
# 构建上下文是 backend/：  docker build -t novelgraph/app:1.0 backend
# pg_dump 必须不低于服务端大版本（pg17），所以固定 trixie（Debian 13，自带 postgresql-client-17）。

FROM python:3.12-slim-trixie AS builder
# 国内网络：--build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/（compose 读 .env 的 PIP_INDEX_URL）
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=$PIP_INDEX_URL
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=8
RUN python -m venv /opt/venv
WORKDIR /build
# 项目不是可安装的包（app/gateway/ops 平铺），只装 pyproject.toml 里的依赖；依赖层不随代码变动失效
COPY pyproject.toml .
RUN /opt/venv/bin/python -c "import tomllib;print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > requirements.txt \
 && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
# 网络受限时可指定镜像站：--build-arg APT_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/debian（compose 读 .env 的 APT_MIRROR）
ARG APT_MIRROR=
RUN if [ -n "$APT_MIRROR" ]; then sed -i "s|http://deb.debian.org/debian|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources; fi \
 && printf 'Acquire::Retries "8";\nAcquire::http::Timeout "60";\n' > /etc/apt/apt.conf.d/80retries \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client age ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 novel && useradd --uid 10001 --gid novel --no-create-home --shell /usr/sbin/nologin novel \
 && mkdir -p /data/objects /data/setup && chown -R novel:novel /data
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY --chown=root:root alembic.ini pyproject.toml ./
COPY --chown=root:root app ./app
COPY --chown=root:root gateway ./gateway
COPY --chown=root:root ops ./ops
COPY --chown=root:root migrations ./migrations
COPY --chown=root:root sql ./sql
USER novel
EXPOSE 8000 8001
# 默认命令 = app；其余服务在 compose 里覆盖 command
CMD ["gunicorn", "-k", "uvicorn.workers.UvicornWorker", "-w", "2", "app.main:app", "--bind", "0.0.0.0:8000"]
