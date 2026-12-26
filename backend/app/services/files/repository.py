"""Repository import (Phase 13 D6): from an untrusted zip to code chunks and a map.

Runs only inside the sandbox process. Nothing is written to a disk: members are read into
memory with a limit that does not trust the sizes in the archive. An archive that tries to
leave its directory, or that is over a limit, is refused as a whole; links are dropped. Files
that hold credentials are never read, only their names are reported (C7.3).

File names are content, so they stand in the text of a chunk ("File: src/app.py"), which is
encrypted, and never in its position data, which is not.
"""

from __future__ import annotations

import io
import re
import stat
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import PurePosixPath
from typing import Final

import tree_sitter_bash
import tree_sitter_javascript
import tree_sitter_json
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from app.services.files.chunking import (
    Chunk,
    DocumentLimitError,
    checked,
    chunk_code,
    chunk_lines,
)
from app.services.files.validate import DAMAGED_ARCHIVE

MAX_FILES: Final = 5000
MAX_BYTES: Final = 50 * 1024 * 1024
MAX_DEPTH: Final = 12
MAX_RATIO: Final = 100
#: Everything in the archive, with the directories that are ignored.
MAX_ENTRIES: Final = 100_000
#: A longer text file is generated or data; it would only push the real code aside.
MAX_FILE_BYTES: Final = 1024 * 1024
#: A small file compresses well without being a bomb.
RATIO_FROM_BYTES: Final = 100 * 1024
MAX_MAP_CHARS: Final = 12_000
MAX_REPORTED: Final = 200
_SNIFF: Final = 8192

IGNORED_DIRECTORIES: Final = frozenset(
    {".git", "node_modules", "venv", ".venv", "dist", "build", "__pycache__"}
)
SECRET_FILES: Final = (
    ".env*",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.ppk",
    "*.ovpn",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".htpasswd",
    ".git-credentials",
    "credentials",
    "credentials.*",
    "secrets.*",
    "service-account*.json",
)
LANGUAGES: Final = {
    ".py": Language(tree_sitter_python.language()),
    ".js": Language(tree_sitter_javascript.language()),
    ".jsx": Language(tree_sitter_javascript.language()),
    ".mjs": Language(tree_sitter_javascript.language()),
    ".cjs": Language(tree_sitter_javascript.language()),
    ".ts": Language(tree_sitter_typescript.language_typescript()),
    ".mts": Language(tree_sitter_typescript.language_typescript()),
    ".tsx": Language(tree_sitter_typescript.language_tsx()),
    ".json": Language(tree_sitter_json.language()),
    ".sh": Language(tree_sitter_bash.language()),
    ".bash": Language(tree_sitter_bash.language()),
}
_SYMBOLS: Final = frozenset(
    {
        "function_definition",
        "class_definition",
        "function_declaration",
        "generator_function_declaration",
        "class_declaration",
        "abstract_class_declaration",
        "method_definition",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
    }
)
#: Nodes around a symbol or between a class and its methods.
_AROUND: Final = frozenset({"decorated_definition", "export_statement", "block", "class_body"})
_DRIVE: Final = re.compile(r"^[A-Za-z]:")


