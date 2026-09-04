"""python -m app  →  server with dev auto-reload (default ON)."""

from app.reloader import reload_enabled, run_with_reloader
from app.server import guard_store_freshness, main


if __name__ == "__main__":
    # 陈旧库自检真正的守门人在 server.main()（reloader 的子进程走的是
    # `python -m app.server --no-reload`，一定经过那里）。这里再查一次，只是
    # 为了让 reloader 的**父**进程也当场退出：否则子进程每次起来都 exit(1)，
    # 父进程 0.8s 重启一轮，把那段运维说明刷屏。自检幂等且便宜（开一次库 +
    # 对镜像做一次 sha256），查两遍没有代价。
    guard_store_freshness()
    if reload_enabled():
        run_with_reloader()
    else:
        main()
