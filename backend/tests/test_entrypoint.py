from __future__ import annotations

import uvicorn

from app.__main__ import main, parse_args


def test_defaults_bind_loopback() -> None:
    args = parse_args([])
    assert args.host == "127.0.0.1"
    assert args.port == 8000


def test_main_serves_single_process_config() -> None:
    seen: list[uvicorn.Config] = []
    rc = main(["--host", "172.30.0.10", "--port", "8001"], serve=seen.append)
    assert rc == 0
    assert len(seen) == 1
    config = seen[0]
    assert config.host == "172.30.0.10"
    assert config.port == 8001
    assert config.workers == 1
    assert config.access_log is False
