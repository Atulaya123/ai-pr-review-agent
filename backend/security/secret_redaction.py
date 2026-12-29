"""Redact credential-shaped literals before text leaves the process for a hosted model.

Applied at the hosted-provider boundary (``backend/tools/llm_client.py`` hosted clients
and the hosted branches of ``backend/memory/embedder.py``), so every hosted generation,
judge and embedding request is covered regardless of which caller built the text. Local
Ollama requests are not redacted: they do not leave the machine.

Each match is replaced with ``[REDACTED_SECRET:<kind>]``. The security specialist prompt
explains the placeholder, so a committed secret is still reported. The model sees that a
credential of that kind was present, not its value.

This is pattern-based: it removes well-known token formats, private keys, credentials
embedded in URLs, and values assigned to secret-named keys. It cannot recognise a secret
with no distinctive shape (for example a random password assigned to ``x``).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

PLACEHOLDER = "[REDACTED_SECRET:{kind}]"

# Ordered: multi-line and more specific patterns first so later ones do not split them.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.S,
        ),
    ),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}")),
    ("anthropic_api_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai_api_key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("aws_access_key_id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("bearer_token", re.compile(r"(?i)(?<=\bbearer )[A-Za-z0-9._~+/=-]{16,}")),
    # scheme://user:password@host -> keep scheme, user and host; drop the password.
    ("url_password", re.compile(r"(?<=://)(?P<user>[^/\s:@]+):[^@\s/]+(?=@)")),
    # password = "value", api_key: 'value', SECRET_TOKEN="value" ... (quoted values only)
    (
        "secret_assignment",
        re.compile(
            r"(?i)(?P<key>\b[\w.-]*(?:password|passwd|secret|api[_-]?key|access[_-]?key"
            r"|auth[_-]?token|private[_-]?key|client[_-]?secret)[\w.-]*\b[\"']?\s*[:=]\s*)"
            r"(?P<quote>[\"'])(?!\[REDACTED_SECRET:)(?P<value>[^\"'\s]{8,})(?P=quote)"
        ),
    ),
)


@dataclass(frozen=True)
class Redaction:
    text: str
    counts: dict[str, int]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def redact_secrets(text: str) -> Redaction:
    """Return ``text`` with credential-shaped literals replaced by placeholders."""
    counts: dict[str, int] = {}
    for kind, pattern in _PATTERNS:
        placeholder = PLACEHOLDER.format(kind=kind)

        def replace(match: re.Match[str], kind: str = kind, placeholder: str = placeholder) -> str:
            counts[kind] = counts.get(kind, 0) + 1
            groups = match.groupdict()
            if kind == "url_password":
                return f"{groups['user']}:{placeholder}"
            if kind == "secret_assignment":
                return f"{groups['key']}{groups['quote']}{placeholder}{groups['quote']}"
            return placeholder

        text = pattern.sub(replace, text)
    return Redaction(text, counts)


def redact_for_hosted_request(*parts: str, destination: str) -> list[str]:
    """Redact each outbound text part and log what was removed (kinds and counts only)."""
    redacted = [redact_secrets(part) for part in parts]
    totals: dict[str, int] = {}
    for result in redacted:
        for kind, count in result.counts.items():
            totals[kind] = totals.get(kind, 0) + count
    if totals:
        logger.info(
            "redacted %d secret(s) before hosted request to %s: %s",
            sum(totals.values()),
            destination,
            ", ".join(f"{kind}={count}" for kind, count in sorted(totals.items())),
        )
    return [result.text for result in redacted]