class RepositoryRefusedError(Exception):
    """The archive as a whole is refused; `code` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Repository:
    chunks: list[Chunk] = field(default_factory=list)
    #: Paths and their symbols, in the order of the map.
    files: list[tuple[str, list[str]]] = field(default_factory=list)
    secret_files: list[str] = field(default_factory=list)
    secrets: int = 0
    links: int = 0
    skipped: int = 0

    def report(self) -> dict[str, object]:
        """For the user: what was read, and which files were left out."""
        return {
            "files": len(self.files),
            "secret_files": self.secret_files,
            "secrets": self.secrets,
            "links": self.links,
            "skipped": self.skipped,
        }


def safe_path(name: str) -> PurePosixPath:
    """The path of a member; an absolute one or one with `..` ends the import."""
    unified = name.replace("\\", "/")
    path = PurePosixPath(unified)
    if unified.startswith("/") or _DRIVE.match(unified) or ".." in path.parts or "\x00" in name:
        raise RepositoryRefusedError("REPO_UNSAFE_PATH")
    return path


def is_secret(path: PurePosixPath) -> bool:
    name = path.name.casefold()
    return any(fnmatch(name, pattern) for pattern in SECRET_FILES)


def parse(content: bytes) -> Repository:
    found = Repository()
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for path, data in _texts(archive, found):
                _add(found, path, data)
    except DAMAGED_ARCHIVE as exc:
        raise RepositoryRefusedError("REPO_UNREADABLE") from exc
    except DocumentLimitError as exc:
        raise RepositoryRefusedError("REPO_TOO_LARGE") from exc
    if not found.files:
        raise RepositoryRefusedError("REPO_EMPTY")
    overview, rest = _map(found.files)
    found.chunks = checked([overview, *rest, *found.chunks])
    return found


def _wanted(archive: zipfile.ZipFile, found: Repository) -> list[zipfile.ZipInfo]:
    """Every member is checked before the first one is read."""
    infos = archive.infolist()
    if len(infos) > MAX_ENTRIES:
        raise RepositoryRefusedError("REPO_TOO_MANY_FILES")
    wanted: list[zipfile.ZipInfo] = []
    for info in infos:
        path = safe_path(info.filename)
        kind = stat.S_IFMT(info.external_attr >> 16)
        if info.is_dir() or IGNORED_DIRECTORIES.intersection(path.parts[:-1]):
            continue
        if kind not in (0, stat.S_IFREG):
            found.links += 1
            continue
        if len(path.parts) > MAX_DEPTH:
            raise RepositoryRefusedError("REPO_TOO_DEEP")
        if is_secret(path):
            found.secrets += 1
            if len(found.secret_files) < MAX_REPORTED:
                found.secret_files.append(str(path))
            continue
        wanted.append(info)
        if len(wanted) > MAX_FILES:
            raise RepositoryRefusedError("REPO_TOO_MANY_FILES")
    if sum(info.file_size for info in wanted) > MAX_BYTES:
        raise RepositoryRefusedError("REPO_TOO_LARGE")
    return sorted(wanted, key=lambda info: info.filename)


def _texts(archive: zipfile.ZipFile, found: Repository) -> Iterator[tuple[str, str]]:
    left = MAX_BYTES
    for info in _wanted(archive, found):
        with archive.open(info) as member:
            # The archive may lie about its sizes: count what really comes out.
            data = member.read(left + 1)
        left -= len(data)
        if left < 0:
            raise RepositoryRefusedError("REPO_TOO_LARGE")
        if len(data) > max(info.compress_size * MAX_RATIO, RATIO_FROM_BYTES):
            raise RepositoryRefusedError("REPO_DECOMPRESSION_BOMB")
        text = _decoded(data)
        if text is None:
            found.skipped += 1
        else:
            yield str(safe_path(info.filename)), text


def _decoded(data: bytes) -> str | None:
    """The text of a source file; None for binaries, pictures and generated masses."""
    if len(data) > MAX_FILE_BYTES or b"\x00" in data[:_SNIFF]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _add(found: Repository, path: str, text: str) -> None:
    language = LANGUAGES.get(PurePosixPath(path).suffix.lower())
    if language is None:
        pieces, symbols = chunk_lines(text), []
    else:
        pieces, symbols = chunk_code(text, language), outline(text, language)
    found.files.append((path, symbols))
    found.chunks += [Chunk(f"File: {path}\n{piece.text}", piece.meta) for piece in pieces]
    checked(found.chunks)


def outline(text: str, language: Language) -> list[str]:
    """Names of the functions, classes and methods of a file."""
    names: list[str] = []

    def visit(node: Node, prefix: str) -> None:
        for child in node.children:
            if child.type in _AROUND:
                visit(child, prefix)
            elif child.type in _SYMBOLS:
                name = child.child_by_field_name("name")
                if name is None or name.text is None:
                    continue
                full = prefix + name.text.decode("utf-8", "replace")
                names.append(full)
                body = child.child_by_field_name("body")
                if body is not None and "class" in child.type:
                    visit(body, f"{full}.")

    visit(Parser(language).parse(text.encode("utf-8")).root_node, "")
    return names


def _map(files: list[tuple[str, list[str]]]) -> tuple[Chunk, list[Chunk]]:
    """The map that goes with every question, and the rest of it for the search."""
    lines = [f"{path}: {', '.join(symbols)}" if symbols else path for path, symbols in files]
    shown: list[str] = []
    size = 0
    for line in lines:
        size += len(line) + 1
        if size > MAX_MAP_CHARS:
            break
        shown.append(line)
    rest = lines[len(shown) :]
    if rest:
        shown.append(f"[{len(rest)} more files]")
    return Chunk("\n".join(shown), {"map": True}), chunk_lines("\n".join(rest))
