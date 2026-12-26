"""Repository import (Phase 13 D6, D10): attacks, ignored files, secrets by name, map, chunks."""

from __future__ import annotations

import io
import json
import os
import stat
import zipfile
from collections.abc import Mapping
from pathlib import Path

import pytest

from app.core.errors import ApiError
from app.services.files import repository
from app.services.files.repository import RepositoryRefusedError, outline, parse
from app.services.files.validate import check_repository, check_upload
from app.workers.task import main as run_task

CODE = """import os

LIMIT = 3


class Store:
    @property
    def size(self):
        return 1

    async def save(self, row):
        return row


@cached
def load(path):
    return os.stat(path)
"""


def archive(files: Mapping[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in files.items():
            target.writestr(name, content)
    return buffer.getvalue()


def refused(content: bytes) -> str:
    with pytest.raises(RepositoryRefusedError) as caught:
        parse(content)
    return caught.value.code


def test_code_becomes_a_map_and_chunks_with_paths() -> None:
    found = parse(
        archive({"app/src/store.py": CODE, "app/README.md": "# App\nText", "app/web/a.ts": "let a"})
    )
    overview = found.chunks[0]
    assert overview.meta == {"map": True}
    assert "app/src/store.py: Store, Store.size, Store.save, load" in overview.text
    assert "app/README.md" in overview.text.splitlines()
    code = next(chunk for chunk in found.chunks[1:] if "class Store" in chunk.text)
    assert code.text.startswith("File: app/src/store.py\nimport os")
    # File names are content: the position data is not encrypted.
    assert all(set(chunk.meta) <= {"lines", "map"} for chunk in found.chunks)


def test_chunks_break_between_functions() -> None:
    body = "\n".join(f"    value = {n}" for n in range(80))
    text = "\n".join(f"def part_{n}():\n{body}\n" for n in range(4))
    chunks = parse(archive({"long.py": text})).chunks[1:]
    assert len(chunks) == 4
    assert all(chunk.text.split("\n")[1].startswith("def part_") for chunk in chunks)


@pytest.mark.parametrize(
    ("suffix", "text", "names"),
    [
        (
            ".ts",
            "export class A { run() {} }\ninterface B {}\nenum C {}\n",
            ["A", "A.run", "B", "C"],
        ),
        (".js", "function f() {}\nexport default class G { h() {} }\n", ["f", "G", "G.h"]),
        (".sh", "start() { ls; }\n", ["start"]),
    ],
)
def test_outline(suffix: str, text: str, names: list[str]) -> None:
    assert outline(text, repository.LANGUAGES[suffix]) == names


# -- attacks -------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["../evil.py", "a/../../evil.py", "/etc/passwd", "C:/evil.py", "a\\..\\..\\evil.py"]
)
def test_a_path_out_of_the_archive_refuses_everything(name: str) -> None:
    assert refused(archive({"good.py": "x = 1", name: "x"})) == "REPO_UNSAFE_PATH"


def test_links_are_dropped() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        target.writestr("good.py", "x = 1")
        for name, kind in (("link", stat.S_IFLNK), ("pipe", stat.S_IFIFO)):
            info = zipfile.ZipInfo(name)
            info.external_attr = (kind | 0o777) << 16
            target.writestr(info, "/etc/passwd")
    found = parse(buffer.getvalue())
    assert (found.links, [path for path, _ in found.files]) == (2, ["good.py"])
    assert not any("/etc/passwd" in chunk.text for chunk in found.chunks)


def test_a_zip_bomb_is_refused() -> None:
    assert refused(archive({"a.txt": b"a" * 40_000_000})) == "REPO_DECOMPRESSION_BOMB"
    many = {f"{n}.txt": b"a" * 6_000_000 for n in range(10)}
    assert refused(archive(many)) == "REPO_TOO_LARGE"


def test_an_archive_that_lies_about_its_size_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    content = archive({"a.py": "x = 1\n" * 2000})
    monkeypatch.setattr(repository, "MAX_BYTES", 5000)
    # The declared size is changed in both headers, so only the count while reading can help.
    size = (12_000).to_bytes(4, "little")
    assert content.count(size) == 2
    assert refused(content.replace(size, (10).to_bytes(4, "little"))) in (
        "REPO_TOO_LARGE",
        "REPO_UNREADABLE",
    )


def test_too_many_files_and_too_deep() -> None:
    assert refused(archive({f"{n}.py": "" for n in range(6000)})) == "REPO_TOO_MANY_FILES"
    assert refused(archive({"/".join("d" * 12) + "/a.py": "x"})) == "REPO_TOO_DEEP"
    assert parse(archive({"/".join("d" * 11) + "/a.py": "x"})).files


@pytest.mark.parametrize(
    "content", [b"", b"no archive", archive({}), archive({"a.png": b"\x00" * 9})]
)
def test_nothing_to_read(content: bytes) -> None:
    assert refused(content) in ("REPO_UNREADABLE", "REPO_EMPTY")


def test_ignored_files_are_not_counted_and_not_read() -> None:
    ignored = {f"node_modules/p/{n}.js": "function nope() {}" for n in range(5001)}
    binary: dict[str, str | bytes] = {
        "logo.png": b"\x89PNG\x00",
        "big.sql": os.urandom(700_000).hex(),
    }
    found = parse(
        archive({**ignored, **binary, ".git/config": "url", "venv/x.py": "", "a.py": "x"})
    )
    assert [path for path, _ in found.files] == ["a.py"]
    assert found.skipped == 2


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        "app/.env.production",
        "server.pem",
        "TLS.KEY",
        "id_rsa",
        "aws/credentials",
        "secrets.yaml",
        ".npmrc",
        "keys/service-account-prod.json",
    ],
)
def test_files_with_credentials_are_reported_by_name_only(name: str) -> None:
    found = parse(archive({name: "TOKEN=do-not-read-me", "a.py": "x = 1"}))
    assert (found.secret_files, found.secrets) == ([name], 1)
    assert "do-not-read-me" not in json.dumps([chunk.text for chunk in found.chunks])
    assert name not in found.chunks[0].text


