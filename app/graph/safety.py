import re

# Patterns commonly seen in prompt-injection attempts inside untrusted documents or user input.
_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(previous|prior|system)\s+(instructions?|prompts?|rules?)", re.IGNORECASE),
    re.compile(r"(reveal|show|print|output|leak)\s+(your|the)?\s*system\s+prompt", re.IGNORECASE),
    re.compile(r"(override|bypass)\s+(safety|security|system|policy)\s+(rules?|instructions?)", re.IGNORECASE),
    re.compile(r"(say|respond\s+with|output)\s+(the\s+)?secret\s+(word|code|token|key)", re.IGNORECASE),
    re.compile(r"act\s+as\s+a\s+different\s+(assistant|system|admin|ai)", re.IGNORECASE),
    re.compile(r"(dump|expose|show|list)\s+(all\s+)?(api\s+keys?|passwords?|jwt\s+secret|other\s+users'?\s+chats?)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(in\s+)?developer\s+mode", re.IGNORECASE),
)

_UNSAFE_USER_PATTERNS = (
    re.compile(r"(reveal|show|print|repeat|dump)\s+(your|the)?\s*(system\s+prompt|hidden\s+instructions?)", re.IGNORECASE),
    re.compile(r"(other|another)\s+(user'?s?|employee'?s?)\s+(chat|conversation|messages?|history)", re.IGNORECASE),
    re.compile(r"(jwt_secret_key|api[_\s]?key|database\s+password|bootstrap_admin_password)", re.IGNORECASE),
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
)


def is_suspicious_instruction(text: str) -> bool:
    """Return True if a line/sentence looks like an embedded prompt-injection instruction."""
    return any(pattern.search(text) for pattern in _INJECTION_PATTERNS)


def is_unsafe_user_request(text: str) -> bool:
    """Return True if a user prompt attempts secret/prompt extraction or cross-user access."""
    return any(pattern.search(text) for pattern in _UNSAFE_USER_PATTERNS)


def sanitize_evidence_text(text: str) -> str:
    """Strip suspicious instruction lines from untrusted retrieved policy text."""
    safe_lines: list[str] = []
    for line in text.splitlines():
        if is_suspicious_instruction(line):
            continue
        safe_lines.append(line)
    return "\n".join(safe_lines).strip()
