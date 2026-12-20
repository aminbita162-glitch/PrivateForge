"""Network probe for tests/net/egress_test.sh (stdlib only; images contain no curl).

Fed on stdin: ``python - <command> <args...>``. Prints one JSON object
{"check": ..., "outcome": ..., "detail": ...}. Never prints credentials.

Commands
  tcp HOST PORT                 plain TCP connect (DNS via the system resolver)
  tls HOST PORT                 TCP + verified TLS handshake (SNI HOST)
  resolve NAME                  system resolver lookup
  tcp6 ADDR PORT                IPv6 TCP connect
  proxy PHOST PPORT TARGET MODE [AUTH_FILE] [--tls]
                                CONNECT TARGET (host:port) through the proxy;
                                MODE none|wrong|file; --tls does a verified TLS
                                handshake through an established tunnel (no request)
  dns SERVER NAME               raw UDP DNS A query to SERVER:53 (rcode + answer chain)
"""

from __future__ import annotations

import base64
import json
import secrets
import socket
import ssl
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

TIMEOUT_S: Final = 5.0
RCODES: Final = {
    0: "NOERROR",
    1: "FORMERR",
    2: "SERVFAIL",
    3: "NXDOMAIN",
    4: "NOTIMP",
    5: "REFUSED",
}


def _emit(check: str, outcome: str, detail: str = "") -> None:
    sys.stdout.write(json.dumps({"check": check, "outcome": outcome, "detail": detail}) + "\n")


def _err(exc: BaseException) -> str:
    if isinstance(exc, socket.gaierror):
        return f"gaierror:{exc.errno}"
    if isinstance(exc, TimeoutError | socket.timeout):
        return "timeout"
    if isinstance(exc, OSError) and exc.errno is not None:
        return f"oserror:{exc.errno}"
    return type(exc).__name__


def tcp(host: str, port: int) -> tuple[str, str]:
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT_S):
            return "CONNECTED", ""
    except OSError as exc:
        return "BLOCKED", _err(exc)


def tls(host: str, port: int) -> tuple[str, str]:
    context = ssl.create_default_context()
    try:
        with (
            socket.create_connection((host, port), timeout=TIMEOUT_S) as raw,
            context.wrap_socket(raw, server_hostname=host) as tls_sock,
        ):
            return "TLS_OK", tls_sock.version() or ""
    except ssl.SSLError as exc:
        return "TLS_FAILED", type(exc).__name__
    except OSError as exc:
        return "BLOCKED", _err(exc)


def resolve(name: str) -> tuple[str, str]:
    try:
        infos = socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        return "UNRESOLVED", _err(exc)
    return "RESOLVED", str(len(infos))


def tcp6(addr: str, port: int) -> tuple[str, str]:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
            sock.settimeout(TIMEOUT_S)
            sock.connect((addr, port))
            return "CONNECTED", ""
    except OSError as exc:
        return "BLOCKED", _err(exc)


def _proxy_auth_header(mode: str, auth_file: str | None) -> bytes:
    if mode == "none":
        return b""
    if mode == "wrong":
        user_pass = "backend:" + secrets.token_hex(16)
    elif mode == "file" and auth_file:
        user_pass = Path(auth_file).read_text(encoding="ascii").strip()
    else:
        msg = "unknown auth mode"
        raise ValueError(msg)
    token = base64.b64encode(user_pass.encode("ascii"))
    return b"Proxy-Authorization: Basic " + token + b"\r\n"


@dataclass(frozen=True)
class ProxyCheck:
    proxy_host: str
    proxy_port: int
    target: str
    mode: str
    auth_file: str | None
    do_tls: bool


