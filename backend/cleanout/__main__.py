"""python -m cleanout"""

import io
import logging
import os
import sys

import uvicorn

from . import __version__
from .api import create_app
from .config import ConfigError, load
from .state import Clients, State

log = logging.getLogger("cleanout")


def main() -> None:
    # A file name that isn't valid UTF-8 mustn't make a line disappear from the log
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        config = load(os.environ.get("CLEANOUT_CONFIG", "/config/config.yml"))
    except ConfigError as error:
        sys.exit(f"The configuration can't be used: {error}")

    log.info("Cleanout %s. Deleting is turned %s", __version__, "on" if config.allow_delete else "off")
    state = State(config, os.environ.get("CLEANOUT_DATA", "/data"), Clients.from_config(config))
    app = create_app(state, os.environ.get("CLEANOUT_STATIC", "/app/static"))
    # One process, because the state is in it. The timeout is shorter than the ten seconds Docker gives us
    uvicorn.run(
        app,
        host="0.0.0.0",  # The container decides what is reachable
        port=int(os.environ.get("CLEANOUT_PORT", "8080")),
        access_log=False,
        log_config=None,
        server_header=False,
        timeout_graceful_shutdown=2,
    )


if __name__ == "__main__":
    main()
