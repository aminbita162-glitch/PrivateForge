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
