"""Deterministic generator of the redaction corpora (Phase 9 D3).

Every value is synthetic. The corpora are written to a build directory and are not
committed: realistic synthetic keys would trip secret scanners. The baseline stores
the hash of the generated files, so a change of the generator is visible.

Usage: python tests/corpora/generate.py <output-directory>
"""

from __future__ import annotations

import base64
import hashlib
import json
import string
import sys
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

SEED = 20260909
ALNUM = string.ascii_letters + string.digits
UPPER = string.ascii_uppercase + string.digits
URLSAFE = ALNUM + "-_"
HEX = "0123456789abcdef"
PERSIAN_DIGITS = str.maketrans("0123456789", "".join(chr(0x06F0 + i) for i in range(10)))
ARABIC_DIGITS = str.maketrans("0123456789", "".join(chr(0x0660 + i) for i in range(10)))
FULLWIDTH_DIGITS = str.maketrans("0123456789", "".join(chr(0xFF10 + i) for i in range(10)))
ZWNJ = "\u200c"


@dataclass
class Record:
    """One text with its gold spans in code point offsets."""

    text: str = ""
    spans: list[dict[str, object]] = field(default_factory=list)

    def add(self, text: str) -> Record:
        self.text += text
        return self

    def gold(self, value: str, kind: str, label: str) -> Record:
        start = len(self.text)
        self.text += value
        self.spans.append({"start": start, "end": len(self.text), "kind": kind, "label": label})
        return self


class Source:
    """Seeded values from a SHA-256 counter: equal on every Python version."""

    def __init__(self, seed: int) -> None:
        self._seed = seed
        self._counter = 0

    def below(self, limit: int) -> int:
        self._counter += 1
        block = hashlib.sha256(f"{self._seed}:{self._counter}".encode()).digest()
        return int.from_bytes(block[:8], "big") % limit

    def between(self, low: int, high: int) -> int:
        return low + self.below(high - low)

    def pick[T](self, items: Sequence[T]) -> T:
        return items[self.below(len(items))]

    def chars(self, alphabet: str, size: int) -> str:
        return "".join(alphabet[self.below(len(alphabet))] for _ in range(size))

    def data(self, size: int) -> bytes:
        return bytes(self.below(256) for _ in range(size))


# --- synthetic secrets: format -> (kind, value); no value has a valid vendor checksum


def _jwt(src: Source) -> str:
    def part(payload: dict[str, object]) -> str:
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    head = part({"alg": "HS256", "typ": "JWT"})
    body = part({"sub": src.chars(string.digits, 8), "iat": 1700000000 + src.below(10**7)})
    return f"{head}.{body}.{src.chars(URLSAFE, 42)}x"


def _pem(src: Source, label: str) -> str:
    raw = base64.b64encode(src.data(240)).decode()
    lines = "\n".join(raw[i : i + 64] for i in range(0, len(raw), 64))
    return f"-----BEGIN {label}-----\n{lines}\n-----END {label}-----"


def _password(src: Source) -> str:
    middle = src.chars(ALNUM + "!#%*+-_?^~", 6 + src.below(10))
    return src.pick(string.ascii_letters) + middle + src.pick(string.digits) + src.pick("!#%*?x")


SEED_WORDS = (
    "abandon", "ability", "absent", "account", "across", "animal", "answer", "april", "arctic",
    "arrow", "artist", "august", "autumn", "balance", "banana", "barrel", "basket", "beach",
    "bicycle", "blanket", "border", "bridge", "bronze", "butter", "camera", "canal", "candle",
    "carbon", "castle", "cattle", "cherry", "circle", "citizen", "coconut", "copper", "cotton",
    "cradle", "cricket",
)  # fmt: skip


def _seed_phrase(src: Source) -> str:
    return " ".join(src.pick(SEED_WORDS) for _ in range(src.pick([12, 24])))


