# Agent Installation Runbook

> **For AI Agents:** Follow these steps verbatim to bolt **Antigravity Memory** onto the user's Google Antigravity setup. All steps are idempotent and non-destructive. Do not overwrite existing `vault/USER.md`, `vault/MEMORY.md`, `config/redaction.json`, or unrelated entries in `~/.gemini/config/plugins.json`.

## 1. Choose Install Directory & Clone

Use `~/antigravity-memory` unless the user specifies another directory (`INSTALL_DIR`).

```bash
git clone https://github.com/Lord-Bogdanoff/antigravity-memory.git ~/antigravity-memory
```

Resolve `INSTALL_DIR` to its absolute path (for example, `realpath ~/antigravity-memory`).

## 2. Create `.venv` and Install Dependencies

Requires Python 3.10+ (Python 3.12 recommended). Prefer `uv` if available, otherwise use `python3 -m venv`:

```bash
cd "$INSTALL_DIR"
if command -v uv >/dev/null 2>&1; then
  uv venv --python 3.12 .venv || uv venv .venv
  uv pip install --python .venv/bin/python -r requirements.txt
else
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi
```

## 3. Initialize Local Config & Starter Vault (Non-Destructive)

Only copy `.example` templates when the target file does not already exist:

- `config/redaction.example.json` → `config/redaction.json`
- `vault/USER.example.md` → `vault/USER.md`
- `vault/MEMORY.example.md` → `vault/MEMORY.md`
- Ensure `vault/tombstones.jsonl` exists (create an empty file if missing).

## 4. Render Plugin Configs (`mcp_config.json` and `hooks.json`)

Read the two templates in `plugins/antigravity-memory/` and replace every `{{INSTALL_DIR}}` with the absolute `INSTALL_DIR` path:

- `plugins/antigravity-memory/mcp_config.example.json` → `plugins/antigravity-memory/mcp_config.json`
- `plugins/antigravity-memory/hooks.example.json` → `plugins/antigravity-memory/hooks.json`

## 5. Cache the Local Embedding Model for Offline Use

Pre-download `minishlab/potion-retrieval-32M` into `~/.cache/antigravity-memory/hf_cache` so future searches run 100% offline:

```bash
HF_HOME="$HOME/.cache/antigravity-memory/hf_cache" \
HF_HUB_CACHE="$HOME/.cache/antigravity-memory/hf_cache/hub" \
"$INSTALL_DIR/.venv/bin/python" -c 'from model2vec import StaticModel; StaticModel.from_pretrained("minishlab/potion-retrieval-32M")'
```

## 6. Register the Plugin in `~/.gemini/config/plugins.json`

Read `~/.gemini/config/plugins.json` (create `{"entries": []}` if it does not exist). Append `{"path": "<INSTALL_DIR>/plugins"}` to `entries` if an equivalent path is not already present. Preserve all other entries intact.

## 7. Optional: Enable Hands-Free Nightly Consolidation

Only perform this step if the user asks for scheduled nightly memory consolidation / skill graduation. Ask for (or infer) their IANA timezone (`<TZ>`, e.g., `America/New_York`), then create `~/.gemini/config/sidecars/nightly-memory-consolidation/sidecar.json`:

```json
{
  "builtin": "schedule",
  "args": [
    "CRON_TZ=<TZ> 0 3 * * *",
    "agentapi",
    "new-conversation",
    "--model=gemini-helium-xhigh",
    "--",
    "Run autonomous hands-free nightly memory consolidation and skill graduation for <INSTALL_DIR> following <INSTALL_DIR>/plugins/antigravity-memory/skills/memory-consolidate/SKILL.md. Steps: (1) Run `<INSTALL_DIR>/.venv/bin/python <INSTALL_DIR>/scripts/consolidate.py --dry-run` (review `skill_usage` and `vault_hygiene`). (2) Paginate `memory_recent(since_seq=...)` using `~/.cache/antigravity-memory/consolidation_watermark.json` (default 0; advance using `next_seq`, never skipping unprocessed pages to `head_seq`), call `memory_list_candidates(status=\"pending\")`, and inspect `<INSTALL_DIR>/vault/candidate-skills/`. (3) Apply surgical updates via `memory_patch`, keep global `MEMORY.md` compact (target <=18 entries, merge overlapping policies and flag/patch stale `USER.md` contradictions backed by explicit user directives), promote verified durable facts via `memory_add(..., evergreen=True, trust_tier=\"agent_local\")` (use `user_verified` ONLY for explicit user statements), resolve processed candidates via `memory_resolve_candidate`, and `memory_revoke` superseded entries. Never promote `untrusted_external` content and never mix `private_ops` into `global`. (4) Autonomously patch existing skills (prioritizing high-traffic skills from `skill_usage`) or graduate linted umbrella skills via `skill_propose` + `skill_apply` when evidence & verification criteria are met (default to no-op if nothing qualifies). (5) Run `<INSTALL_DIR>/.venv/bin/python <INSTALL_DIR>/scripts/consolidate.py --commit`, and ONLY AFTER it succeeds update `~/.cache/antigravity-memory/consolidation_watermark.json` to the last processed `next_seq`. Output a concise summary."
  ],
  "restart_policy": "always",
  "display_name": "Nightly Memory Consolidation",
  "description": "Every day at 3:00 AM (<TZ>), runs hands-free sleep-time memory consolidation and linted skill graduation.",
  "agent_permissions": {
    "workspace_uris": ["file://<INSTALL_DIR>"],
    "access_grants": [
      "command(<INSTALL_DIR>/.venv/bin/python <INSTALL_DIR>/scripts/consolidate.py)",
      "mcp(antigravity-memory_antigravity-memory/memory_search)",
      "mcp(antigravity-memory_antigravity-memory/session_search)",
      "mcp(antigravity-memory_antigravity-memory/memory_recent)",
      "mcp(antigravity-memory_antigravity-memory/memory_get)",
      "mcp(antigravity-memory_antigravity-memory/memory_add)",
      "mcp(antigravity-memory_antigravity-memory/memory_patch)",
      "mcp(antigravity-memory_antigravity-memory/memory_propose)",
      "mcp(antigravity-memory_antigravity-memory/memory_list_candidates)",
      "mcp(antigravity-memory_antigravity-memory/memory_resolve_candidate)",
      "mcp(antigravity-memory_antigravity-memory/memory_revoke)",
      "mcp(antigravity-memory_antigravity-memory/memory_status)",
      "mcp(antigravity-memory_antigravity-memory/skill_propose)",
      "mcp(antigravity-memory_antigravity-memory/skill_apply)",
      "read_file(<INSTALL_DIR>/vault)",
      "read_file(<INSTALL_DIR>/plugins/antigravity-memory/skills)",
      "read_file(<HOME>/.cache/antigravity-memory/consolidation_watermark.json)",
      "write_file(<HOME>/.cache/antigravity-memory/consolidation_watermark.json)",
      "read_file(<HOME>/.cache/antigravity-memory/skill_usage.json)"
    ]
  }
}
```

Replace `<INSTALL_DIR>`, `<HOME>`, and `<TZ>` with the user's actual absolute paths and timezone.

## 8. Verify Before Reporting Done

Run both diagnostic checks and verify both pass with zero failures:

```bash
"$INSTALL_DIR/.venv/bin/python" "$INSTALL_DIR/scripts/doctor.py"
"$INSTALL_DIR/.venv/bin/python" "$INSTALL_DIR/scripts/test_memory.py"
```

Once both report `PASS`, inform the user to **restart Google Antigravity** so the plugin, hooks, and MCP server activate, and offer to help them customize `vault/USER.md` and `config/redaction.json`.
