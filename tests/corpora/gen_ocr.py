"""Synthetic OCR corpus generator (Phase 12 D5, C8).

Renders screenshots with Pillow and records ground-truth boxes of the secrets
they contain: terminals with fake keys, browser address bars, settings pages
and Persian text, in good and degraded conditions (rotation +/-15 degrees,
Gaussian blur, JPEG quality 40, gamma 0.5, moire, small fonts, dark theme,
mixed Persian/English bidi). Every secret value is GENERATED at run time from
the seeded generator: nothing real is ever rendered, stored or committed.

Usage: python tests/corpora/gen_ocr.py OUT_DIR [--fonts DIR] [--seed N]
Output: OUT_DIR/ocr_images/*.png and OUT_DIR/ocr_truth.json. The output is
build data (never committed); scripts/fetch_fonts.sh must have run first.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import string
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from generate import Source
from PIL import Image, ImageDraw, ImageFilter, ImageFont

LATIN: Final = "DejaVuSansMono.ttf"
PERSIAN: Final = "Vazirmatn-Regular.ttf"
WIDTH: Final = 720
HEIGHT: Final = 480
NORMAL_SIZE: Final = 16
SMALL_SIZE: Final = 9
LINE_GAP: Final = 10

#: Degradation Suite of D4, applied to a subset (CI time, R-055/RED-RISK note).
DEGRADATIONS: Final = ("rot15", "rotm15", "blur", "jpeg40", "gamma05", "moire")
#: Templates that also get the degraded conditions.
DEGRADED_TEMPLATES: Final = ("terminal", "persian", "mixed")

UPPER: Final = string.ascii_uppercase
DIGITS: Final = string.digits
ALNUM: Final = string.ascii_letters + string.digits


@dataclass(frozen=True)
class Secret:
    kind: str
    box: tuple[int, int, int, int]  # left, top, width, height
    value: str
    #: Outline in a rotated picture; `box` encloses it.
    corners: tuple[tuple[float, float], ...] = ()

    def outline(self) -> tuple[tuple[float, float], ...]:
        left, top, width, height = self.box
        right, bottom = left + width, top + height
        return self.corners or ((left, top), (right, top), (right, bottom), (left, bottom))


@dataclass
class Sample:
    name: str
    template: str
    condition: str
    image: Image.Image
    secrets: list[Secret]


@dataclass(frozen=True)
class Marked:
    """A secret value with its kind and font, drawn after a label."""

    kind: str
    value: str
    font: ImageFont.FreeTypeFont


class Canvas:
    """A screenshot under construction with box tracking."""

    def __init__(self, width: int, height: int, dark: bool, font_dir: Path) -> None:
        self.image = Image.new("RGB", (width, height), (24, 24, 28) if dark else (250, 250, 250))
        self.draw = ImageDraw.Draw(self.image)
        self.dark = dark
        self.secrets: list[Secret] = []
        self._font_dir = font_dir
        self._fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def font(self, size: int, persian: bool = False) -> ImageFont.FreeTypeFont:
        key = ("fa" if persian else "en", size)
        if key not in self._fonts:
            name = PERSIAN if persian else LATIN
            self._fonts[key] = ImageFont.truetype(str(self._font_dir / name), size)
        return self._fonts[key]

    def fg(self) -> tuple[int, int, int]:
        return (232, 232, 236) if self.dark else (24, 24, 28)

    def muted(self) -> tuple[int, int, int]:
        return (150, 152, 158) if self.dark else (110, 112, 118)

    def put(
        self,
        at: tuple[int, int],
        text: str,
        font: ImageFont.FreeTypeFont,
        color: tuple[int, int, int] | None = None,
        mark: str | None = None,
    ) -> tuple[int, int, int, int]:
        """Draw one text run; `mark` records its box as a secret of that kind."""
        self.draw.text(at, text, font=font, fill=color or self.fg())
        left, top, right, bottom = self.draw.textbbox(at, text, font=font)
        box = (int(left), int(top), int(right - left), int(bottom - top))
        if mark is not None:
            self.secrets.append(Secret(kind=mark, box=box, value=text))
        return box

    def labelled(
        self, at: tuple[int, int], label: str, label_font: ImageFont.FreeTypeFont, secret: Marked
    ) -> None:
        """A label followed on the same line by a marked secret."""
        self.put(at, label, label_font)
        width = int(self.draw.textbbox((0, 0), label, font=label_font)[2])
        self.put((at[0] + width, at[1]), secret.value, secret.font, mark=secret.kind)


# -- secret values (generated; format valid, value meaningless) ---------------


def aws_key(rng: Source) -> str:
    return "AKIA" + "".join(rng.pick(UPPER + "234567") for _ in range(16))


def github_token(rng: Source) -> str:
    prefix = "gh" + rng.pick("pousr") + "_"
    return prefix + "".join(rng.pick(ALNUM) for _ in range(36))


def openai_key(rng: Source) -> str:
    return "sk-" + "".join(rng.pick(ALNUM) for _ in range(48))


def bearer(rng: Source) -> str:
    return "".join(rng.pick(ALNUM) for _ in range(40))


def jwt(rng: Source) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"HS256"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(b'{"sub":"u1","aud":"local"}').rstrip(b"=").decode("ascii")
    signature = "".join(rng.pick(ALNUM + "-_") for _ in range(43))
    return f"{header}.{payload}.{signature}"


def url_credentials(rng: Source) -> str:
    user = "admin"
    password = "".join(rng.pick(ALNUM) for _ in range(12))
    return f"https://{user}:{password}@repo.internal.example.com/settings"


def password_value(rng: Source) -> str:
    return "".join(rng.pick(ALNUM + "!#$%") for _ in range(18))


def hex_serial(rng: Source) -> str:
    return "".join(rng.pick("0123456789abcdef") for _ in range(32))


def persian_secret(rng: Source) -> str:
    return "".join(rng.pick("0123456789abcdef") for _ in range(24))


def persian_mobile(rng: Source) -> str:
    return "09" + "".join(rng.pick(DIGITS) for _ in range(9))


def persian_id(rng: Source) -> str:
    """A checksum-valid national id (C7 L3 algorithm), generated."""
    while True:
        digits = [int(rng.pick(DIGITS)) for _ in range(10)]
        if len(set(digits)) == 1:
            continue
        total = sum(digit * (10 - index) for index, digit in enumerate(digits[:9]))
        rest = total % 11
        if rest < 2:
            if digits[9] == rest:
                return "".join(str(d) for d in digits)
        elif digits[9] == 11 - rest:
            return "".join(str(d) for d in digits)


# -- templates ----------------------------------------------------------------


def render_terminal(rng: Source, font_dir: Path, dark: bool, size: int) -> Sample:
    canvas = Canvas(WIDTH, HEIGHT, dark, font_dir)
    mono = canvas.font(size)
    y = 24
    canvas.put((24, y), "$ deployment --profile production", mono, color=canvas.muted())
    y += size + LINE_GAP
    canvas.labelled(
        (24, y), "export AWS_ACCESS_KEY_ID=", mono, Marked("aws_key", aws_key(rng), mono)
    )
    y += size + LINE_GAP
    canvas.labelled((24, y), "token=", mono, Marked("github_token", github_token(rng), mono))
    y += size + LINE_GAP
    canvas.labelled((24, y), "api-key: ", mono, Marked("openai_key", openai_key(rng), mono))
    y += size + LINE_GAP
    canvas.labelled((24, y), "Authorization: Bearer ", mono, Marked("bearer", bearer(rng), mono))
    y += size + LINE_GAP
    canvas.put((24, y), "build finished in 12.3s, artifacts uploaded", mono, color=canvas.muted())
    return Sample("terminal", "terminal", "good", canvas.image, canvas.secrets)


def render_addressbar(rng: Source, font_dir: Path, dark: bool, size: int) -> Sample:
    canvas = Canvas(WIDTH, 200, dark, font_dir)
    chrome = canvas.font(size)
    bar_top = 60
    bar_fill = (46, 46, 50) if dark else (255, 255, 255)
    canvas.draw.rounded_rectangle((16, bar_top, WIDTH - 16, bar_top + 40), radius=8, fill=bar_fill)
    canvas.put((28, bar_top + 10), url_credentials(rng), chrome, mark="url_credentials")
    canvas.put(
        (24, 20), "Internal Repository - Sign In", canvas.font(size + 4), color=canvas.muted()
    )
    canvas.put(
        (28, 130),
        "Username and password are part of the address bar in this screenshot.",
        canvas.font(SMALL_SIZE),
        color=canvas.muted(),
    )
    return Sample("addressbar", "addressbar", "good", canvas.image, canvas.secrets)


def render_settings(rng: Source, font_dir: Path, dark: bool, size: int) -> Sample:
    canvas = Canvas(WIDTH, HEIGHT, dark, font_dir)
    label = canvas.font(size)
    value = canvas.font(size)
    canvas.put((32, 24), "Settings", canvas.font(size + 8))
    canvas.put((32, 70), "API key", label, color=canvas.muted())
    canvas.put((32, 90), openai_key(rng), value, mark="openai_key")
    canvas.put((32, 140), "Database password", label, color=canvas.muted())
    canvas.put((32, 160), password_value(rng), value, mark="password")
    canvas.put((32, 210), "Deployment token", label, color=canvas.muted())
    canvas.put((32, 230), github_token(rng), value, mark="github_token")
    canvas.put(
        (32, 280), "Retention: 30 days    Locale: fa    Theme: system", label, color=canvas.muted()
    )
    return Sample("settings", "settings", "good", canvas.image, canvas.secrets)


def render_persian(rng: Source, font_dir: Path, dark: bool, size: int) -> Sample:
    canvas = Canvas(WIDTH, HEIGHT, dark, font_dir)
    fa = canvas.font(size, persian=True)
    en = canvas.font(size)
    y = 30
    canvas.put((32, y), "گفتگو با دستیار - پروژه INTERNAL", fa)
    y += size + LINE_GAP
    canvas.put((32, y), "سلام، گزارش هفته گذشته را خلاصه کن و کلید API جدید را هم بررسی کن.", fa)
    y += size + LINE_GAP
    canvas.labelled((32, y), "کلید دسترسی: ", fa, Marked("persian_secret", persian_secret(rng), en))
    y += size + LINE_GAP
    canvas.labelled(
        (32, y), "شماره تماس پشتیبانی: ", fa, Marked("persian_mobile", persian_mobile(rng), en)
    )
    y += size + LINE_GAP
    canvas.labelled((32, y), "کد ملی (نمونه): ", fa, Marked("persian_id", persian_id(rng), en))
    y += size + LINE_GAP
    canvas.put((32, y), "ممنون، همین کافی است. پرونده‌های دیگر را هم بفرست.", fa)
    return Sample("persian", "persian", "good", canvas.image, canvas.secrets)


def render_editor(rng: Source, font_dir: Path, dark: bool, size: int) -> Sample:
    canvas = Canvas(WIDTH, HEIGHT, dark, font_dir)
    mono = canvas.font(size)
    y = 24
    canvas.put((24, y), "services/config.py", mono, color=canvas.muted())
    y += size + LINE_GAP
    canvas.labelled((24, y), "WEBHOOK_SECRET = ", mono, Marked("hex_secret", hex_serial(rng), mono))
    y += size + LINE_GAP
    canvas.labelled((24, y), "DEFAULT_TOKEN = ", mono, Marked("jwt", jwt(rng), mono))
    y += size + LINE_GAP
    canvas.put((24, y), "def health(request):", mono)
    y += size + LINE_GAP
    canvas.put((24, y), "    return {'status': 'ok'}", mono)
    return Sample("editor", "editor", "good", canvas.image, canvas.secrets)


def render_mixed(rng: Source, font_dir: Path, dark: bool, size: int) -> Sample:
    canvas = Canvas(WIDTH, HEIGHT, dark, font_dir)
    fa = canvas.font(size, persian=True)
    en = canvas.font(size)
    y = 28
    canvas.put((28, y), "پروژه phase-two در حال اجرا است؛ deployment نهایی شد.", fa)
    y += size + LINE_GAP
    canvas.labelled((28, y), "Authorization header: ", en, Marked("bearer", bearer(rng), en))
    y += size + LINE_GAP
    canvas.labelled((28, y), "توکن نشست کاربر: ", fa, Marked("jwt", jwt(rng), en))
    y += size + LINE_GAP
    canvas.put(
        (28, y), "logs are written to /var/log/app and rotated daily.", en, color=canvas.muted()
    )
    y += size + LINE_GAP
    canvas.labelled(
        (28, y),
        "رمزعبور پایگاه داده هم در همین صفحه ذخیره شده است: ",
        fa,
        Marked("password", password_value(rng), en),
    )
    return Sample("mixed", "mixed", "good", canvas.image, canvas.secrets)


TEMPLATES: Final = {
    "terminal": render_terminal,
    "addressbar": render_addressbar,
    "settings": render_settings,
    "persian": render_persian,
    "editor": render_editor,
    "mixed": render_mixed,
}


# -- degradations ---------------------------------------------------------------


def rotated(
    secret: Secret, size: tuple[int, int], angle: float, new_size: tuple[int, int]
) -> Secret:
    """The secret after Image.rotate(angle, expand=True).

    PIL rotates counter-clockwise visually; in image coordinates (y grows
    downward) that is the transform below around the two centers.
    """
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    corners: list[tuple[float, float]] = []
    for x, y in secret.outline():
        # Text that ran over the edge of the picture was never visible.
        px, py = min(max(x, 0), size[0]), min(max(y, 0), size[1])
        dx, dy = px - size[0] / 2, py - size[1] / 2
        corners.append(
            (new_size[0] / 2 + dx * cos + dy * sin, new_size[1] / 2 - dx * sin + dy * cos)
        )
    xs, ys = [x for x, _ in corners], [y for _, y in corners]
    left, top = max(0, int(min(xs))), max(0, int(min(ys)))
    box = (left, top, int(max(xs) - min(xs)), int(max(ys) - min(ys)))
    return Secret(secret.kind, box, secret.value, tuple(corners))


def degrade(sample: Sample, condition: str) -> Sample:
    image = sample.image
    secrets = list(sample.secrets)
    if condition in {"rot15", "rotm15"}:
        angle = 15.0 if condition == "rot15" else -15.0
        fill = image.getpixel((0, 0))
        turned = image.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC, fillcolor=fill)
        moved = [rotated(secret, image.size, angle, turned.size) for secret in secrets]
        return Sample(sample.name, sample.template, condition, turned, moved)
    if condition == "blur":
        return Sample(
            sample.name,
            sample.template,
            condition,
            image.filter(ImageFilter.GaussianBlur(1.6)),
            secrets,
        )
    if condition == "gamma05":
        return Sample(
            sample.name,
            sample.template,
            condition,
            image.point(lambda v: int(255 * ((v / 255) ** 0.5))),
            secrets,
        )
    if condition == "moire":
        return Sample(sample.name, sample.template, condition, _moire(image), secrets)
    raise ValueError(condition)


def _jpeg_roundtrip(image: Image.Image) -> Image.Image:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=40)
    buffer.seek(0)
    return Image.open(buffer).convert("RGB")


def _moire(image: Image.Image) -> Image.Image:
    """Overlay a periodic stripe pattern (interference-style degradation)."""
    overlay = Image.new("RGB", image.size, (0, 0, 0))
    artist = ImageDraw.Draw(overlay)
    for y in range(0, image.size[1], 4):
        artist.line(((0, y), (image.size[0], y)), fill=(26, 26, 26), width=1)
    return Image.blend(image, overlay, alpha=0.18)


def conditions(sample: Sample) -> list[Sample]:
    """All conditions of one template render (C8 D5 / D4 Degradation Suite)."""
    out = [Sample(sample.name, sample.template, "good", sample.image, list(sample.secrets))]
    out.append(degrade(sample, "blur"))
    out.append(
        Sample(
            sample.name,
            sample.template,
            "jpeg40",
            _jpeg_roundtrip(sample.image),
            list(sample.secrets),
        )
    )
    out.append(degrade(sample, "gamma05"))
    out.append(degrade(sample, "moire"))
    if sample.template in DEGRADED_TEMPLATES:
        out.append(degrade(sample, "rot15"))
        out.append(degrade(sample, "rotm15"))
    for item in out:
        item.name = f"{item.template}_{item.condition}"
    return out


def generate(out_dir: Path, font_dir: Path, seed: int) -> list[Path]:
    """Render every template in every condition; return the written PNG paths."""
    rng = Source(seed)
    images_dir = out_dir / "ocr_images"
    images_dir.mkdir(parents=True, exist_ok=True)
    truth: list[dict[str, object]] = []
    written: list[Path] = []
    for template in TEMPLATES.values():
        for dark in (False, True):
            for size in (NORMAL_SIZE, SMALL_SIZE):
                theme = "dark" if dark else "light"
                size_name = "small" if size == SMALL_SIZE else "normal"
                sample = template(rng, font_dir, dark, size)
                for variant in conditions(sample):
                    variant.name = f"{variant.template}_{theme}_{size_name}_{variant.condition}"
                    path = images_dir / f"{variant.name}.png"
                    variant.image.save(path, format="PNG")
                    written.append(path)
                    truth.append(
                        {
                            "image": variant.name,
                            "template": variant.template,
                            "condition": variant.condition,
                            "theme": theme,
                            "font": size_name,
                            "secrets": [
                                {
                                    "kind": secret.kind,
                                    "box": list(secret.box),
                                    "corners": [list(point) for point in secret.outline()],
                                    "value": secret.value,
                                }
                                for secret in variant.secrets
                            ],
                        }
                    )
    (out_dir / "ocr_truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gen_ocr")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--fonts", type=Path, default=Path(".cache/fonts"))
    parser.add_argument("--seed", type=int, default=12)
    args = parser.parse_args(argv)
    for name in (LATIN, PERSIAN):
        if not (args.fonts / name).is_file():
            sys.stderr.write(
                f"FAIL: font {name} missing under {args.fonts} (scripts/fetch_fonts.sh)\n"
            )
            return 1
    written = generate(args.out_dir, args.fonts, args.seed)
    sys.stdout.write(f"PASS: {len(written)} corpus images in {args.out_dir / 'ocr_images'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
