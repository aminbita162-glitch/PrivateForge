"""Process entry point: ``python -m app [--host H] [--port P]`` (exactly one process)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence

import uvicorn

from app.main import build_server_config


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    return parser.parse_args(argv)


def _serve(config: uvicorn.Config) -> None:
    uvicorn.Server(config).run()


def main(
    argv: Sequence[str] | None = None,
    serve: Callable[[uvicorn.Config], None] = _serve,
) -> int:
    args = parse_args(argv)
    serve(build_server_config(host=args.host, port=args.port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