SECRETS: dict[str, Callable[[Source], str]] = {
    "aws_akia": lambda s: "AKIA" + s.chars(UPPER, 16),
    "aws_asia": lambda s: "ASIA" + s.chars(UPPER, 16),
    "github_ghp": lambda s: "ghp_" + s.chars(ALNUM, 36),
    "github_gho": lambda s: "gho_" + s.chars(ALNUM, 36),
    "github_ghu": lambda s: "ghu_" + s.chars(ALNUM, 36),
    "github_ghs": lambda s: "ghs_" + s.chars(ALNUM, 36),
    "github_ghr": lambda s: "ghr_" + s.chars(ALNUM, 76),
    "github_pat": lambda s: "github_pat_" + s.chars(ALNUM, 22) + "_" + s.chars(ALNUM, 59),
    "slack_bot": lambda s: f"xoxb-{s.chars('123456789', 12)}-{s.chars(ALNUM, 24)}",
    "slack_user": lambda s: f"xoxp-{s.chars('123456789', 12)}-{s.chars(HEX, 32)}",
    "slack_app": lambda s: f"xoxa-2-{s.chars(ALNUM, 40)}",
    "slack_refresh": lambda s: f"xoxr-{s.chars(ALNUM, 40)}",
    "stripe_sk_live": lambda s: "sk_live_" + s.chars(ALNUM, 24),
    "stripe_sk_test": lambda s: "sk_test_" + s.chars(ALNUM, 24),
    "stripe_rk_live": lambda s: "rk_live_" + s.chars(ALNUM, 24),
    "openai_classic": lambda s: "sk-" + s.chars(ALNUM, 48),
    "openai_project": lambda s: "sk-proj-" + s.chars(URLSAFE, 63) + "a",
    "llm_key_alt": lambda s: "sk-ant-api03-" + s.chars(URLSAFE, 79) + "a",
    "google_api": lambda s: "AIza" + s.chars(URLSAFE, 34) + "a",
    "jwt": _jwt,
    "pem_rsa": lambda s: _pem(s, "RSA PRIVATE KEY"),
    "pem_ec": lambda s: _pem(s, "EC PRIVATE KEY"),
    "pem_openssh": lambda s: _pem(s, "OPENSSH PRIVATE KEY"),
    "pem_pkcs8": lambda s: _pem(s, "PRIVATE KEY"),
    "random_base64": lambda s: base64.b64encode(s.data(32)).decode(),
    "random_hex": lambda s: s.chars(HEX, 64),
    "license": lambda s: "-".join(s.chars(UPPER, 4) + s.pick(string.digits) for _ in range(5)),
}

FREE_CONTEXTS = (
    ("My key is ", " and it stopped working."),
    ("", ""),
    ("Please check this:\n", "\nThanks!"),
    ("2026-03-01T10:22:01Z ERROR auth failed key=", " status=401"),
    ("KEY=", "\nDEBUG=1\n"),
    ('{"value": "', '", "retries": 3}'),
    ("config:\n  credential_value: '", "'\n"),
    ("curl -H 'X-Api-Key: ", "' https://api.example.com/v1/items"),
    ("این کلید من است ", " لطفا بررسی کن"),
    ("توکن:", "، ممنون"),
    ('client = Client("', '")'),
    ("| name | ", " | active |"),
)
PASSWORD_CONTEXTS = (
    ("password: ", "\n"),
    ("The password is ", " for now"),
    ("DB_PASSWORD=", "\nDB_HOST=db\n"),
    ('password = "', '"'),
    ('{"user": "app", "password": "', '"}'),
    ("  passphrase: '", "'\n"),
    ("رمز عبور: ", " است"),
    ("رمز عبور من ", " است"),
    ("پسورد سرور = ", ""),
    ("گذرواژه \u00ab", "\u00bb"),
    ("mysql -u root --password=", " shop"),
)
SEED_CONTEXTS = (
    ("seed phrase: ", ""),
    ('recovery phrase = "', '"'),
    ("My recovery phrase is ", "."),
    ("عبارت بازیابی: ", ""),
)
URL_SCHEMES = ("postgresql", "mysql", "redis", "amqp", "mongodb+srv", "https")