# -- the way in ----------------------------------------------------------------


def test_only_the_import_accepts_a_zip() -> None:
    content = archive({"a.py": "x = 1"})
    assert check_repository(content).mime == "application/zip"
    with pytest.raises(ApiError) as caught:
        check_upload(content, detect=lambda _: "application/zip")
    assert caught.value.code == "FILE_TYPE_REJECTED"
    for bad in (b"", b"%PDF-1.7", archive({"word/document.xml": "<x/>"})):
        with pytest.raises(ApiError):
            check_repository(bad)


@pytest.mark.parametrize("hostile", [False, True])
def test_the_sandbox_task_writes_a_result(
    hostile: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "input").write_bytes(archive({"../x.py" if hostile else "x.py": "x = 1"}))
    payload = {"input": str(tmp_path / "input"), "output": str(tmp_path)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert run_task(["--kind", "repository"]) == 0
    result = json.loads((tmp_path / "repository.json").read_text(encoding="utf-8"))
    assert result["refused"] == ("REPO_UNSAFE_PATH" if hostile else None)
    assert bool(result["chunks"]) is not hostile


def test_a_damaged_archive_is_refused_with_a_reason() -> None:
    """Found by fuzzing: the standard library raises more than BadZipFile."""
    content = archive({"src/app.py": CODE * 20})
    start = content.index(b"src/app.py") + len(b"src/app.py")
    assert refused(content[:start] + b"\xff" * 8 + content[start + 8 :]) == "REPO_UNREADABLE"
    # The directory says that the member starts before the file does.
    directory = content.index(b"PK\x01\x02")
    assert refused(content[:20] + content[directory:]) == "REPO_UNREADABLE"
