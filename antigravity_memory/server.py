"""Stdio MCP server exposing Antigravity Memory hybrid recall and autonomous skill-learning tools."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Allow running directly as a script (`python /path/to/server.py`)
_ROOT = Path(
    os.environ.get("ANTIGRAVITY_MEMORY_ROOT")
    or os.environ.get("AGENT_BRAIN_ROOT")
    or Path(__file__).resolve().parents[1]
)
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from mcp.server.mcpserver import MCPServer

from antigravity_memory.skill_linter import apply_skill_candidate, propose_skill
from antigravity_memory.store import MemoryStore

_store: MemoryStore | None = None


def _get_store() -> MemoryStore:
    global _store
    if _store is None:
        _store = MemoryStore(root_dir=_ROOT)
    return _store


mcp = MCPServer("antigravity-memory")


@mcp.tool()
def memory_search(
    query: str,
    limit: int = 6,
    scope: str | None = None,
    source: str | None = None,
    mode: str = "facts",
    include_hermes_sessions: bool = False,
    include_expired: bool = False,
) -> str:
    """Pre-filtered hybrid search. Defaults to curated facts (mode='facts', inline-bounded); use session_search for raw chat history."""
    hits = _get_store().search(
        query=query,
        limit=max(1, min(limit, 20)),
        scope=scope,
        source=source,
        mode=mode,
        include_hermes_sessions=include_hermes_sessions,
        include_expired=include_expired,
    )
    return json.dumps({"count": len(hits), "mode": mode, "results": hits}, ensure_ascii=False, indent=2)


@mcp.tool()
def session_search(
    query: str = "",
    conversation_id: str | None = None,
    scope: str | None = None,
    limit: int = 6,
    include_hermes: bool = True,
) -> str:
    """Dedicated historical search across Antigravity transcripts, Codex runs, and Hermes sessions (lineage-deduped, cron-demoted)."""
    hits = _get_store().session_search(
        query=query,
        conversation_id=conversation_id,
        scope=scope,
        limit=max(1, min(limit, 15)),
        include_hermes=include_hermes,
    )
    return json.dumps({"count": len(hits), "results": hits}, ensure_ascii=False, indent=2)


@mcp.tool()
def memory_get(
    doc_id: str | None = None,
    id: str | None = None,
    offset: int = 0,
    max_bytes: int = 6000,
) -> str:
    """Fetch redacted content and metadata for a document ID (accepts doc_id or id alias; paginated inline)."""
    target_id = (doc_id or id or "").strip()
    if not target_id:
        return json.dumps({"found": False, "error": "Provide doc_id (or id)"})
    doc = _get_store().get_document(target_id, offset=offset, max_bytes=max_bytes)
    if doc is None:
        return json.dumps({"found": False, "id": target_id})
    return json.dumps({"found": True, "document": doc}, ensure_ascii=False, indent=2)


@mcp.tool()
def memory_recent(
    since_seq: int = 0,
    source: str | None = None,
    scope: str | None = None,
    limit: int = 20,
) -> str:
    """Deterministically enumerate newly indexed documents after a monotonic seq watermark."""
    res = _get_store().recent_documents(since_seq=since_seq, source=source, scope=scope, limit=limit)
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def context_pack(
    task: str,
    cwd: str = "",
    scope: str | None = None,
    audience: str = "swarm",
    max_chars: int = 1800,
) -> str:
    """Build a compact, scope-safe context brief (standing constraints + task facts) for /swarm or subagent workers."""
    res = _get_store().build_context_pack(task=task, cwd=cwd, scope=scope, audience=audience, max_chars=max_chars)
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def memory_status() -> str:
    """Return index counts, vector engine state, tombstones count, and Hermes federation status."""
    return json.dumps(_get_store().status(), ensure_ascii=False, indent=2)


if os.environ.get("ANTIGRAVITY_MEMORY_ACCESS_MODE", os.environ.get("AGENT_BRAIN_ACCESS_MODE", "full")).strip() not in ("ro", "codex-ro"):

    @mcp.tool()
    def memory_add(
        title: str,
        content: str,
        scope: str = "global",
        trust_tier: str = "agent_local",
        evergreen: bool = False,
        valid_to: str | None = None,
    ) -> str:
        """Store a new secret-scrubbed, threat-scanned memory entry. Defaults to agent_local; use user_verified only for explicit user statements."""
        res = _get_store().add_memory(
            title=title,
            content=content,
            scope=scope,
            trust_tier=trust_tier,
            evergreen=evergreen,
            valid_to=valid_to,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def memory_patch(
        doc_id: str,
        old_text: str,
        new_text: str,
        scope: str | None = None,
        valid_to: str | None = None,
        trust_tier: str | None = None,
    ) -> str:
        """Surgically patch an existing vault memory block without clobbering unrelated sections."""
        res = _get_store().patch_memory(
            doc_id=doc_id,
            old_text=old_text,
            new_text=new_text,
            scope=scope,
            valid_to=valid_to,
            trust_tier=trust_tier,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def memory_propose(
        title: str,
        claim: str,
        evidence: str,
        kind: str = "semantic",
        scope: str = "global",
        trust_tier: str = "agent_local",
        valid_to: str | None = None,
    ) -> str:
        """Stage a verified, evidence-backed learning candidate for autonomous nightly consolidation."""
        res = _get_store().propose_memory(
            title=title,
            claim=claim,
            evidence=evidence,
            kind=kind,
            scope=scope,
            trust_tier=trust_tier,
            valid_to=valid_to,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def memory_list_candidates(status: str = "pending", limit: int = 30) -> str:
        """List staged memory candidates filtered by status ('pending', 'promoted', 'discarded', 'all')."""
        res = _get_store().list_candidates(status=status, limit=limit)
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def memory_resolve_candidate(
        candidate_id: str,
        status: str,
        result_doc_id: str | None = None,
        note: str = "",
    ) -> str:
        """Mark a staged memory candidate as 'promoted', 'discarded', or 'superseded' atomically."""
        res = _get_store().resolve_candidate(
            candidate_id=candidate_id,
            status=status,
            result_doc_id=result_doc_id,
            note=note,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def memory_revoke(doc_id: str, reason: str = "") -> str:
        """Permanently tombstone and remove a memory entry by doc_id so backups cannot resurrect it."""
        res = _get_store().revoke_memory(doc_id=doc_id, reason=reason)
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def skill_propose(
        action: str,
        name: str,
        evidence: str,
        verification: str,
        negative_trigger: str = "",
        content: str | None = None,
        old_string: str | None = None,
        new_string: str | None = None,
        base_sha256: str | None = None,
    ) -> str:
        """Stage a linted, security-scanned skill patch or new umbrella skill candidate (patch existing skills first)."""
        res = propose_skill(
            root_dir=_ROOT,
            action=action,
            name=name,
            evidence=evidence,
            verification=verification,
            negative_trigger=negative_trigger,
            content=content,
            old_string=old_string,
            new_string=new_string,
            base_sha256=base_sha256,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def skill_apply(name: str, force: bool = False) -> str:
        """Autonomously graduate a linted candidate skill/patch into plugins/antigravity-memory/skills/<name>/SKILL.md."""
        res = apply_skill_candidate(root_dir=_ROOT, name=name, force=force)
        return json.dumps(res, ensure_ascii=False, indent=2)


def main() -> None:
    _get_store()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