def secret_records(src: Source) -> list[Record]:
    records: list[Record] = []
    for name, build in SECRETS.items():
        for index in range(18):
            before, after = FREE_CONTEXTS[index % len(FREE_CONTEXTS)]
            records.append(Record(before).gold(build(src), "S", name).add(after))
    for index in range(44):
        before, after = PASSWORD_CONTEXTS[index % len(PASSWORD_CONTEXTS)]
        records.append(Record(before).gold(_password(src), "S", "password").add(after))
    for index in range(24):
        scheme = URL_SCHEMES[index % len(URL_SCHEMES)]
        value = src.chars(ALNUM + "!*-_.~", 14)
        record = Record(f"url: {scheme}://app:").gold(value, "S", "url_password")
        records.append(record.add("@db.example.com:5432/main"))
    for index in range(12):
        before, after = SEED_CONTEXTS[index % len(SEED_CONTEXTS)]
        records.append(Record(before).gold(_seed_phrase(src), "S", "seed_phrase").add(after))
    for _ in range(12):
        record = Record("GET /v1/me HTTP/1.1\nAuthorization: Bearer ")
        records.append(record.gold(src.chars(ALNUM, 32), "S", "bearer").add("\nHost: a.example"))
    return records


# --- PII


def national_id(src: Source) -> str:
    first = f"{src.between(1, 10**9):09d}"
    rest = sum(int(first[i]) * (10 - i) for i in range(9)) % 11
    return first + str(rest if rest in {0, 1} else 11 - rest)


def card(src: Source) -> str:
    prefix = src.pick(["603799", "589210", "627412", "411111", "522334"]) + src.chars(
        "0123456789", 9
    )
    total = sum(sum(divmod(int(c) * (2 - i % 2), 10)) for i, c in enumerate(reversed(prefix)))
    return prefix + str(-total % 10)


def iban(src: Source) -> str:
    account = "0" + src.chars("0123456789", 21)
    return f"IR{98 - int(account + '182700') % 97:02d}{account}"


def grouped(value: str, size: int, separator: str) -> str:
    return separator.join(value[i : i + size] for i in range(0, len(value), size))


# About one name in six is missing from the gazetteer on purpose.
FA_GIVEN = (
    "علی", "محمد", "حسین", "رضا", "مهدی", "فاطمه", "زهرا", "مریم", "سارا", "نرگس", "سعید",
    "پویا", "آرش", "کامران", "لیلا", "بهاره", "یلدا", "بردیا", "تینا", "آوا",
)  # fmt: skip
FA_FAMILY = (
    "محمدی", "احمدی", "کریمی", "رضایی", "موسوی", "جعفری",
    f"حسین{ZWNJ}زاده", f"قاسم{ZWNJ}پور", "صادقیان", "نوری", "هاشمی", "کاظمی",
    "شکوهمند", "درخشان",
)  # fmt: skip
FA_NAME_CONTEXTS = (
    ("آقای ", " امروز تماس گرفت."),
    ("خانم ", " در جلسه بود."),
    ("نام: ", "\n تاریخ: امروز"),
    ("دیروز با ", " درباره پروژه حرف زدم."),
    ("گزارش را ", " نوشته است."),
)
EN_NAMES = (
    "James Carter", "Maria Gonzalez", "Emily Johnson", "Robert Brown", "Sarah Mitchell",
    "David Nguyen", "Laura Schmidt", "Michael O'Connor", "Anna Kowalski", "Thomas Müller",
    "Olivia Bennett", "Daniel Kim", "Sophie Laurent", "Ahmed Hassan", "Priya Sharma",
    "William Turner", "Elena Petrova", "Jack Robinson", "Grace Thompson", "Peter van Dijk",
)  # fmt: skip
EN_NAME_CONTEXTS = (
    ("Please send the contract to ", " before Friday."),
    ("I spoke with ", " about the delivery."),
    ("The report was written by ", " last week."),
    ("Yesterday ", " called to change the appointment."),
    ("Dear ", ",\nthank you for your message."),
)
EN_STREETS = ("Baker", "Maple", "Church", "King", "Mill", "Park", "Station", "Green Hill")
EN_SUFFIX = ("Street", "Avenue", "Road", "Lane", "Drive", "St", "Ave", "Blvd")
EN_CITIES = ("London", "Boston", "Springfield", "Leeds")
FA_STREETS = (
    "ولیعصر", "آزادی", "شریعتی", "بهشتی", "انقلاب", "شهید رجایی",
)  # fmt: skip
FA_ALLEYS = ("بهار", "گلستان", "یاس", "نسترن")
FA_CITIES = ("تهران", "مشهد", "شیراز", "اصفهان")


