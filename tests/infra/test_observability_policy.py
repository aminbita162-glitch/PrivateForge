"""Policy-as-code for Prometheus, Loki and Grafana in the FULL profile (Phase 15 D2)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

ROOT: Final = Path(__file__).resolve().parents[2]
CONFIG_PATH: Final = Path(
    os.environ.get("PF_COMPOSE_FULL_CONFIG", ROOT / ".cache/ci/compose-config-full.json")
)
FILES: Final = ROOT / "infra/observability"
USERS: Final = {"prometheus": "65534:65534", "loki": "10001:10001", "grafana": "472:472"}
NETWORKS: Final = {
    "prometheus": {"net_web", "net_observe"},
    "loki": {"net_observe"},
    "grafana": {"net_observe"},
}
#: Settings of Grafana that would otherwise reach for the internet.
QUIET: Final = {
    "GF_ANALYTICS_REPORTING_ENABLED": "false",
    "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
    "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES": "false",
    "GF_NEWS_NEWS_FEED_ENABLED": "false",
    "GF_PLUGINS_PREINSTALL_DISABLED": "true",
    "GF_PLUGINS_PLUGIN_ADMIN_ENABLED": "false",
    "GF_PLUGINS_PUBLIC_KEY_RETRIEVAL_DISABLED": "true",
    "GF_SECURITY_DISABLE_GRAVATAR": "true",
    "GF_SNAPSHOTS_EXTERNAL_ENABLED": "false",
}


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


def load(name: str) -> dict[str, Any]:
    data = yaml.safe_load((FILES / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_only_the_full_profile_has_them(service: dict[str, Any]) -> None:
    assert service["profiles"] == ["full"]


def test_they_are_on_internal_networks_only(
    config: dict[str, Any], service: dict[str, Any]
) -> None:
    assert set(service["networks"]) == NETWORKS[service["name"]]
    for name in service["networks"]:
        assert config["networks"][name]["internal"] is True
    assert not service.get("ports")
    assert not service.get("extra_hosts")
    assert not service.get("dns")
    assert service.get("network_mode") is None


def test_nobody_else_is_on_their_network(config: dict[str, Any]) -> None:
    users = {
        name
        for name, other in config["services"].items()
        if "net_observe" in (other.get("networks") or {})
    }
    assert users == set(USERS)


def test_they_are_hardened_and_hold_no_secret(service: dict[str, Any]) -> None:
    assert service["user"] == USERS[service["name"]]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert not service.get("cap_add")
    assert "no-new-privileges:true" in service["security_opt"]
    assert not service.get("privileged")
    assert int(service["mem_limit"]) > 0
    assert int(service["pids_limit"]) > 0
    assert not service.get("secrets")
    assert not service.get("group_add")
    for mount in service["volumes"]:
        assert "docker.sock" not in mount["source"]
        assert mount["type"] == "volume" or mount["read_only"] is True


def test_the_images_are_the_locked_ones(service: dict[str, Any]) -> None:
    lock = (ROOT / "infra/IMAGES.lock").read_text(encoding="utf-8").splitlines()
    [row] = [line.split() for line in lock if line.startswith(f"{service['name']} ")]
    assert service["image"] == f"{row[1]}@{row[2]}"


def test_nothing_is_reported_to_the_makers(config: dict[str, Any]) -> None:
    environment = config["services"]["grafana"]["environment"]
    assert {name: environment.get(name) for name in QUIET} == QUIET
    assert load("loki.yml")["analytics"] == {"reporting_enabled": False}


def test_nobody_can_log_in_to_grafana(config: dict[str, Any]) -> None:
    environment = config["services"]["grafana"]["environment"]
    assert environment["GF_AUTH_ANONYMOUS_ORG_ROLE"] == "Viewer"
    assert environment["GF_AUTH_BASIC_ENABLED"] == "false"
    assert environment["GF_AUTH_DISABLE_LOGIN_FORM"] == "true"
    assert environment["GF_SECURITY_DISABLE_INITIAL_ADMIN_CREATION"] == "true"


def test_every_address_is_a_service_of_the_stack() -> None:
    [job] = load("prometheus.yml")["scrape_configs"]
    assert job["static_configs"] == [{"targets": ["backend:8000"]}]
    assert "remote_write" not in load("prometheus.yml")
    urls = [source["url"] for source in load("grafana/datasources.yml")["datasources"]]
    assert urls == ["http://prometheus:9090", "http://loki:3100"]


def test_numbers_and_logs_are_kept_for_30_days(config: dict[str, Any]) -> None:
    assert "--storage.tsdb.retention.time=30d" in config["services"]["prometheus"]["command"]
    loki = load("loki.yml")
    assert loki["limits_config"]["retention_period"] == "720h"
    assert loki["compactor"]["retention_enabled"] is True


def test_the_dashboard_asks_for_metrics_that_exist() -> None:
    """A renamed metric would leave an empty panel that nobody notices."""
    code = "".join(
        (ROOT / "backend/app" / name).read_text(encoding="utf-8")
        for name in ("api/metrics.py", "services/observability/metrics.py", "workers/metrics.py")
    )
    known = set(re.findall(r'"(pf_[a-z_]+)"', code))
    board = json.loads((FILES / "grafana/privateforge.json").read_text(encoding="utf-8"))
    asked = {
        re.sub(r"_bucket$", "", name)
        for panel in board["panels"]
        for target in panel["targets"]
        for name in re.findall(r"\bpf_[a-z_]+", target["expr"])
    }
    assert asked
    assert asked <= known
    # What D2 lists, by the metric that carries it.
    assert asked >= {
        "pf_platform_overhead_seconds",
        "pf_provider_first_token_seconds",
        "pf_provider_last_token_seconds",
        "pf_http_requests_total",
        "pf_tokens_total",
        "pf_cost_usd_total",
        "pf_jobs",
        "pf_redacted_answers_total",
        "pf_ocr_confidence_percent",
        "pf_index_bytes",
        "pf_disk_used_ratio",
        "pf_circuit_open",
    }
