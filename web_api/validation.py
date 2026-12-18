"""Email validation utilities (syntax, DNS deliverability, and disposable domains)."""

import os

from email_validator import EmailNotValidError, validate_email

DISPOSABLE_DOMAINS: frozenset[str] = frozenset(
    {
        "10minutemail.com",
        "10minutemail.net",
        "dispostable.com",
        "fakeinbox.com",
        "getairmail.com",
        "getnada.com",
        "guerrillamail.biz",
        "guerrillamail.com",
        "guerrillamail.de",
        "guerrillamail.net",
        "guerrillamail.org",
        "maildrop.cc",
        "mailinator.com",
        "mailnesia.com",
        "mintemail.com",
        "mohmal.com",
        "sharklasers.com",
        "temp-mail.io",
        "temp-mail.org",
        "tempmail.com",
        "tempmail.net",
        "throwaway.email",
        "trashmail.com",
        "yopmail.com",
        "yopmail.fr",
        "yopmail.net",
    }
)


def default_check_deliverability() -> bool:
    """Read whether DNS/MX deliverability checks are enabled (default: True)."""
    raw = os.getenv("GEMINI_EXPLAINER_CHECK_DELIVERABILITY", "true").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def validate_and_normalize_email(
    raw_email: str,
    *,
    check_deliverability: bool | None = None,
    allow_disposable: bool = False,
) -> str:
    """Validate an email address and return its normalized lowercase form.

    Raises ValueError with a human-readable explanation if invalid.
    """
    cleaned = raw_email.strip()
    if not cleaned:
        raise ValueError("Email address cannot be empty.")

    should_check_dns = (
        default_check_deliverability()
        if check_deliverability is None
        else check_deliverability
    )

    try:
        info = validate_email(cleaned, check_deliverability=should_check_dns)
    except EmailNotValidError as exc:
        raise ValueError(f"Invalid email address: {exc}") from exc

    normalized = info.normalized.lower()
    domain = info.domain.lower()

    if not allow_disposable and domain in DISPOSABLE_DOMAINS:
        raise ValueError(
            f"Disposable email addresses ('{domain}') are not allowed."
        )

    return normalized
