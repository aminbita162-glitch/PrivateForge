"""Loading, versioning and hashing of the detection rules."""

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Final, Literal

import regex
import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.services.privacy.normalize import normalize

POLICY_VERSION: Final = "1"
RULES_DIR: Final = Path(__file__).parent / "rules"


class Rule(BaseModel):
    """One detection rule as written in a rules file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    kind: str = Field(pattern=r"^(?:[a-z][a-z0-9_]{1,31}|[A-Z]{2,16})$")
    span_class: Literal["S", "P"] = Field(alias="class")
    layer: Literal["signature", "persian", "cue"] = "signature"
    view: Literal["text", "skeleton", "numeric"] = "skeleton"
    pattern: str = Field(min_length=1)
    check: (
        Literal[
            "assigned_value",
            "cue_value",
            "national_id",
            "iranian_phone",
            "card",
            "iban",
            "phone",
            "name",
        ]
        | None
    ) = None


class RuleFile(BaseModel):
    """Content of one rules file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = Field(ge=1)
    rules: tuple[Rule, ...] = ()
    terms: dict[str, tuple[str, ...]] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CompiledRule:
    """A rule together with its compiled pattern."""

    rule: Rule
    pattern: regex.Pattern[str]


@dataclass(frozen=True, slots=True)
class RuleSet:
    """All rules in load order and the hash of their canonical content."""

    rules: tuple[CompiledRule, ...]
    terms: dict[str, frozenset[str]]
    ruleset_hash: str

    def of_class(self, span_class: Literal["S", "P"]) -> tuple[CompiledRule, ...]:
        """Return the rules of one class."""
        return tuple(item for item in self.rules if item.rule.span_class == span_class)

    def of_layer(self, layer: Literal["signature", "persian", "cue"]) -> tuple[CompiledRule, ...]:
        """Return the rules of one detection layer."""
        return tuple(item for item in self.rules if item.rule.layer == layer)


def load_ruleset(directory: Path = RULES_DIR) -> RuleSet:
    """Read, validate and compile every rules file of a directory."""
    files = {
        path.name: RuleFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        for path in sorted(directory.glob("*.yaml"))
    }
    rules = [rule for content in files.values() for rule in content.rules]
    if not rules:
        message = "no detection rules found"
        raise ValueError(message)
    if len({rule.id for rule in rules}) != len(rules):
        message = "duplicate rule id"
        raise ValueError(message)
    terms: dict[str, frozenset[str]] = {}
    for content in files.values():
        for name, words in content.terms.items():
            terms[name] = terms.get(name, frozenset()) | {normalize(word).text for word in words}
    canonical = json.dumps(
        {name: content.model_dump(by_alias=True) for name, content in files.items()},
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    return RuleSet(
        rules=tuple(CompiledRule(rule, regex.compile(rule.pattern)) for rule in rules),
        terms=terms,
        ruleset_hash=hashlib.sha256(canonical.encode("ascii")).hexdigest(),
    )


@lru_cache(maxsize=1)
def default_ruleset() -> RuleSet:
    """Return the rules shipped with the application."""
    return load_ruleset()
