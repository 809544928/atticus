#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path


def _ensure_src_on_path() -> None:
    root = Path(__file__).resolve().parent
    src_path = root / "src"
    if src_path.exists() and str(src_path) not in sys.path:
        sys.path.insert(0, str(src_path))


def _set_env(key: str, value: object | None) -> None:
    if value is None:
        return
    value_str = str(value).strip()
    if value_str:
        os.environ[key] = value_str


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Atticus entrypoint compatible with CI script.")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (overrides config).")
    parser.add_argument("--log-dir", dest="log_dir", default=None, help="Log directory path.")
    parser.add_argument("--service-name", dest="service_name", default=None, help="Service name.")
    parser.add_argument("--zone", dest="zone", default=None, help="Zone/region identifier.")
    parser.add_argument("--env", dest="env", default=None, help="Environment/profile name.")
    parser.add_argument("--host", dest="host", default=None, help="Bind host (optional).")
    parser.add_argument(
        "--local",
        action="store_true",
        help="Use .env file instead of config-center (local development mode)"
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()

    # Set USE_DOTENV before importing config module
    if args.local:
        os.environ["USE_DOTENV"] = "1"

    if args.log_dir:
        _set_env("log_dir", args.log_dir)
        _set_env("LOG_DIR", args.log_dir)

    if args.service_name:
        _set_env("app_name", args.service_name)
        _set_env("service_name", args.service_name)

    if args.zone:
        _set_env("zone", args.zone)

    if args.env:
        _set_env("ENV", args.env)

    if args.port is not None:
        _set_env("port", args.port)

    if args.host:
        _set_env("host", args.host)

    _ensure_src_on_path()

    import uvicorn
    from atticus.infra.config import dynamic_settings

    host = args.host or dynamic_settings.host
    port = args.port or dynamic_settings.port
    reload = bool(dynamic_settings.debug)

    # log_config=None disables uvicorn's default logging config,
    # so it uses our logging_config.py setup instead
    uvicorn.run("atticus.main:app", host=host, port=port, reload=reload, log_config=None)


if __name__ == "__main__":
    main()
