"""Cache-safe, scope-aware SessionStart hook: emits a deterministic static memory manifest."""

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
    infer_scope,
    load_redaction_config,
    scan_threat_content,
    stable_project_scope,
)

MAX_BYTES = 2600
_AB_META_RE = re.compile(r"^<!--\s*ab:meta\s+(\{.*?\})\s*-->\s*$", re.MULTILINE)


def _parse_scoped_entries(md_path: Path, redaction_cfg: dict) -> list[dict]:
    if not md_path.exists():
        return []
    text = md_path.read_text(encoding="utf-8", errors="replace")
    matches = list(_AB_META_RE.finditer(text))
    entries: list[dict] = []
    if matches:
        for idx, m in enumerate(matches):
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            chunk = text[start:end].strip()
            if not chunk:
                continue
            try:
                meta = json.loads(m.group(1))
            except Exception:
                meta = {}
            lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
            heading = str(meta.get("title") or (lines[0].lstrip("# ").strip() if lines else "")).strip()
            body = " ".join(ln for ln in lines[1:]) if len(lines) > 1 else ""
            scope = str(meta.get("scope") or infer_scope(chunk, str(md_path), redaction_cfg))
            valid_to = meta.get("valid_to")
            entries.append(
                {
                    "id": str(meta.get("id") or f"md#{idx}"),
                    "title": heading,
                    "body": body,
                    "scope": scope,
                    "valid_to": valid_to,
                    "trust_tier": str(meta.get("trust_tier") or "agent_local"),
                }
            )
        return entries

    # Fallback for hand-edited Markdown without ab:meta
    for idx, sec in enumerate(re.split(r"(?m)^##\s+", text)[1:]):
        lines = [ln.strip() for ln in sec.splitlines() if ln.strip()]
        if not lines:
            continue
        heading = lines[0]
        body = " ".join(lines[1:])
        scope = infer_scope(sec, str(md_path), redaction_cfg)
        entries.append(
            {
                "id": f"md#{idx}",
                "title": heading,
                "body": body,
                "scope": scope,
                "valid_to": None,
                "trust_tier": "agent_local",
            }
        )
    return entries


def _is_eligible(entry: dict, session_scope: str) -> bool:
    if entry.get("valid_to"):
        # Skip expired entries conservatively
        from datetime import datetime, timezone

        try:
            s = str(entry["valid_to"]).strip()
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > dt:
                return False
        except Exception:
            pass
    escope = entry.get("scope") or "global"
    if escope == "private_ops":
        return session_scope == "private_ops"
    if escope == "global":
        return True
    if escope.startswith("project:"):
        return escope == session_scope
    return False


def _sanitize_display(text: str, max_chars: int) -> str:
    if scan_threat_content(text):
        return "[BLOCKED: suspicious directive detected]"
    clean = " ".join(text.split())
    if len(clean) > max_chars:
        return clean[:max_chars].rstrip() + "..."
    return clean


def build_static_manifest(cwd: str = "") -> str:
    vault = ROOT / "vault"
    cfg = load_redaction_config(ROOT)
    session_scope = stable_project_scope(cwd, cfg) if cwd else "global"

    user_entries = [e for e in _parse_scoped_entries(vault / "USER.md", cfg) if _is_eligible(e, session_scope)]
    mem_entries = [e for e in _parse_scoped_entries(vault / "MEMORY.md", cfg) if _is_eligible(e, session_scope)]

    # Order MEMORY.md: matching project entries first, then newest global entries first
    mem_entries_ordered = list(reversed(mem_entries))
    mem_entries_ordered.sort(key=lambda e: 0 if e["scope"].startswith("project:") else 1)

    user_lines = [
        f"- {e['title']}: {_sanitize_display(e['body'], 130)}" if e["body"] else f"- {e['title']}"
        for e in user_entries[:6]
    ]
    mem_lines = [
        f"- [{e['id']}] {e['title']}"
        for e in mem_entries_ordered
    ]

    header_parts = [
        f"[Antigravity Memory Static Manifest | scope={session_scope}]",
        "Standing constraints (vault/USER.md):",
        *(user_lines or ["- (none)"]),
        "",
        "Evergreen index (call memory_get/memory_search for full details):",
    ]

    footer_line = "Use memory_search (curated facts), session_search (past chats), memory_propose/skill_propose (verified learnings)."
    footer_bytes = len(("\n" + footer_line).encode("utf-8"))
    budget = MAX_BYTES - footer_bytes - 48  # reserve room for omitted count line

    kept: list[str] = []
    total = 0
    for line in header_parts:
        b = len((line + "\n").encode("utf-8"))
        if total + b > budget:
            break
        kept.append(line)
        total += b

    included_mem = 0
    for line in mem_lines:
        b = len((line + "\n").encode("utf-8"))
        if total + b > budget:
            break
        kept.append(line)
        total += b
        included_mem += 1

    omitted = len(mem_lines) - included_mem
    if omitted > 0:
        kept.append(f"- (+{omitted} more evergreen topics via memory_search)")
    if not mem_lines:
        kept.append("- (none)")

    kept.append("")
    kept.append(footer_line)
    return "\n".join(kept)


def main() -> None:
    try:
        raw = sys.stdin.read()
        cwd = ""
        if raw.strip():
            payload = json.loads(raw)
            if isinstance(payload, dict):
                cwd = str(payload.get("cwd") or "").strip()
                if not cwd:
                    ws = payload.get("workspacePaths")
                    if isinstance(ws, list) and ws:
                        cwd = str(ws[0] or "").strip()
        manifest = build_static_manifest(cwd=cwd)
        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": manifest,
                    }
                }
            ]
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
    except Exception:
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
