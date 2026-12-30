# NovelGraph 服务端镜像（Alpine）：同一镜像用于 app / ws-gateway / migrate / cron / backup。
# 构建上下文是 backend/：  docker build -t novelgraph/app:1.0 backend
# pg_dump 必须不低于服务端大版本（pg17）：Alpine 3.22 自带 postgresql17-client。

ARG PY_IMAGE=python:3.12-alpine3.22

FROM ${PY_IMAGE} AS builder
# 国内网络：--build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=$PIP_INDEX_URL
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_DEFAULT_TIMEOUT=120 PIP_RETRIES=8
RUN python -m venv /opt/venv
WORKDIR /build
COPY pyproject.toml .
RUN /opt/venv/bin/python -c "import tomllib;print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > requirements.txt \
 && { /opt/venv/bin/pip install -r requirements.txt || { echo "依赖下载出错（多为镜像站文件不完整），重试一次"; /opt/venv/bin/pip install -r requirements.txt; }; } \
 && /opt/venv/bin/python -c "import gunicorn, uvicorn, fastapi, psycopg, jieba" \
 && /opt/venv/bin/pip uninstall -y pip \
 && { python -W ignore -m compileall -q /opt/venv/lib >/dev/null || true; }

FROM ${PY_IMAGE}
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
# 国内网络：--build-arg APK_MIRROR=https://mirrors.aliyun.com/alpine（compose 读 .env 的 APK_MIRROR）
ARG APK_MIRROR=
RUN if [ -n "$APK_MIRROR" ]; then sed -i "s|https\?://dl-cdn.alpinelinux.org/alpine|$APK_MIRROR|g" /etc/apk/repositories; fi \
 && PKGS="postgresql17-client age bash ca-certificates tzdata" \
 && { apk add --no-cache $PKGS || { sleep 3; apk add --no-cache $PKGS; } \
      || { echo "官方源失败，改用阿里云 Alpine 源重试"; sed -i "s|https\?://[^/]*/alpine|https://mirrors.aliyun.com/alpine|g" /etc/apk/repositories; apk add --no-cache $PKGS; }; } \
 && addgroup -g 10001 novel && adduser -u 10001 -G novel -H -D -s /sbin/nologin novel \
 && mkdir -p /data/objects /data/setup && chown -R novel:novel /data \
 && rm -rf /usr/local/lib/python3.12/site-packages/pip /usr/local/bin/pip* /usr/local/lib/python3.12/ensurepip
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY --chown=root:root alembic.ini pyproject.toml ./
COPY --chown=root:root app ./app
COPY --chown=root:root gateway ./gateway
COPY --chown=root:root ops ./ops
COPY --chown=root:root migrations ./migrations
COPY --chown=root:root sql ./sql
ARG GIT_VER=dev GIT_SHA= BUILD_AT=
ENV NG_APP_VERSION=$GIT_VER NG_GIT_SHA=$GIT_SHA NG_BUILD_AT=$BUILD_AT
USER novel
EXPOSE 8000 8001
CMD ["gunicorn", "-k", "uvicorn.workers.UvicornWorker", "-w", "2", "app.main:app", "--bind", "0.0.0.0:8000"]
