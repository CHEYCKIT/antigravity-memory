"""Ultra-lightweight PreInvocation hook: emits a 1-line recall reminder on explicit historical cues or scoped entity matches (invocationNum == 0)."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[3]
ROOT = Path(
    os.environ.get("ANTIGRAVITY_MEMORY_ROOT")
    or os.environ.get("AGENT_BRAIN_ROOT")
    or CODE_ROOT
)
for _p in (str(CODE_ROOT), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from antigravity_memory.redactor import (
    is_entry_eligible,
    load_redaction_config,
    load_tombstone_ids,
    stable_project_scope,
)

_AB_META_RE = re.compile(r"^<!--\s*ab:meta\s+(\{.*?\})\s*-->\s*$", re.MULTILINE)
_TRIVIAL_RE = re.compile(
    r"^\s*(?:ok|okay|yes|no|y|n|thanks|thank you|go ahead|sounds good|do it|continue|lgtm)[.!?]*\s*$",
    re.IGNORECASE,
)
_HISTORY_CUE_RE = re.compile(
    r"\b(?:remember\s+when|last\s+time|previously|earlier\s+(?:chat|session|conversation)|"
    r"what\s+did\s+we\s+(?:decide|do|use|build)|continue\s+from\s+where|same\s+setup\s+as\s+before|"
    r"we\s+already\s+solved|as\s+we\s+discussed|from\s+last\s+(?:week|session|night))\b",
    re.IGNORECASE,
)
_GENERIC_TITLE_WORDS = frozenset(
    {
        "memory", "server", "system", "policy", "config", "guide", "rules", "build",
        "local", "check", "stack", "audit", "worker", "model", "token", "agent",
        "skill", "linux", "metal", "compute", "router", "update", "notes", "status",
        "standing", "ladder", "pattern", "patterns", "shared", "global", "public",
        "private", "safety", "gates", "hosts", "solvers", "hardware", "workflow",
        "protocol", "research", "primary", "sparse", "online", "routing", "preference",
        "conservation", "standards", "anti", "drift", "bloat", "guard", "multi",
        "shard", "worktree", "level", "post", "mortem", "verified", "playbook",
        "kernel", "slot", "self", "service", "extreme", "bare", "dedup", "fallback",
        "telemetry", "first", "hard", "total", "ceiling", "matrix", "with", "from",
        "into", "only", "real", "user", "team", "plan", "mode", "tool", "tools",
        "architecture", "optimization", "allocation", "dedicated", "windows", "apple",
        "upgrade", "hardening", "topology", "security", "storage", "priority",
        "general", "percent", "default", "override", "consolidation", "orchestration",
        "periodic", "spending", "lessons", "findings", "draft", "advisory", "unpatched",
        "upstream", "native", "cross", "bridge", "recipe", "branch", "predictor",
        "procedure", "rotation", "secret", "escalation", "orchestrator", "internal",
        "external", "network", "session", "sessions", "project", "projects", "manual",
        "automatic", "custom", "testing", "release", "version", "baseline", "summary",
        "report", "review", "index", "search", "query", "cache", "queue", "client",
        "setup", "install", "scripts", "script", "prompt", "response", "output", "input",
        "error", "warning", "debug", "repair", "patch", "create", "delete", "remove",
        "merge", "split", "commit", "history", "metrics", "health", "monitor", "watcher",
        "daemon", "timer", "batch", "swarm", "kanban", "board", "column", "title",
        "entry", "vault", "archive", "scope", "trust", "source", "target", "limit",
        "budget", "quota", "spend", "speed", "latency", "recall", "precision", "score",
        "weight", "decay", "window", "value", "field", "table", "schema", "state",
        "event", "proxy", "gateway", "endpoint", "cluster", "fleet", "driver", "runtime",
        "process", "thread", "async", "parallel", "serial", "locked", "atomic", "durable",
        "stable", "strict", "exact", "fuzzy", "hybrid", "vector", "cosine", "dense",
        "chunk", "bytes", "chars", "lines", "files", "paths", "folder", "prefix", "suffix",
        "header", "footer", "marker", "record", "format", "parser", "reader", "writer",
        "loader", "runner", "caller", "owner", "admin", "guest", "socket", "stream",
        "packet", "frame", "block", "layer", "stage", "phase", "round", "cycle", "epoch",
        "retry", "backoff", "timeout", "expiry", "expired", "stale", "fresh", "clean",
        "empty", "valid", "active", "hidden", "narrow", "broad", "short", "small", "large",
        "heavy", "light", "quick", "simple", "single", "double", "legacy", "recent",
        "latest", "second", "third", "unified", "static", "dynamic", "design", "rules",
    }
)
_ENTITY_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)+|[A-Z][a-z]+[A-Z][A-Za-z0-9]*|[A-Za-z][A-Za-z0-9]{3,}")


def _extract_entity_tokens(title: str, scope: str) -> set[str]:
    tokens: set[str] = set()
    if scope.startswith("project:"):
        slug = scope.split(":", 1)[1].strip()
        if len(slug) >= 4 and slug.lower() not in _GENERIC_TITLE_WORDS:
            tokens.add(slug)
    for tok in _ENTITY_TOKEN_RE.findall(title or ""):
        low = tok.lower()
        if low in _GENERIC_TITLE_WORDS:
            continue
        is_ident = ("-" in tok or "_" in tok) and len(tok) >= 5
        is_camel = any(c.isupper() for c in tok[1:]) and any(c.islower() for c in tok)
        is_acronym = tok.isupper() and len(tok) >= 4
        is_proper = tok[0].isupper() and len(tok) >= 6
        if is_ident or is_camel or is_acronym or is_proper:
            tokens.add(tok)
    return tokens


def _match_scoped_entities(user_input: str, cwd: str) -> list[tuple[str, str]]:
    vault = ROOT / "vault"
    mem_md = vault / "MEMORY.md"
    if not mem_md.exists():
        return []
    cfg = load_redaction_config(ROOT)
    session_scope = stable_project_scope(cwd, cfg) if cwd else "global"
    tomb_ids = load_tombstone_ids(vault)
    text = mem_md.read_text(encoding="utf-8", errors="replace")

    matches: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    ab_matches = list(_AB_META_RE.finditer(text))
    for idx, m in enumerate(ab_matches):
        try:
            meta = json.loads(m.group(1))
        except Exception:
            continue
        if not is_entry_eligible(meta, session_scope, tomb_ids=tomb_ids):
            continue
        doc_id = str(meta.get("id") or "")
        title = str(meta.get("title") or "").strip()
        if not doc_id or not title or doc_id in seen_ids:
            continue
        ent_tokens = _extract_entity_tokens(title, str(meta.get("scope") or "global"))
        for tok in ent_tokens:
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(tok)}(?![A-Za-z0-9])", user_input, re.IGNORECASE):
                seen_ids.add(doc_id)
                matches.append((doc_id, title))
                break
        if len(matches) >= 3:
            break
    return matches


def main() -> None:
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            sys.stdout.write("{}")
            return
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            sys.stdout.write("{}")
            return
        inv = payload.get("invocationNum")
        if not isinstance(inv, int) or inv != 0:
            sys.stdout.write("{}")
            return
        user_input = str(payload.get("lastUserInput") or "").strip()
        if not user_input or len(user_input) < 6 or _TRIVIAL_RE.match(user_input):
            sys.stdout.write("{}")
            return
        low_in = user_input.lower()
        if "nightly sleep-time memory consolidation" in low_in or "nightly memory consolidation" in low_in:
            sys.stdout.write("{}")
            return

        cwd = str(payload.get("cwd") or "").strip()
        if not cwd:
            ws = payload.get("workspacePaths")
            if isinstance(ws, list) and ws:
                cwd = str(ws[0] or "").strip()

        has_hist_cue = bool(_HISTORY_CUE_RE.search(user_input))
        entity_hits = _match_scoped_entities(user_input, cwd)
        if not has_hist_cue and not entity_hits:
            sys.stdout.write("{}")
            return

        if entity_hits:
            refs = ", ".join(f"[{did}] {title}" for did, title in entity_hits)
            msg = f"[Memory Cue] Relevant eligible memories found ({refs}) — call `memory_get` or `memory_search` before assuming."
        else:
            msg = (
                "[Memory Cue] Explicit prior-context reference detected — call "
                "`memory_search` (curated facts) or `session_search` (past chats) before assuming."
            )

        out = {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
    except Exception:
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
