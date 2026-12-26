"""Policy of the one-off backup containers (Phase 16 D1): no network, no other secret.

The rendered configuration with docker-compose.backup.yml comes from ``scripts/net.sh lint``
(PF_COMPOSE_BACKUP_CONFIG).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Final

import pytest

ROOT: Final = Path(__file__).resolve().parents[2]
PATH: Final = Path(
    os.environ.get("PF_COMPOSE_BACKUP_CONFIG", ROOT / ".cache/ci/compose-config-backup.json")
)
SERVICES: Final = ("backup", "restore")


def _config() -> dict[str, Any]:
    if not PATH.is_file():
        pytest.fail(f"rendered compose config missing: {PATH} (run scripts/net.sh lint)")
    data: dict[str, Any] = json.loads(PATH.read_text(encoding="utf-8"))
    return data


CONFIG: Final = _config()


@pytest.mark.parametrize("name", SERVICES)
def test_one_off_without_network_and_with_one_secret(name: str) -> None:
    service = CONFIG["services"][name]
    assert service["profiles"] == ["maintenance"]
    assert service["network_mode"] == "none"
    assert not service.get("networks")
    assert not service.get("ports")
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in service["security_opt"]
    assert not service.get("privileged")
    assert [item["source"] for item in service["secrets"]] == ["restic_password"]
    assert int(service["pids_limit"]) > 0
    assert int(service["mem_limit"]) > 0


def _mounts(name: str) -> dict[str, bool]:
    """Target => read only."""
    volumes = CONFIG["services"][name]["volumes"]
    return {item["target"]: bool(item.get("read_only")) for item in volumes}


def test_the_backup_cannot_change_what_it_reads() -> None:
    assert _mounts("backup") == {"/backup/postgres": True, "/backup/files": True, "/repo": False}
    assert not CONFIG["services"]["backup"].get("cap_add")
    assert CONFIG["services"]["backup"]["user"] == "999:10100"


def test_the_restore_cannot_change_the_repository() -> None:
    assert _mounts("restore") == {"/backup/postgres": False, "/backup/files": False, "/repo": True}
    wanted = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID"]
    assert sorted(CONFIG["services"]["restore"]["cap_add"]) == wanted


def test_the_long_running_services_have_no_backup_secret() -> None:
    for name, service in CONFIG["services"].items():
        if name not in SERVICES:
            sources = [item["source"] for item in service.get("secrets", [])]
            assert "restic_password" not in sources, name


def test_only_postgres_and_the_backup_see_the_staging_area() -> None:
    users = {
        name
        for name, service in CONFIG["services"].items()
        for item in service.get("volumes", [])
        if item.get("source") == "pg_backup"
    }
    assert users == {"postgres", "backup", "restore"}