def _digits_style(src: Source, value: str) -> str:
    table = src.pick([None, PERSIAN_DIGITS, ARABIC_DIGITS])
    return value if table is None else value.translate(table)


def _arabic_letters(text: str) -> str:
    return text.replace("\u06cc", "\u064a").replace("\u06a9", "\u0643")


def persian_address(src: Source) -> str:
    number = str(1 + src.below(300)).translate(PERSIAN_DIGITS)
    comma = "،"
    street = f"خیابان {src.pick(FA_STREETS)}"
    alley = f"کوچه {src.pick(FA_ALLEYS)}"
    return f"{src.pick(FA_CITIES)}{comma} {street}{comma} {alley}{comma} پلاک {number}"


def english_address(src: Source) -> str:
    street = f"{1 + src.below(900)} {src.pick(EN_STREETS)} {src.pick(EN_SUFFIX)}"
    return f"{street}, {src.pick(EN_CITIES)}"


def name_records(src: Source) -> list[Record]:
    records: list[Record] = []
    for index in range(60):
        name = f"{src.pick(FA_GIVEN)} {src.pick(FA_FAMILY)}"
        if index % 5 == 0:
            name = _arabic_letters(name)
        before, after = FA_NAME_CONTEXTS[index % len(FA_NAME_CONTEXTS)]
        records.append(Record(before).gold(name, "PERSON", "name_fa").add(after))
    for index in range(60):
        before, after = EN_NAME_CONTEXTS[index % len(EN_NAME_CONTEXTS)]
        name = EN_NAMES[index % len(EN_NAMES)]
        records.append(Record(before).gold(name, "PERSON", "name_en").add(after))
    return records


def pii_records(src: Source) -> list[Record]:
    records = name_records(src)
    for _ in range(40):
        user = f"{src.chars(string.ascii_lowercase, 6)}.{src.chars(string.ascii_lowercase, 5)}"
        value = f"{user}@{src.pick(['example.com', 'mail.example.org', 'example.co.uk'])}"
        before = src.pick(["mail ", "ایمیل: ", "Contact <", "to:"])
        after = ">" if before.endswith("<") else " ok"
        records.append(Record(before).gold(value, "EMAIL", "email").add(after))
    for _ in range(60):
        rest = "9" + src.chars("0123456789", 9)
        spaced = f"{rest[:3]} {rest[3:6]} {rest[6:]}"
        value = src.pick([f"0{rest}", f"+98{rest}", f"0098{rest}", f"0{spaced}", f"+98 {spaced}"])
        before = src.pick(["تماس: ", "call ", "موبایل "])
        records.append(
            Record(before).gold(_digits_style(src, value), "PHONE", "mobile_ir").add(" .")
        )
    for _ in range(30):
        value = src.pick(
            [
                f"+44 20 7946 0{src.chars('0123456789', 3)}",
                f"(212) 555-01{src.chars('0123456789', 2)}",
                f"+1 415-555-01{src.chars('0123456789', 2)}",
            ]
        )
        records.append(Record("Phone: ").gold(value, "PHONE", "phone_en").add("\n"))
    for index in range(60):
        value = national_id(src)
        if index % 6 == 0:
            value = f"{value[:3]}-{value[3:9]}-{value[9]}"
        before = src.pick(["کد ملی ", "کد ملی: ", "national id "])
        records.append(
            Record(before).gold(_digits_style(src, value), "NID", "national_id").add(" ")
        )
    for _ in range(60):
        value = grouped(card(src), 4, src.pick(["", " ", "-"]))
        before = src.pick(["کارت ", "card number ", "شماره کارت: "])
        records.append(Record(before).gold(_digits_style(src, value), "CARD", "card").add("\n"))
    for index in range(40):
        value = iban(src)
        if index % 2:
            value = grouped(value, 4, " ")
        records.append(Record("شبا: ").gold(value, "IBAN", "iban").add(" بانک"))
    for _ in range(40):
        record = Record("نشانی: ").gold(persian_address(src), "ADDR", "address_fa")
        records.append(record.add("\n"))
        record = Record("Ship it to ").gold(english_address(src), "ADDR", "address_en")
        records.append(record.add("."))
    for _ in range(20):
        value = f"10.{src.below(256)}.{src.below(256)}.{src.between(1, 255)}"
        records.append(Record("host ").gold(value, "IP", "private_ip").add(" is down"))
        value = f"{src.pick(['db', 'web', 'cache'])}-{src.between(1, 9)}.prod.internal"
        records.append(Record("ping ").gold(value, "HOST", "internal_host").add(" now"))
    return records


