# Lint/type suppressions register (R-012)

Every suppression must be single-line, name the rule id, carry a one-line
justification on the same line and be listed here. Blanket suppressions are
forbidden. `scripts/check_docs.sh` fails for a file that has one and is not listed.

| File:line | Rule id | Justification | Phase |
| --- | --- | --- | --- |
| backend/pyproject.toml `[tool.ruff.lint.per-file-ignores]` `tests/**` | S101 | pytest assertions are plain `assert` statements | 2 |
| backend/pyproject.toml `[tool.ruff.lint.per-file-ignores]` `tests/**` | PLR2004 | tests compare literal HTTP status codes and counts | 2 |
| backend/pyproject.toml `[tool.ruff.lint.per-file-ignores]` `tests/core/crypto/test_unlock.py` | S103 | the negative test deliberately sets a permissive directory mask (0o750) to prove `check_socket_dir` refuses it | 5 |
| backend/pyproject.toml `[tool.pytest.ini_options] filterwarnings`; tests/pytest.ini `filterwarnings` (Phase 6: tests/db and tests/auth import the app) | DeprecationWarning "The opentelemetry._logs module is deprecated" | third-party import-time warning inside opentelemetry-api (KG-004) | 2 |
| backend/app/db/pgtypes.py:28, pgtypes.py:43 | ANN401 | `**kw: Any` is the signature of the sqlalchemy UserDefinedType.get_col_spec supertype being overridden | 4 |
| backend/app/api/v1/health.py:41 | BLE001 | fail-closed health probe: every connection failure, of any exception type, is reported as "down" | 4 |
| frontend/eslint.config.js `ignores` `vendor/`, `src/lib/qr/qrcodegen.js` | - | vendored upstream code (frontend/vendor/qrcodegen.ts and its tsc emission) ships with its own toolchain and license header; hand-written declarations live in src/lib/qr/qrcodegen.d.ts (KG-030) | 8 |
| frontend/eslint.config.js `files: ["public/sw.js"]` extends disableTypeChecked + globals | no-undef | the service worker is plain JavaScript in the ServiceWorkerScope global scope, shipped verbatim (D6) | 8 |
| frontend/eslint.config.js `files: ["src/lib/storage.ts"]` repeats `no-restricted-syntax` without the storage ban | no-restricted-syntax | the preference store is the single sanctioned localStorage user; every other file is banned (D1, R-064) | 8 |
| backend/app/workers/sandbox.py:98 | S603 | the sandbox spawns a fixed argv built from constants; the stdin payload is worker-controlled, never owner input | 12 |
| backend/app/workers/ocr.py:78 | S603 | tesseract runs with a constant argument list and its own deadline (R-065) | 12 |
| backend/app/workers/ocr.py:128 | BLE001 | every failure inside the third-party engine is an OCR failure, which blocks the picture | 12 |
| backend/tests/chat/test_attachments.py:60 | PLR0913 | the test helper describes one files row in one call | 12 |
| backend/app/workers/queue.py:182 | BLE001 | fail-closed crash handler: every handler failure of any type sends the job to ERROR and keeps the queue alive | 12 |
| backend/app/workers/rlimit.py:55 | S606 | the bootstrap execs the worker-built argv (constant task module or test code), never owner input | 12 |
| backend/app/services/export/age.py:63 | S603 | age is started by its full path without a shell; the only variable argument is the path of the archive that the operator names | 16 |
| backend/tests/chat/test_attachments.py:373 | assignment | the test puts a scripted local provider in the place of the real one | 12 |
| backend/tests/files/test_process.py:206, test_process.py:275 | index, assignment | the tests damage a report of the sandbox and break the redactor on purpose | 12 |
| backend/tests/providers/test_openai_adapter.py:140 | arg-type | the negative test passes the wrong type to prove that it is refused | 12 |
| tests/chat/test_files_sql.py:171 | union-attr | the test points the attachments to the scratch directory of the vault | 12 |
| tests/fuzz/fuzz_parsers.py:245 | BLE001 | the sandbox turns every error of a parser into the status ERROR, so the fuzz target does the same | 17 |

No blanket suppressions exist.
