"""Policy-as-code for the voice profile (Phase 14 D1): no egress, no secret, nothing writable."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Final

import pytest

ROOT: Final = Path(__file__).resolve().parents[2]
CONFIG_PATH: Final = Path(
    os.environ.get("PF_COMPOSE_VOICE_CONFIG", ROOT / ".cache/ci/compose-config-voice.json")
)
USERS: Final = {"stt": "10004:10004", "tts": "10005:10005"}


@pytest.fixture(scope="module")
def config() -> dict[str, Any]:
    if not CONFIG_PATH.is_file():
        pytest.fail(f"rendered compose config missing: {CONFIG_PATH} (run scripts/net.sh lint)")
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.fixture(params=sorted(USERS))
def service(request: pytest.FixtureRequest, config: dict[str, Any]) -> dict[str, Any]:
    found = config["services"][request.param]
    assert isinstance(found, dict)
    return {"name": request.param, **found}


def test_only_the_voice_profile_has_the_services(service: dict[str, Any]) -> None:
    assert service["profiles"] == ["voice"]


def test_they_are_attached_to_the_internal_voice_network_only(
    config: dict[str, Any], service: dict[str, Any]
) -> None:
    assert set(service["networks"]) == {"net_voice"}
    assert config["networks"]["net_voice"]["internal"] is True
    assert not service.get("ports")
    assert not service.get("extra_hosts")
    assert not service.get("dns")
    assert service.get("network_mode") is None
    others = {
        name
        for name, other in config["services"].items()
        if "net_voice" in (other.get("networks") or {})
    }
    assert others == {"backend", "stt", "tts"}


def test_they_are_hardened_and_hold_no_secret(service: dict[str, Any]) -> None:
    assert service["user"] == USERS[service["name"]]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert not service.get("cap_add")
    assert "no-new-privileges:true" in service["security_opt"]
    assert not service.get("privileged")
    assert int(service["mem_limit"]) > 0
    assert int(service["pids_limit"]) > 0
    assert service["healthcheck"]["test"]
    assert not service.get("secrets")
    assert not service.get("group_add")


def test_audio_can_only_be_written_to_ram(service: dict[str, Any]) -> None:
    """Models are mounted read-only; the one writable place is a tmpfs."""
    [mount] = service["volumes"]
    assert (mount["type"], mount["target"]) == ("bind", "/models")
    assert mount["read_only"] is True
    assert mount["source"].endswith(f"/.cache/models/voice/{service['name']}")
    [entry] = service["tmpfs"]
    path, options = entry.split(":")
    assert PurePosixPath(path).parts == ("/", "tmp")
    assert options.startswith("size=")


def test_no_proxy_is_configured_for_them(service: dict[str, Any]) -> None:
    names = {name.upper() for name in service["environment"]}
    assert not names & {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}


def test_the_backend_talks_to_them_directly(config: dict[str, Any]) -> None:
    environment = config["services"]["backend"]["environment"]
    assert environment["PF_STT_URL"] == "http://stt:9000"
    assert environment["PF_TTS_URL"] == "http://tts:9001"
    assert {"stt", "tts"} <= set(environment["NO_PROXY"].split(","))


def test_the_images_start_from_the_locked_base_and_load_nothing_later() -> None:
    lock = (ROOT / "infra/IMAGES.lock").read_text(encoding="utf-8").splitlines()
    [row] = [line.split() for line in lock if line.startswith("python ")]
    dockerfile = (ROOT / "infra/voice/Dockerfile").read_text(encoding="utf-8")
    bases = re.findall(r"^FROM (\S+) AS (\S+)$", dockerfile, re.MULTILINE)
    pinned = f"{row[1]}@{row[2]}"
    assert bases == [(pinned, "wheelhouse"), (pinned, "base"), ("base", "stt"), ("base", "tts")]
    assert dockerfile.count("--require-hashes") == 3
    for setting in ("HF_HUB_OFFLINE=1", "HF_HUB_DISABLE_TELEMETRY=1", "ORT_DISABLE_TELEMETRY=1"):
        assert setting in dockerfile


def test_voices_and_models_of_the_services_are_locked(config: dict[str, Any]) -> None:
    lock = (ROOT / "infra/models.lock").read_text(encoding="utf-8").splitlines()
    names = {line.split()[0] for line in lock if line.startswith("voice/")}
    tts = config["services"]["tts"]["environment"]
    for language in ("EN", "FA"):
        voice = f"voice/tts/{tts[f'PF_TTS_VOICE_{language}']}.onnx"
        assert {voice, f"{voice}.json"} <= names
    model = config["services"]["stt"]["environment"]["PF_STT_MODEL"]
    assert f"voice/stt/{model}/model.bin" in names


def test_the_fakes_keep_the_restrictions() -> None:
    """The overlay for CI may replace the program, but no limit and no network."""
    overlay = (ROOT / "docker-compose.voice-fake.yml").read_text(encoding="utf-8")
    keys = set(re.findall(r"^    ([a-z_]+):", overlay, re.MULTILINE))
    assert keys == {"build", "image", "entrypoint", "environment", "volumes", "healthcheck"}