# --- code


def code_records(src: Source) -> list[Record]:
    records: list[Record] = []
    for _ in range(30):
        records += [
            Record(f"```\ncommit {src.chars(HEX, 40)}\nAuthor: dev\n```"),
            Record(f'```python\nITEM_ID = "{uuid.UUID(bytes=src.data(16))}"\n```'),
            Record(f"image: example/app@sha256:{src.chars(HEX, 64)}"),
            Record(f'"integrity": "sha512-{base64.b64encode(src.data(64)).decode()}"'),
            Record(
                f"background: url(data:image/png;base64,{base64.b64encode(src.data(90)).decode()});"
            ),
            Record(f"git revert {src.chars(HEX, 40)}"),
            Record(f"color: #{src.chars(HEX, 6)};\nfrom app.services.privacy import engine\n"),
            Record(
                "```ts\nconst token: string = readToken();\nconst password = form.password;\n```"
            ),
        ]
    embed = (
        ('```python\nclient = Client(api_key="', '")\n```'),
        ("```yaml\nauth:\n  token: ", "\n```"),
        ("```bash\nexport API_TOKEN=", "\nmake deploy\n```"),
        ("const secret = '", "';"),
    )
    signature_formats = [name for name in SECRETS if name not in {"random_base64", "random_hex"}]
    for index, name in enumerate(signature_formats * 6):
        before, after = embed[index % len(embed)]
        records.append(Record(before).gold(SECRETS[name](src), "S", name).add(after))
    for index in range(60):
        before, after = embed[index % len(embed)]
        name = src.pick(["random_base64", "random_hex"])
        records.append(Record(before).gold(SECRETS[name](src), "S", name).add(after))
    for _ in range(20):
        record = Record("```env\nDB_PASSWORD=").gold(_password(src), "S", "password")
        records.append(record.add(f"\nGIT_SHA={src.chars(HEX, 40)}\n```"))
    return records


# --- adversarial unicode

HOMOGLYPHS = str.maketrans(
    {"A": "\u0410", "K": "\u041a", "a": "\u0430", "e": "\u0435", "o": "\u043e", "p": "\u0440",
     "c": "\u0441",
     "x": "\u0445", "s": "\u0455", "i": "\u0456", "S": "\u0405", "I": "\u0406"}
)  # fmt: skip


def _homoglyph(_: Source, value: str) -> str:
    return value.translate(HOMOGLYPHS)


def _split(src: Source, value: str) -> str:
    hidden = src.pick(["\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"])
    return grouped(value, 2 + src.below(4), hidden)


def _bidi(_: Source, value: str) -> str:
    middle = len(value) // 2
    return f"{value[:middle]}\u202e\u202c{value[middle:]}"


def _fullwidth(_: Source, value: str) -> str:
    return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in value)


def _digit_letters(src: Source, value: str) -> str:
    index = src.pick([i for i, c in enumerate(value) if c in "01" and i > 0] or [0])
    swapped = {"0": "O", "1": "l"}.get(value[index], value[index])
    return value[:index] + swapped + value[index + 1 :]


