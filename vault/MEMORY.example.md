# Evergreen Memory

<!-- ab:meta {"id":"mem:example:getting-started","title":"Antigravity Memory Vault Layout","source":"agent_brain","trust_tier":"agent_local","scope":"global","valid_from":"2026-01-01T00:00:00+00:00","valid_to":null,"evergreen":true} -->
## Antigravity Memory Vault Layout

- Canonical evergreen facts live in `vault/MEMORY.md` and standing preferences in `vault/USER.md`.
- Retired facts are recorded in `vault/tombstones.jsonl` so older backups or syncs cannot resurrect them.
- Derived FTS5 + `sqlite-vec` indexes live locally in `~/.cache/antigravity-memory/index.db` and can be rebuilt from `vault/` at any time.