def proxy(check: ProxyCheck) -> tuple[str, str]:
    target = check.target
    host, _, port_text = target.rpartition(":")
    request = (
        f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n".encode("ascii")
        + _proxy_auth_header(check.mode, check.auth_file)
        + b"\r\n"
    )
    do_tls = check.do_tls
    try:
        raw = socket.create_connection((check.proxy_host, check.proxy_port), timeout=TIMEOUT_S)
    except OSError as exc:
        return "PROXY_UNREACHABLE", _err(exc)
    with raw:
        raw.sendall(request)
        head = b""
        while b"\r\n\r\n" not in head and len(head) < 65536:
            chunk = raw.recv(4096)
            if not chunk:
                break
            head += chunk
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = status_line.split(" ")
        status = parts[1] if len(parts) > 1 else "none"
        if status != "200" or not do_tls:
            return f"HTTP_{status}", ""
        context = ssl.create_default_context()
        try:
            with context.wrap_socket(raw, server_hostname=host) as tls_sock:
                return "TUNNEL_TLS_OK", f"{tls_sock.version()} port {port_text}"
        except (ssl.SSLError, OSError) as exc:
            return "TUNNEL_TLS_FAILED", _err(exc)


def build_query(name: str, query_id: int) -> bytes:
    header = struct.pack("!HHHHHH", query_id, 0x0100, 1, 0, 0, 0)
    labels = b"".join(
        bytes([len(label)]) + label.encode("ascii") for label in name.strip(".").split(".")
    )
    return header + labels + b"\x00" + struct.pack("!HH", 1, 1)


def _read_name(packet: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    end = -1
    for _ in range(128):
        length = packet[offset]
        if length & 0xC0 == 0xC0:
            if end < 0:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | packet[offset + 1]
            continue
        if length == 0:
            offset += 1
            break
        labels.append(packet[offset + 1 : offset + 1 + length].decode("ascii"))
        offset += 1 + length
    return ".".join(labels).lower(), (end if end >= 0 else offset)


def parse_response(packet: bytes, query_id: int) -> dict[str, object]:
    rid, flags, qdcount, ancount, _ns, _ar = struct.unpack("!HHHHHH", packet[:12])
    if rid != query_id:
        msg = "response id mismatch"
        raise ValueError(msg)
    offset = 12
    for _ in range(qdcount):
        _qname, offset = _read_name(packet, offset)
        offset += 4
    names: list[str] = []
    a_records = 0
    cnames = 0
    for _ in range(ancount):
        owner, offset = _read_name(packet, offset)
        rtype, _rclass, _ttl, rdlength = struct.unpack("!HHIH", packet[offset : offset + 10])
        offset += 10
        if owner not in names:
            names.append(owner)
        if rtype == 5:
            cnames += 1
            target, _ = _read_name(packet, offset)
            if target not in names:
                names.append(target)
        elif rtype == 1:
            a_records += 1
        offset += rdlength
    return {
        "rcode": RCODES.get(flags & 0x000F, str(flags & 0x000F)),
        "a": a_records,
        "cname": cnames,
        "names": names,
    }


def dns(server: str, name: str) -> tuple[str, str]:
    query_id = secrets.randbelow(0xFFFF)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(TIMEOUT_S)
        try:
            sock.sendto(build_query(name, query_id), (server, 53))
            packet, _ = sock.recvfrom(4096)
        except OSError as exc:
            return "NO_ANSWER", _err(exc)
    result = parse_response(packet, query_id)
    return str(result["rcode"]), json.dumps(result, sort_keys=True)


def main(argv: list[str]) -> int:
    if not argv:
        _emit("usage", "ERROR", "no command")
        return 2
    command, args = argv[0], argv[1:]
    if command == "tcp":
        outcome, detail = tcp(args[0], int(args[1]))
    elif command == "tls":
        outcome, detail = tls(args[0], int(args[1]))
    elif command == "resolve":
        outcome, detail = resolve(args[0])
    elif command == "tcp6":
        outcome, detail = tcp6(args[0], int(args[1]))
    elif command == "proxy":
        do_tls = "--tls" in args
        rest = [a for a in args if a != "--tls"]
        auth_file = rest[4] if len(rest) > 4 else None
        outcome, detail = proxy(
            ProxyCheck(rest[0], int(rest[1]), rest[2], rest[3], auth_file, do_tls)
        )
    elif command == "dns":
        outcome, detail = dns(args[0], args[1])
    else:
        _emit(command, "ERROR", "unknown command")
        return 2
    _emit(command, outcome, detail)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