def adversarial_records(src: Source) -> list[Record]:
    records: list[Record] = []
    names = [
        "aws_akia",
        "github_ghp",
        "slack_bot",
        "stripe_sk_live",
        "openai_classic",
        "google_api",
    ]
    for change in (_homoglyph, _split, _bidi, _fullwidth):
        for name in names * 5:
            value = change(src, SECRETS[name](src))
            records.append(Record("use ").gold(value, "S", f"{name}{change.__name__}").add(" now"))
    ids: tuple[tuple[str, Callable[[Source], str]], ...] = (
        ("NID", national_id), ("CARD", card), ("IBAN", iban),
    )  # fmt: skip
    for kind, build in ids:
        for change in (_split, _bidi, _fullwidth, _digit_letters):
            for _ in range(10):
                value = change(src, build(src))
                label = f"{kind.lower()}{change.__name__}"
                records.append(Record("no. ").gold(value, kind, label).add(" ok"))
    for _ in range(20):
        value = _split(src, _password(src))
        record = Record("\u0440assword: " if src.below(2) else "p\u0430ssword: ")
        records.append(record.gold(value, "S", "password_lookalike_cue").add("\n"))
    return records


# --- negatives


def negative_records(src: Source) -> list[Record]:
    fixed = [
        "The password must have at least 14 characters.",
        "Forgot your password? Click the link below.",
        "The token was invalid, please try again.",
        "max_tokens = 4096 and temperature = 0.2",
        "password: required\nusername: required",
        "def login(username: str, password: str) -> Token: ...",
        "token = request.headers.get('X-Token')",
        "export PASSWORD=$VAULT_PASSWORD",
        "Set api_key=<your-api-key> in the config file.",
        "The secret of good bread is patience.",
        "ThisIsAnExtremelyLongClassNameForTheFactory",
        "src/components/navigation/sidebar/menu/index",
        "Meeting at 10:30, room 4, version 2.14.4 of 2026-12-05",
        "The keyboard has 104 keys and the piano has 88.",
        f"رمز عبور خود را فراموش کرده{ZWNJ}ام.",
        "کلید موفقیت تلاش است.",
        "امروز هوا خیلی خوب بود.",
        "Public DNS servers are 8.8.8.8 and 1.1.1.1.",
        "AKIA is the prefix of long-term access key ids.",
        "sk-learn and task-runner are package names.",
    ]
    records = [Record(text) for text in fixed]
    for _ in range(20):
        wrong = national_id(src)
        wrong = wrong[:9] + str((int(wrong[9]) + 1) % 10)
        number = card(src)
        records += [
            Record(f"request id {uuid.UUID(bytes=src.data(16))}"),
            Record(f"order {wrong} was shipped"),
            Record(f"tracking {number[:15]}{(int(number[15]) + 1) % 10}"),
            Record(f"build {src.below(10**6)} took {src.below(900)} s"),
        ]
    return records


CORPORA: dict[str, tuple[str, Callable[[Source], list[Record]]]] = {
    "secrets_500": ("default", secret_records),
    "pii_fa_en": ("default", pii_records),
    "code_corpus": ("coding", code_records),
    "adversarial_unicode": ("default", adversarial_records),
    "negatives": ("default", negative_records),
}


def generate(directory: Path) -> dict[str, int]:
    """Write every corpus and return the number of records per file."""
    directory.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for offset, (name, (profile, build)) in enumerate(CORPORA.items()):
        records = build(Source(SEED + offset))
        lines = [
            json.dumps(
                {
                    "id": f"{name}-{index}",
                    "profile": profile,
                    "text": item.text,
                    "spans": item.spans,
                },
                ensure_ascii=True,
            )
            for index, item in enumerate(records)
        ]
        (directory / f"{name}.jsonl").write_text("\n".join(lines) + "\n", encoding="ascii")
        counts[name] = len(records)
    return counts


if __name__ == "__main__":
    for corpus, count in generate(Path(sys.argv[1])).items():
        sys.stdout.write(f"{corpus}: {count} records\n")
