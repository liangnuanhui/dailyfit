# ForgeBoard — single-user workout board
FROM python:3.14-slim-bookworm

# yt-dlp: parse YouTube titles / durations
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl ffmpeg \
    && curl -L https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp \
         -o /usr/local/bin/yt-dlp \
    && chmod a+rx /usr/local/bin/yt-dlp \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Python 依赖。放在 COPY app/ **之前**：改代码不该让依赖层失效重装一遍。
#
# PIP_MIRROR 存在的**唯一**理由是本机（中国大陆网络）验证镜像——本机容器
# 到 pypi.org 的连接会中途被切断，而用户的代理只监听 127.0.0.1，容器够不着。
# 默认空 = 走官方 PyPI，**生产不依赖任何镜像源**：生产镜像在 VPS 上构建，
# 那台直连 PyPI，CD 不传这个参数。别把某个镜像源写成默认值。
#
#   container build --build-arg PIP_MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple -t forgeboard-test .
#
# 刻意不叫 PIP_INDEX_URL：那个名字 pip 自己会从环境变量读，默认值的空字符串
# 会被它当成「索引地址就是空的」。
ARG PIP_MIRROR=
COPY requirements.txt ./
RUN pip install --no-cache-dir ${PIP_MIRROR:+--index-url "$PIP_MIRROR"} -r requirements.txt

# App code (data is mounted at runtime)
COPY app/ ./app/
COPY scripts/ ./scripts/

# Inside container listen on all interfaces; host only binds 127.0.0.1
ENV FORGEBOARD_HOST=0.0.0.0 \
    FORGEBOARD_PORT=8765 \
    FORGEBOARD_RELOAD=0 \
    TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1

EXPOSE 8765

# Production: no hot-reload
#
# 入口只能是 `python3 -m app`，不许改成直接调 uvicorn 命令行：
# `uvicorn app.asgi:app` 也起得来，但它跳过 `app/__main__.py:main()` 第一行的
# `guard_store_freshness()`——陈旧库会被静默刷掉。见 spec §10 与 app/__main__.py。
CMD ["python3", "-m", "app", "--no-reload"]
