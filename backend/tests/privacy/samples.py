"""Synthetic secrets, assembled at run time so that no literal looks real."""

ALNUM = "Zx9Kq2Lm7Vb4Nt8Rw3Yc6Hd1Jf5Gs0PaQeUi"
UPPER = "Q7ZK2MXW9RTB4LVN"


def secret_samples() -> dict[str, str]:
    """Return one synthetic secret per signature rule without a context check."""
    return {
        "aws_access_key_id": "AK" + "IA" + UPPER,
        "github_token": "gh" + "p_" + ALNUM,
        "github_fine_grained_token": "github" + "_pat_" + ALNUM,
        "slack_token": "xo" + "xb-" + ALNUM[:24],
        "stripe_key": "sk" + "_live_" + ALNUM[:24],
        "llm_key_alt": "sk" + "-ant-" + ALNUM,
        "openai_style_key": "sk" + "-" + ALNUM,
        "google_api_key": "AI" + "za" + ALNUM[:35],
        "jwt": ".".join(("ey" + "J" + ALNUM[:20], ALNUM[:24], ALNUM[5:30])),
        "pem_private_key": "-----BEGIN RSA PRIV" + "ATE KEY-----\n" + ALNUM + "\n"
        "-----END RSA PRIV" + "ATE KEY-----",
    }


def national_id(first_nine: str) -> str:
    """Append the control digit of an Iranian national ID."""
    remainder = sum(int(first_nine[i]) * (10 - i) for i in range(9)) % 11
    return first_nine + str(remainder if remainder in {0, 1} else 11 - remainder)


def card_number(prefix: str) -> str:
    """Append the Luhn control digit."""
    total = sum(
        sum(divmod(int(char) * (2 - index % 2), 10)) for index, char in enumerate(reversed(prefix))
    )
    return prefix + str(-total % 10)


def iranian_iban(account: str) -> str:
    """Build an IBAN from 22 digits."""
    return f"IR{98 - int(account + '182700') % 97:02d}{account}"
