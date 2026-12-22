#!/usr/bin/env python3
"""Generate the TypeScript client types from the backend OpenAPI schema (ADD-17).

Reads frontend/src/lib/api/openapi.json and writes frontend/src/lib/api/schema.ts.
Deterministic: schemas, properties and paths are emitted in sorted order, so a
regeneration with an unchanged backend produces a byte-identical file.

Usage: gen_client.py [--check]
  --check  diff the rendered module against the committed file, exit 1 on drift.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_JSON = ROOT / "frontend" / "src" / "lib" / "api" / "openapi.json"
SCHEMA_TS = ROOT / "frontend" / "src" / "lib" / "api" / "schema.ts"
BANNER = "// GENERATED FILE -- do not edit. Regenerate with scripts/gen_client.sh (ADD-17)."

_SCALARS: dict[str, str] = {
    "string": "string",
    "integer": "number",
    "number": "number",
    "boolean": "boolean",
    "null": "null",
}


def _name(schema_name: str) -> str:
    """Schema name -> a valid TS identifier (dots and dashes become underscores)."""
    cleaned = re.sub(r"[^0-9a-zA-Z_]", "_", schema_name)
    if cleaned[0].isdigit():
        cleaned = f"_{cleaned}"
    return cleaned


def _literal(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value)
    return str(value)


def _union(schema: dict[str, Any]) -> str | None:
    """const / enum / anyOf / oneOf rendered as a union, else None."""
    if "const" in schema:
        return _literal(schema["const"])
    values = schema.get("enum")
    if isinstance(values, list):
        return " | ".join(_literal(v) for v in values)
    for key in ("anyOf", "oneOf"):
        parts = schema.get(key)
        if isinstance(parts, list) and parts:
            return " | ".join(_type_of(part) for part in parts)
    return None


def _array_type(schema: dict[str, Any]) -> str:
    items = schema.get("items")
    if isinstance(items, dict):
        return f"{_type_of(items)}[]"
    prefix = schema.get("prefixItems")
    if isinstance(prefix, list):
        inner = " | ".join(_type_of(part) for part in prefix)
        return f"({inner})[]"
    return "unknown[]"


def _type_of(schema: dict[str, Any]) -> str:
    """OpenAPI (3.1) schema fragment -> TypeScript type expression."""
    if "$ref" in schema:
        return _name(str(schema["$ref"]).rsplit("/", 1)[-1])
    return _plain_type(schema)


def _plain_type(schema: dict[str, Any]) -> str:
    union = _union(schema)
    if union is not None:
        return union
    kind = schema.get("type")
    if kind == "array":
        return _array_type(schema)
    if not isinstance(kind, str):
        return "unknown"
    if kind in _SCALARS:
        return _SCALARS[kind]
    add = schema.get("additionalProperties")
    if isinstance(add, dict):
        return f"Record<string, {_type_of(add)}>"
    return "Record<string, unknown>"


def _interface(name: str, schema: dict[str, Any]) -> list[str]:
    required = set(schema.get("required", []))
    lines = [f"export interface {_name(name)} {{"]
    for prop in sorted(schema.get("properties", {})):
        ts_type = _type_of(schema["properties"][prop])
        optional = "?" if prop not in required else ""
        lines.append(f"  {prop}{optional}: {ts_type};")
    lines.append("}")
    return lines


def generate(document: dict[str, Any]) -> str:
    """Render the whole TypeScript module for an OpenAPI document."""
    schemas = document.get("components", {}).get("schemas", {})
    out = [BANNER, ""]
    for schema_name in sorted(schemas):
        schema = schemas[schema_name]
        if schema.get("type") == "object":
            out.extend(_interface(schema_name, schema))
        else:
            out.append(f"export type {_name(schema_name)} = {_type_of(schema)};")
        out.append("")
    out.append("export const ROUTE_PATHS = [")
    for path in sorted(document.get("paths", {})):
        out.append(f"  {json.dumps(path)},")
    out.append("] as const;")
    out.append("")
    out.append("export type RoutePath = (typeof ROUTE_PATHS)[number];")
    out.append("")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if schema.ts is stale")
    args = parser.parse_args()

    document = json.loads(SCHEMA_JSON.read_text(encoding="utf-8"))
    rendered = generate(document)

    if args.check:
        current = SCHEMA_TS.read_text(encoding="utf-8") if SCHEMA_TS.exists() else ""
        if current != rendered:
            stale = "FAIL: frontend/src/lib/api/schema.ts is stale;"
            sys.stderr.write(f"{stale} run scripts/gen_client.sh\n")
            return 1
        sys.stdout.write("PASS: generated client matches the backend OpenAPI\n")
        return 0

    SCHEMA_TS.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_TS.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
