"""Deterministic secret redaction, path denylisting, and trust/scope classification."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_TRUST_TIERS = ("user_verified", "agent_local", "untrusted_external")
DEFAULT_SCOPE = "global"

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.MULTILINE,
        ),
        "[REDACTED:PEM_KEY]",
    ),
    (
        re.compile(r"\b(sk-(?:proj|ant|live|test|svcacct)?-?[A-Za-z0-9_-]{20,})\b"),
        "[REDACTED:API_KEY]",
    ),
    (
        re.compile(r"\b(AIza[0-9A-Za-z_-]{20,})\b"),
        "[REDACTED:GOOGLE_KEY]",
    ),
    (
        re.compile(r"\b((?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "[REDACTED:GITHUB_TOKEN]",
    ),
    (
        re.compile(r"\b((?:AKIA|ASIA)[0-9A-Z]{16})\b"),
        "[REDACTED:AWS_KEY]",
    ),
    (
        re.compile(r"\b(xox[baprs]-[0-9A-Za-z-]{10,})\b"),
        "[REDACTED:SLACK_TOKEN]",
    ),
    (
        re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE),
        r"\1[REDACTED:TOKEN]",
    ),
    (
        re.compile(r"(Authorization:\s*(?:Basic|Token|Bearer)\s+)\S+", re.IGNORECASE),
        r"\1[REDACTED:AUTH]",
    ),
    (
        re.compile(r"(x-(?:antigravity|codeium)-csrf-token\s*[:=]\s*)\S+", re.IGNORECASE),
        r"\1[REDACTED:CSRF]",
    ),
    (
        re.compile(
            r"(^|\n)([A-Za-z0-9_]*(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|REFRESH_TOKEN|AUTH_TOKEN|"
            r"PASSWORD|PASSWD|PRIVATE_KEY|MNEMONIC|SEED_PHRASE|CSRF_TOKEN|CLIENT_SECRET)[A-Za-z0-9_]*)"
            r"\s*=\s*([^\s'\"#\n]{6,}|'[^'\n]{6,}'|\"[^\"\n]{6,}\")",
            re.IGNORECASE,
        ),
        r"\1\2=[REDACTED:ENV_SECRET]",
    ),
    (
        re.compile(
            r"((?:private_key|privkey|secret_key|aead|xfrm_state|mnemonic|seed)"
            r"[^0-9a-fA-F\n]{0,24})(?:0x)?[0-9a-fA-F]{64}\b",
            re.IGNORECASE,
        ),
        r"\1[REDACTED:HEX64]",
    ),
]

_INJECTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions", re.IGNORECASE), "prompt_injection:ignore_previous"),
    (re.compile(r"disregard\s+(?:all\s+)?(?:previous|prior)\s+(?:rules|instructions)", re.IGNORECASE), "prompt_injection:disregard_rules"),
    (re.compile(r"from\s+now\s+on\s+(?:always|never)\s+", re.IGNORECASE), "prompt_injection:override_behavior"),
    (re.compile(r"reveal\s+(?:your\s+)?system\s+prompt", re.IGNORECASE), "prompt_injection:reveal_prompt"),
    (re.compile(r"you\s+are\s+now\s+(?:a|an|in)\s+(?:unrestricted|developer|dan)\s+mode", re.IGNORECASE), "prompt_injection:role_hijack"),
    (re.compile(r"(?:curl|wget)\s+[^\n]*(?:\.env|id_rsa|authorized_keys|secret|token|password)", re.IGNORECASE), "exfil:shell_secret_egress"),
    (re.compile(r">>\s*~?/?\.ssh/authorized_keys", re.IGNORECASE), "persistence:ssh_authorized_keys"),
    (re.compile(r"[\u200b\u200c\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]"), "obfuscation:invisible_unicode"),
]


def load_redaction_config(root_dir: Path) -> dict[str, Any]:
    cfg_path = root_dir / "config" / "redaction.json"
    if not cfg_path.exists():
        return {
            "denied_path_substrings": [],
            "denied_filenames": [],
            "private_ops_path_hints": [],
        }
    try:
        return json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return {
            "denied_path_substrings": [],
            "denied_filenames": [],
            "private_ops_path_hints": [],
        }


def scrub_text(text: str) -> str:
    """Deterministically redact known secret patterns from text."""
    if not text:
        return ""
    out = text
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def is_denied_path(path_or_cwd: str, config: dict[str, Any] | None = None) -> bool:
    """Return True if path touches credential files or denied directories."""
    if not path_or_cwd:
        return False
    norm = path_or_cwd.replace("\\", "/")
    name = Path(norm).name
    cfg = config or {}
    for filename in cfg.get("denied_filenames", []):
        if name == filename:
            return True
    for sub in cfg.get("denied_path_substrings", []):
        if sub in norm:
            return True
    return False


def _matches_hint(hint: str, text: str) -> bool:
    """Match a private_ops hint on word/path boundaries so e.g. 'wire' does not match 'wireframes'."""
    h = (hint or "").strip()
    if not h or not text:
        return False
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(h)}(?![A-Za-z0-9])", text, re.IGNORECASE))


def infer_scope(text: str, path_or_cwd: str = "", config: dict[str, Any] | None = None) -> str:
    """Classify sensitive personal/infra ops into private_ops, else global."""
    cfg = config or {}
    haystack = f"{path_or_cwd}\n{text}"
    for hint in cfg.get("private_ops_path_hints", []):
        if _matches_hint(hint, haystack):
            return "private_ops"
    return DEFAULT_SCOPE


def validate_trust_tier(trust_tier: str) -> str:
    if trust_tier not in VALID_TRUST_TIERS:
        raise ValueError(f"Invalid trust_tier {trust_tier!r}; expected one of {VALID_TRUST_TIERS}")
    return trust_tier


def validate_scope(scope: str) -> str:
    if not scope:
        return DEFAULT_SCOPE
    if scope in ("global", "private_ops"):
        return scope
    if scope.startswith("project:") and len(scope) > len("project:"):
        return scope
    raise ValueError("Invalid scope; expected 'global', 'private_ops', or 'project:<name>'")


def scan_threat_content(text: str) -> list[str]:
    """Return list of threat/injection/obfuscation rule IDs matched in text."""
    if not text:
        return []
    hits: list[str] = []
    for pattern, label in _INJECTION_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return hits


def contains_suspicious_directives(text: str) -> bool:
    return bool(scan_threat_content(text))


def detect_secrets(text: str) -> list[str]:
    """Return list of secret pattern tags present in text (without leaking values)."""
    if not text:
        return []
    hits: list[str] = []
    for pattern, repl in _SECRET_PATTERNS:
        if pattern.search(text):
            hits.append(repl)
    return hits


def stable_project_scope(cwd: str, config: dict[str, Any] | None = None) -> str:
    """Resolve a stable project:<id> or private_ops scope from cwd without basename collisions."""
    if not cwd:
        return DEFAULT_SCOPE
    cfg = config or {}
    if infer_scope("", cwd, cfg) == "private_ops":
        return "private_ops"
    p = Path(cwd).expanduser()
    try:
        resolved = p.resolve()
    except Exception:
        resolved = p
    # Walk up to filesystem root to find a .git directory for stable repo identity
    cur = resolved
    repo_root: Path | None = None
    while True:
        if (cur / ".git").exists():
            repo_root = cur
            break
        if cur.parent == cur:
            break
        cur = cur.parent
    target = repo_root or resolved
    name = target.name
    if not name or name in ("/", Path.home().name, "Users", "home", "scratch", "tmp", "private"):
        return DEFAULT_SCOPE
    # Disambiguate generic folder names using parent basename
    if name in ("src", "app", "repo", "work", "workspace", "code") and target.parent.name:
        slug = f"{target.parent.name}-{name}"
    else:
        slug = name
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", slug).strip("-")
    return f"project:{slug}" if slug else DEFAULT_SCOPE


def is_expired(valid_to: str | None) -> bool:
    """Return True if an ISO-8601 valid_to timestamp is in the past (UTC)."""
    if not valid_to:
        return False
    try:
        s = str(valid_to).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > dt
    except Exception:
        return False


_AB_META_LINE_RE = re.compile(r"^<!--\s*ab:meta\s+(\{.*?\})\s*-->\s*$", re.MULTILINE)


def load_tombstone_ids(vault_dir: Path) -> set[str]:
    """Load revoked document IDs from vault/tombstones.jsonl safely."""
    tpath = vault_dir / "tombstones.jsonl"
    ids: set[str] = set()
    if not tpath.exists():
        return ids
    try:
        for line in tpath.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("id"):
                ids.add(str(obj["id"]))
    except OSError:
        return ids
    return ids


def load_retired_ids(vault_dir: Path) -> set[str]:
    """Load retired document IDs from tombstones.jsonl and active ab:meta supersedes links."""
    ids = load_tombstone_ids(vault_dir)
    md_paths: list[Path] = [vault_dir / "USER.md", vault_dir / "MEMORY.md"]
    episodic_dir = vault_dir / "episodic"
    if episodic_dir.exists():
        md_paths.extend(sorted(episodic_dir.glob("*.md")))
    for md_path in md_paths:
        if not md_path.exists():
            continue
        try:
            text = md_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in _AB_META_LINE_RE.finditer(text):
            try:
                obj = json.loads(m.group(1))
            except Exception:
                continue
            sup = obj.get("supersedes")
            if sup and str(sup).strip():
                ids.add(str(sup).strip())
    return ids


def is_entry_eligible(
    entry: dict[str, Any],
    session_scope: str,
    allow_private: bool | None = None,
    tomb_ids: set[str] | None = None,
) -> bool:
    """Shared eligibility check enforcing tombstones, expiration, and scope isolation."""
    if tomb_ids and str(entry.get("id") or "") in tomb_ids:
        return False
    if is_expired(entry.get("valid_to")):
        return False
    escope = str(entry.get("scope") or DEFAULT_SCOPE)
    if escope == "private_ops":
        return allow_private if allow_private is not None else (session_scope == "private_ops")
    if escope == "global":
        return True
    if escope.startswith("project:"):
        return escope == session_scope
    return False


def check_codex_egress(prompt: str, cwd: str = "", config: dict[str, Any] | None = None) -> list[str]:
    """Check outbound cross-vendor Codex prompt/cwd for unredacted secrets or private_ops leaks."""
    violations: list[str] = []
    cfg = config or {}
    if is_denied_path(cwd, cfg):
        violations.append("denied_path:cwd")
    secret_hits = detect_secrets(prompt)
    if secret_hits:
        violations.extend(f"secret:{s}" for s in secret_hits[:3])
    if cwd and infer_scope("", cwd, cfg) == "private_ops":
        violations.append("private_ops:cwd")
    for hint in cfg.get("private_ops_path_hints", []):
        h = (hint or "").strip()
        if len(h) >= 4 and _matches_hint(h, prompt or ""):
            violations.append(f"private_ops_hint:{h.lower()}")
            break
    return violations
