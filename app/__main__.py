"""python -m app  →  server with dev auto-reload (default ON)."""

from app.reloader import reload_enabled, run_with_reloader
from app.server import main


if __name__ == "__main__":
    if reload_enabled():
        run_with_reloader()
    else:
        main()
