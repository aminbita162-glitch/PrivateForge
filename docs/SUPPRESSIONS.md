# Lint/type suppressions register (R-012)

Every suppression must be single-line, name the rule id, carry a one-line
justification on the same line and be listed here. Blanket suppressions are
forbidden.

| File:line | Rule id | Justification | Phase |
| --- | --- | --- | --- |
| backend/pyproject.toml `[tool.ruff.lint.per-file-ignores]` `tests/**` | S101 | pytest assertions are plain `assert` statements | 2 |
| backend/pyproject.toml `[tool.ruff.lint.per-file-ignores]` `tests/**` | PLR2004 | tests compare literal HTTP status codes and counts | 2 |
| backend/pyproject.toml `[tool.pytest.ini_options] filterwarnings` | DeprecationWarning "The opentelemetry._logs module is deprecated" | third-party import-time warning inside opentelemetry-api (KG-004) | 2 |

No inline suppressions (noqa, type: ignore, eslint-disable, ts-ignore) exist.
