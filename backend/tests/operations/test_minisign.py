"""minisign signatures: files that the real program (0.12) wrote, and everything that is refused."""

from __future__ import annotations

import pytest

from app.services.operations.minisign import PublicKey, SignatureError
from tests.operations.fakes import OfflineKey

#: Made once with a key that was deleted afterwards.
PUBLIC = (
    "untrusted comment: minisign public key 5293660E7AF1E844\n"
    "RWRE6PF6DmaTUltCPKzJ6QiT2Ju5v1W4iuZnswBsiKbq3CzxCtedwNYJ\n"
)
MESSAGE = b"privateforge-operation-v1 synthetic\n"
SIGNATURE = (
    "untrusted comment: signature from minisign secret key\n"
    "RURE6PF6DmaTUvq1d8cEOIXjPgYyYseW+U+yF67rcR4t4I+FRG2E6n6y0jkd"
    "I6NuYFabH7l4p1z7cQ90tEcnkBwSg2WU4Ih+bAY=\n"
    "trusted comment: synthetic vector\n"
    "iHQNHryEm/MUWOoWo40OxOR2ge0sfhSNVkS9xpLjx3QFccgx5/7sucti6BCZnX2XMF5ynIUisdUCEfTVe6GaCg==\n"
)
LEGACY = (
    "untrusted comment: signature from minisign secret key\n"
    "RWRE6PF6DmaTUncEzizxsfkz0MUt03OqBi4108htAF+bs0PcRsiOWVGER+Fy"
    "hp8RruwP6QT4V9q53K9H0tf8V1TXdcBmXc5ZMQg=\n"
    "trusted comment: legacy\n"
    "KS+MfzWBUsOUjPiSwna0szFR93KyPCFrP9OTh869zor/bHudz7b7VSwPIfJRdUyCMBW633fTksyuCfpzvxSjDw==\n"
)


def test_files_of_the_real_program_are_accepted() -> None:
    key = PublicKey.parse(PUBLIC)
    # The program writes the id into its comment.
    assert key.label == PUBLIC.splitlines()[0].split()[-1]
    assert PublicKey.parse(key.text) == key
    key.verify(MESSAGE, SIGNATURE)
    key.verify(MESSAGE, SIGNATURE.replace("\n", "\r\n"))


@pytest.mark.parametrize(
    "signature",
    [
        SIGNATURE.replace("synthetic vector", "another comment"),
        LEGACY,
        "",
        "one\ntwo\nthree\nfour",
        SIGNATURE.replace("RURE6", "RURE7"),
        SIGNATURE.splitlines()[1],
        OfflineKey().sign(MESSAGE),
    ],
)
def test_everything_else_is_refused(signature: str) -> None:
    with pytest.raises(SignatureError):
        PublicKey.parse(PUBLIC).verify(MESSAGE, signature)


def test_a_signature_fits_one_message() -> None:
    key = OfflineKey()
    signature = key.sign(b"one\n")
    key.public.verify(b"one\n", signature)
    for other in (b"two\n", b"one", b""):
        with pytest.raises(SignatureError):
            key.public.verify(other, signature)


@pytest.mark.parametrize("text", ["", "x", PUBLIC + PUBLIC, SIGNATURE, "RWQ=", "RURE" + "A" * 52])
def test_unusable_keys(text: str) -> None:
    with pytest.raises(SignatureError):
        PublicKey.parse(text)
