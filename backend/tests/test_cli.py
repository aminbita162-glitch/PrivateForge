"""pfctl CLI: argument parsing and configuration wiring (Phase 4 D3)."""

from __future__ import annotations

import pytest

from app.cli.main import LOCK_HELD, alembic_config, build_parser


def test_parser_requires_a_command() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


def test_parser_accepts_migrate_and_db_check() -> None:
    assert build_parser().parse_args(["migrate"]).command == "migrate"
    assert build_parser().parse_args(["db-check"]).command == "db-check"
    with pytest.raises(SystemExit):
        build_parser().parse_args(["unknown"])


def test_alembic_config_points_at_this_checkout() -> None:
    config = alembic_config()
    script_location = config.get_main_option("script_location")
    assert script_location is not None
    assert script_location.endswith("/backend/alembic")


def test_lock_held_exit_code_is_distinct() -> None:
    assert LOCK_HELD == 1
