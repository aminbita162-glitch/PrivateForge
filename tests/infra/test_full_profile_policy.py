"""Policy-as-code for the FULL profile (Phase 11 D1): the local model server has no egress."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Final

import pytest

ROOT: Final = Path(__file__).resolve().parents[2]
CONFIG_PATH: Final = Path(
    os.environ.get("PF_COMPOSE_FULL_CONFIG", ROOT / ".cache/ci/compose-config-full.json")
)


@pytest.fixture(scope="module")
def config() -> dict[str, Any]:
    if not CONFIG_PATH.is_file():
        pytest.fail(f"rendered compose config missing: {CONFIG_PATH} (run scripts/net.sh lint)")
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.fixture(scope="module")
def ollama(config: dict[str, Any]) -> dict[str, Any]:
    service = config["services"]["ollama"]
    assert isinstance(service, dict)
    return service


def test_only_the_full_profile_has_the_local_model_server(ollama: dict[str, Any]) -> None:
    assert ollama["profiles"] == ["full"]


def test_it_is_attached_to_the_internal_model_network_only(
    config: dict[str, Any], ollama: dict[str, Any]
) -> None:
    assert set(ollama["networks"]) == {"net_llm"}
    assert config["networks"]["net_llm"]["internal"] is True
    assert not ollama.get("ports")
    assert not ollama.get("extra_hosts")
    assert ollama.get("network_mode") is None


def test_it_is_hardened_and_holds_no_secret(ollama: dict[str, Any]) -> None:
    assert ollama["user"] == "10003:10003"
    assert ollama["read_only"] is True
    assert ollama["cap_drop"] == ["ALL"]
    assert not ollama.get("cap_add")
    assert "no-new-privileges:true" in ollama["security_opt"]
    assert not ollama.get("privileged")
    assert int(ollama["mem_limit"]) > 0
    assert int(ollama["pids_limit"]) > 0
    assert ollama["healthcheck"]["test"]
    assert not ollama.get("secrets")


def test_models_live_on_a_named_volume(ollama: dict[str, Any]) -> None:
    [mount] = ollama["volumes"]
    assert (mount["type"], mount["target"]) == ("volume", ollama["environment"]["OLLAMA_MODELS"])


def test_no_proxy_is_configured_for_it(ollama: dict[str, Any]) -> None:
    names = {name.upper() for name in ollama["environment"]}
    assert not names & {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}


def test_the_backend_talks_to_it_directly(config: dict[str, Any]) -> None:
    environment = config["services"]["backend"]["environment"]
    assert environment["PF_OLLAMA_URL"] == "http://ollama:11434"
    assert "ollama" in environment["NO_PROXY"].split(",")


def test_the_base_image_is_the_locked_one() -> None:
    lock = (ROOT / "infra/IMAGES.lock").read_text(encoding="utf-8").splitlines()
    [row] = [line.split() for line in lock if line.startswith("ollama ")]
    dockerfile = (ROOT / "infra/ollama/Dockerfile").read_text(encoding="utf-8")
    assert f"FROM {row[1]}@{row[2]}" in dockerfile.splitlines()
