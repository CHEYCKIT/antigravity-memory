---
name: memory-consolidate
description: >-
  Use when running autonomous sleep-time memory consolidation and skill
  graduation over your Antigravity Memory vault into curated MEMORY.md updates,
  linted skill patches/graduations, and a clean local Git commit.
---

# Autonomous Memory Consolidation & Skill Graduation Procedure

Run hands-free periodic or manual sleep-time consolidation over your `antigravity-memory` install directory (`$ANTIGRAVITY_MEMORY_ROOT`). Zero user intervention is expected; enforce all deterministic safety and provenance gates strictly.

## Strict Rules

1. **No circular `user_verified` trust:** Never assign `trust_tier="user_verified"` to unattended model inferences. Use `trust_tier="agent_local"` for verified operational/technical facts; reserve `trust_tier="user_verified"` strictly for explicit user statements/preferences quoted from `USER_INPUT`.
2. **Never promote `untrusted_external` content** into `MEMORY.md` or skills.
3. **Preserve provenance & scopes:** Keep `valid_from`, `valid_to`, and `scope` (`global`, `project:<id>`, `private_ops`) accurate. Never mix `private_ops` details into `global` entries.
4. **Never delete history silently:** Retire wrong or superseded facts with `memory_revoke(doc_id, reason)` so `vault/tombstones.jsonl` prevents resurrection.
5. **Patch existing skills first; default to no-op:** Most nights produce 0–2 surgical updates. Never invent skills just to hit a quota. Never infer standing destructive authorization from a one-time task.
6. **Evergreen compaction & `USER.md` drift guard:** Keep global entries in `MEMORY.md` compact (target `<= 18` global entries). Merge overlapping policy entries via `memory_patch` + `memory_revoke` instead of appending duplicates. Check `vault/USER.md` against explicit newer user directives and patch contradictions when confirmed.

## Steps

1. **Preflight:** Run `.venv/bin/python scripts/consolidate.py --dry-run` to inspect pending transcripts, `skill_usage`, `vault_hygiene` (evergreen counts, `SessionStart` bytes, oversized chunks, mixed-scope conversations), and vault status.
2. **Enumerate new activity deterministically (paginated):** Read `~/.cache/antigravity-memory/consolidation_watermark.json` (default `last_seq: 0`) and call `memory_recent(since_seq=last_seq, limit=25)`. If `next_seq < head_seq`, paginate from `next_seq` until caught up (or until budget is reached); **never jump directly to `head_seq`** over unprocessed pages.
3. **Review & resolve staged foreground candidates:**
   - Call `memory_list_candidates(status="pending")` and transition every processed candidate via `memory_resolve_candidate(candidate_id, status="promoted"|"discarded"|"superseded", result_doc_id=...)`.
   - Inspect `vault/candidate-skills/*.json` (if present).
4. **Distill, compact & update memories (budgeted):**
   - For confirmed durable updates to existing entries, use `memory_patch(doc_id, old_text, new_text)` (surgical, no clobbering).
   - For newly verified durable facts, prefer `memory_add(..., evergreen=False, trust_tier="agent_local")` for episodic logs or `evergreen=True` only when genuinely cross-session durable (and merge if a topic already exists). Use `trust_tier="user_verified"` ONLY if directly backed by an explicit user preference/statement.
   - Revoke clearly superseded or redundant entries with `memory_revoke(doc_id, reason)`.
   - Verify `vault_hygiene.session_start_manifest_bytes` stays comfortably below `2600` bytes with zero omitted evergreen topics.
5. **Autonomous skill development & graduation:**
   - Use `skill_usage.top_skills` from preflight to prioritize patching high-traffic skills and keep `SKILL.md` files well below `16,000` chars.
   - If a staged candidate in `vault/candidate-skills/` (or a repeated verified procedural lesson across `>=2` independent task lineages, or `1` explicit user correction + reproducible verification) passes `skill_propose` linting & security scanning:
     - **Patch existing skills first** (`read_file` on `plugins/antigravity-memory/skills/<name>/SKILL.md`, then `skill_propose(action="patch", ...)` + `skill_apply(name)`).
     - Graduate a new umbrella skill (`skill_propose(action="create", ...)` + `skill_apply(name)`) ONLY when no existing skill owns the task class and it has explicit verification + negative-trigger criteria.
6. **Commit first, then advance watermark:**
   - Run `.venv/bin/python scripts/consolidate.py --commit` (uses an isolated Git index for `vault/` and `plugins/antigravity-memory/skills/`, scrubs secrets, re-syncs `index.db`, and exits non-zero on failure).
   - **Only after `--commit` succeeds**, write the last actually processed `next_seq` into `~/.cache/antigravity-memory/consolidation_watermark.json`.
