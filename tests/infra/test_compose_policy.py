"""Policy-as-code over ``docker compose --profile core config --format json`` (Phase 3 D4).

The rendered configuration is produced by ``scripts/net.sh lint`` and passed in via
PF_COMPOSE_CONFIG. Rules: C1.5, B8, B7 (bridge names), R-072 (digest pins).
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
from pathlib import Path
from typing import Final

import pytest

ROOT: Final = Path(__file__).resolve().parents[2]
CONFIG_PATH: Final = Path(
    os.environ.get("PF_COMPOSE_CONFIG", ROOT / ".cache/ci/compose-config.json")
)
# Absolute repository path on the host that rendered the config (paths in it are absolute).
HOST_ROOT: Final = Path(os.environ.get("PF_COMPOSE_HOST_ROOT", str(ROOT)))

CORE: Final = {"caddy", "backend", "worker", "postgres", "egress-gateway", "unbound"}
USERS: Final = {
    "caddy": "1000:1000",
    "backend": "10001:10001",
    "worker": "10002:10002",
    "postgres": "999:999",
    "egress-gateway": "13:13",
    "unbound": "101:102",
}
READ_ONLY: Final = {"caddy", "backend", "worker", "egress-gateway", "unbound"}
SECRETS: Final = {
    "openai_api_key": {"backend"},
    "kek_keyfile": {"backend", "worker"},
    "db_password": {"backend", "worker", "postgres"},
    "egress_proxy_auth": {"backend"},
    "egress_proxy_passwd": {"egress-gateway"},
    "pepper": {"backend", "worker"},
}
NETWORKS: Final = {
    "caddy": {"net_public", "net_web"},
    "backend": {"net_web", "net_data", "net_llm", "net_voice", "net_egress_in"},
    "worker": {"net_data", "net_llm"},
    "postgres": {"net_data"},
    "egress-gateway": {"net_egress_in", "net_egress_out"},
    "unbound": {"net_egress_out"},
}
BRIDGES: Final = {
    "net_public": "br-pf-pub",
    "net_web": "br-pf-web",
    "net_data": "br-pf-data",
    "net_llm": "br-pf-llm",
    "net_voice": "br-pf-voice",
    "net_egress_in": "br-pf-egin",
    "net_egress_out": "br-pf-out",
}
INTERNAL: Final = {"net_web", "net_data", "net_llm", "net_voice", "net_egress_in"}
SUBNETS: Final = {"net_egress_in": "172.30.0.0/24", "net_egress_out": "172.31.0.0/24"}
FIXED_IPS: Final = {
    ("egress-gateway", "net_egress_in"): "172.30.0.2",
    ("egress-gateway", "net_egress_out"): "172.31.0.2",
    ("unbound", "net_egress_out"): "172.31.0.3",
}
PINNED: Final = re.compile(r"^[a-z0-9./_-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$")
SECRETS_GROUP: Final = "10100"


def _load() -> dict[str, object]:
    if not CONFIG_PATH.is_file():
        pytest.fail(f"rendered compose config missing: {CONFIG_PATH} (run scripts/net.sh lint)")
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


CONFIG: Final = _load()


def _services() -> dict[str, dict[str, object]]:
    services = CONFIG["services"]
    assert isinstance(services, dict)
    return services


def _service(name: str) -> dict[str, object]:
    return _services()[name]


def _lock_refs() -> set[str]:
    refs: set[str] = set()
    for line in (ROOT / "infra/IMAGES.lock").read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) >= 3 and not line.startswith("#"):
            refs.add(f"{fields[1]}@{fields[2]}")
    return refs


def _repo_path(value: object) -> Path:
    """Map an absolute host path of the rendered config into this checkout."""
    path = Path(str(value))
    try:
        return ROOT / path.relative_to(HOST_ROOT)
    except ValueError:
        pytest.fail(f"path outside the repository: {path}")


def _list(value: object) -> list[object]:
    if value is None:
        return []
    assert isinstance(value, list)
    return value


def _dict(value: object) -> dict[str, object]:
    if value is None:
        return {}
    assert isinstance(value, dict)
    return value


def test_project_name_and_core_services() -> None:
    assert CONFIG["name"] == "pf"
    assert set(_services()) == CORE


@pytest.mark.parametrize("name", sorted(CORE))
def test_service_in_core_and_full_profiles(name: str) -> None:
    assert set(_list(_service(name).get("profiles"))) == {"core", "full"}


def test_only_caddy_publishes_one_port_bound_to_the_vpn_ip() -> None:
    for name, svc in _services().items():
        ports = _list(svc.get("ports"))
        if name != "caddy":
            assert ports == [], name
    ports = _list(_service("caddy").get("ports"))
    assert len(ports) == 1
    port = _dict(ports[0])
    host_ip = str(port.get("host_ip") or "")
    assert host_ip, "published port must name a bind address"
    assert not ipaddress.ip_address(host_ip).is_unspecified
    assert str(port["published"]) == "443"
    assert int(str(port["target"])) == 8443
    assert port["protocol"] == "tcp"


def test_published_port_requires_pf_vpn_bind_ip_variable() -> None:
    raw = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert '"${PF_VPN_BIND_IP:?set PF_VPN_BIND_IP}:443:8443"' in raw
    assert raw.count(":443:8443") == 1


@pytest.mark.parametrize("name", sorted(CORE))
def test_hardening_baseline(name: str) -> None:
    svc = _service(name)
    assert _list(svc.get("cap_drop")) == ["ALL"]
    assert _list(svc.get("cap_add")) == []
    assert "no-new-privileges:true" in _list(svc.get("security_opt"))
    assert svc.get("privileged") in {None, False}
    assert svc.get("restart") == "unless-stopped"
    assert int(str(svc.get("pids_limit", 0))) > 0
    assert int(str(svc.get("mem_limit", 0))) > 0
    assert float(str(svc.get("cpus", 0))) > 0
    healthcheck = _dict(svc.get("healthcheck"))
    assert _list(healthcheck.get("test")), name
    assert healthcheck.get("disable") in {None, False}


@pytest.mark.parametrize("name", sorted(CORE))
def test_a_health_check_with_wget_has_an_init_process(name: str) -> None:
    """Its TLS helper is left behind as a zombie; enough of them reach the limit of processes."""
    svc = _service(name)
    command = _list(_dict(svc.get("healthcheck")).get("test"))
    assert "wget" not in command or svc.get("init") is True


@pytest.mark.parametrize("name", sorted(CORE))
def test_numeric_user(name: str) -> None:
    user = _service(name).get("user")
    assert user == USERS[name]
    assert re.fullmatch(r"[0-9]+:[0-9]+", str(user))


@pytest.mark.parametrize("name", sorted(CORE))
def test_read_only_where_required(name: str) -> None:
    assert bool(_service(name).get("read_only")) is (name in READ_ONLY)


@pytest.mark.parametrize("name", sorted(CORE))
def test_no_host_namespaces_and_no_docker_socket(name: str) -> None:
    svc = _service(name)
    for key in ("network_mode", "pid", "ipc", "uts", "userns_mode", "cgroup"):
        assert svc.get(key) in {None, ""}, key
    assert _list(svc.get("devices")) == []
    for volume in _list(svc.get("volumes")):
        mount = _dict(volume)
        assert "docker.sock" not in str(mount.get("source", ""))
        assert "docker.sock" not in str(mount.get("target", ""))
        if mount.get("type") == "bind":
            assert mount.get("read_only") is True, (name, mount.get("target"))
            _repo_path(mount.get("source"))


@pytest.mark.parametrize("name", sorted(CORE))
def test_images_pinned_or_built_from_pinned_base(name: str) -> None:
    svc = _service(name)
    build = svc.get("build")
    if build is None:
        image = str(svc.get("image"))
        assert PINNED.fullmatch(image), image
        assert image in _lock_refs(), image
        return
    build_dict = _dict(build)
    context = _repo_path(build_dict["context"])
    local = context / str(build_dict.get("dockerfile", "Dockerfile"))
    froms = [
        line.split()[1]
        for line in local.read_text(encoding="utf-8").splitlines()
        if line.upper().startswith("FROM ")
    ]
    assert froms, local
    stages = {
        line.split()[3].lower()
        for line in local.read_text(encoding="utf-8").splitlines()
        if line.upper().startswith("FROM ") and len(line.split()) >= 4
    }
    for ref in froms:
        if ref.lower() in stages:
            continue
        assert PINNED.fullmatch(ref), ref
        assert ref in _lock_refs(), ref


def test_every_compose_file_uses_locked_image_pins() -> None:
    """Overlays are not part of the rendered CORE config; a digest typo must fail here."""
    files = sorted(ROOT.glob("docker-compose*.yml"))
    assert len(files) >= 2
    for path in files:
        text = path.read_text(encoding="utf-8")
        images = re.findall(r"^\s+image: (\S+)$", text, re.MULTILINE)
        # An overlay without images is fine; an image that this pattern does not read is not.
        assert len(images) == text.count(" image:"), path
        for image in images:
            assert image in _lock_refs() or re.fullmatch(r"pf-[a-z-]+:local", image), image


def test_networks_bridges_internal_flags_and_subnets() -> None:
    networks = _dict(CONFIG["networks"])
    assert set(networks) == set(BRIDGES)
    for name, bridge in BRIDGES.items():
        net = _dict(networks[name])
        assert _dict(net.get("driver_opts"))["com.docker.network.bridge.name"] == bridge
        assert len(bridge) <= 15
        assert bool(net.get("internal")) is (name in INTERNAL), name
        assert net.get("enable_ipv6") in {None, False}
        subnets = [_dict(c).get("subnet") for c in _list(_dict(net.get("ipam")).get("config"))]
        if name in SUBNETS:
            assert subnets == [SUBNETS[name]]


@pytest.mark.parametrize("name", sorted(CORE))
def test_service_networks(name: str) -> None:
    assert set(_dict(_service(name).get("networks"))) == NETWORKS[name]


def test_backend_never_on_public_or_egress_out_and_worker_without_egress() -> None:
    backend = set(_dict(_service("backend").get("networks")))
    worker = set(_dict(_service("worker").get("networks")))
    assert not backend & {"net_public", "net_egress_out"}
    assert not worker & {"net_egress_in", "net_egress_out"}


def test_fixed_egress_addresses() -> None:
    for (svc, net), address in FIXED_IPS.items():
        attachment = _dict(_dict(_service(svc).get("networks")).get(net))
        assert attachment.get("ipv4_address") == address


@pytest.mark.parametrize("name", sorted(CORE))
def test_secrets_only_where_allowed(name: str) -> None:
    mounted = {str(_dict(s)["source"]) for s in _list(_service(name).get("secrets"))}
    allowed = {secret for secret, users in SECRETS.items() if name in users}
    assert mounted == allowed
    if mounted:
        assert SECRETS_GROUP in [str(g) for g in _list(_service(name).get("group_add"))]


def test_secret_files_live_under_run_secrets() -> None:
    secrets = _dict(CONFIG["secrets"])
    assert set(secrets) == set(SECRETS)
    for name, secret in secrets.items():
        assert _repo_path(_dict(secret)["file"]) == ROOT / "run/secrets" / name


def test_unbound_port_53_sysctl_and_no_other_sysctls() -> None:
    for name in CORE:
        sysctls = _dict(_service(name).get("sysctls"))
        if name == "unbound":
            assert {k: str(v) for k, v in sysctls.items()} == {
                "net.ipv4.ip_unprivileged_port_start": "0"
            }
        else:
            assert sysctls == {}


def test_frontend_dist_is_mounted_read_only_into_caddy() -> None:
    mounts = [_dict(v) for v in _list(_service("caddy").get("volumes"))]
    srv = [m for m in mounts if m.get("target") == "/srv"]
    assert len(srv) == 1
    assert _repo_path(srv[0]["source"]) == ROOT / "frontend/dist"
    assert srv[0]["read_only"] is True


def test_nothing_is_sent_outside_unless_the_owner_says_so() -> None:
    assert _dict(_service("backend").get("environment"))["PF_EXTERNAL_PROVIDER_ENABLED"] == "false"
    for name in ("backend", "worker"):
        env = _dict(_service(name).get("environment"))
        assert (env["PF_ENV"], env["PF_PROVIDER_MODE"]) == ("development", "mock"), name


def test_the_redactor_does_not_start_a_thread_per_core_of_the_host() -> None:
    env = _dict(_service("backend").get("environment"))
    assert (env.get("OPENBLAS_NUM_THREADS"), env.get("OMP_NUM_THREADS")) == ("1", "1")


def test_backend_proxy_environment() -> None:
    env = _dict(_service("backend").get("environment"))
    assert env["OPENAI_BASE_URL"] == "https://api.openai.com/v1"
    assert env["PF_EGRESS_PROXY_HOST"] == "egress-gateway:3128"
    assert env["PF_EGRESS_PROXY_AUTH_FILE"] == "/run/secrets/egress_proxy_auth"
    assert env["PF_KEK_KEYFILE"] == "/run/secrets/kek_keyfile"
    # ADR-022: without an owner value nothing priced may be sent.
    assert env["PF_MONTHLY_BUDGET_USD"] == "0"
    no_proxy = set(str(env["NO_PROXY"]).split(","))
    assert {"postgres", "ollama", "stt", "tts"} <= no_proxy
    for name in CORE:
        service_env = _dict(_service(name).get("environment"))
        for key, value in service_env.items():
            assert "@" not in str(value), (name, key)
            assert key.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}, (name, key)


def test_question_socket_is_shared_by_backend_and_worker_in_ram_only() -> None:
    users = {
        name
        for name in CORE
        for volume in _list(_service(name).get("volumes"))
        if _dict(volume).get("target") == "/run/pf-embed"
    }
    assert users == {"backend", "worker"}
    options = _dict(_dict(_dict(CONFIG["volumes"])["embed_socket"])["driver_opts"])
    assert (options["type"], options["device"]) == ("tmpfs", "tmpfs")
    assert "mode=2750" in str(options["o"])


def test_the_embedding_model_is_mounted_into_the_worker_only() -> None:
    mounts = {
        name: _dict(volume)
        for name in CORE
        for volume in _list(_service(name).get("volumes"))
        if _dict(volume).get("target") == "/opt/embedding"
    }
    assert set(mounts) == {"worker"}
    assert mounts["worker"]["read_only"] is True
