# Antigravity Memory

**A local-first, privacy-hardened memory and autonomous skill-learning layer you can bolt onto Google Antigravity in two minutes.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Local-First](https://img.shields.io/badge/Storage-Local%20Markdown%20%2B%20SQLite-2ea44f.svg)](#architecture)
[![MCP](https://img.shields.io/badge/Protocol-MCP%20Stdio%20(14%20Tools)-6f42c1.svg)](#mcp-tool-reference)

Antigravity Memory gives your Antigravity agents **persistent cross-session recall**, **automatic background transcript indexing**, **strict privacy compartmentalization**, and **linted autonomous skill evolution**—running 100% locally with zero external API keys, zero cloud sync, and near-zero token overhead.

---

## Why Antigravity Memory?

Most agent memory setups fail in one of two ways: either they dump huge static files into every prompt (burning tokens and breaking prompt caches), or they spawn noisy background LLM loops that hallucinate rules and leak secrets. Antigravity Memory is engineered around **deterministic local infrastructure** and **evidence-gated learning**.

| Feature | Concrete Benefit |
| :--- | :--- |
| **Hybrid Local Search (FTS5 + `sqlite-vec` RRF)** | Combines stopword-filtered keyword precision (SQLite BM25) with exact local vector scoring (`minishlab/potion-retrieval-32M`, `RRF_K=20`, gentle `1.03x` `user_verified` tie-breaker, `VEC_MAX_L2=1.22` noise cutoff, 100% offline after first install)—fast, accurate recall with **$0 embedding API cost**. |
| **Cache-Safe Static `SessionStart` Manifest** | Injects a deterministic, scope-filtered `<= 2.6 KB` index of your standing preferences (`vault/USER.md`) and evergreen topic headings (`vault/MEMORY.md`). Your prompt cache stays warm and agents fetch full details on demand via `memory_get`. |
| **Non-Blocking `< 50 ms` Transcript Indexing** | The `Stop` hook spawns a detached, lock-serialized indexer that incrementally reads new turns by byte offset into bounded `<= 3.5 KB` chunks—never delaying your replies and never truncating long responses. |
| **Contradiction & Freshness Controls** | First-class `supersedes=<doc_id>` performs atomic Markdown-backed replacement with chained startup crash recovery (`A -> B -> C`), ID-only retirement (separate from permanent hash-blocking `memory_revoke`), channel-aware `similar_existing` duplicate warnings (hybrid + FTS-only), `last_verified` separate from `updated_at`, and shared eligibility across search, `SessionStart`, `PreInvocation`, and `context_pack`. |
| **Zero-Nag Active Learning** | Instead of burning tens of thousands of tokens on per-turn background LLM reviewers, the foreground agent stages verified facts (`memory_propose`) and skill improvements (`skill_propose`) while concrete proof is already in context. |
| **Linted Autonomous Skill Graduation** | Repeated verified workflows (`>= 2` independent sessions, or an explicit user correction) can patch existing `SKILL.md` files or graduate new skills automatically—guarded by YAML/size linting, differential secret & prompt-injection scanning, and `base_sha256` optimistic locking. |
| **Defense-in-Depth Privacy & Scopes** | Automatically scrubs API keys, PEM keys, Bearer tokens, and `.env` secrets; scans for prompt injections and invisible Unicode overrides; isolates `private_ops` (sticky across entire conversations and retroactive on re-index), `project:<repo>`, and `global` scopes; and enforces read-only (`ro`) mode for external or cross-vendor clients. |
| **Git-Native Markdown Source of Truth** | Every durable memory lives in human-readable Markdown (`vault/USER.md`, `vault/MEMORY.md`). SQLite (`~/.cache/antigravity-memory/index.db`) is a disposable derived index you can rebuild anytime, and `vault/tombstones.jsonl` guarantees revoked facts stay deleted forever. |
| **Isolated Nightly Consolidation** | Optional hands-free 3:00 AM consolidation paginates new activity via monotonic `seq` watermarks, reports `skill_usage` + `vault_hygiene` (evergreen counts, `SessionStart` bytes, oversized chunks, mixed-scope conversations), compacts overlapping entries, and commits vault/skill updates using an isolated temporary `GIT_INDEX_FILE`. |

---

## Install With Your Agent

No shell scripts to audit or manual config editing required—just point your Antigravity agent at this repo and tell it to add it to your setup:

> **Prompt:**
> ```text
> Add https://github.com/Lord-Bogdanoff/antigravity-memory to my Antigravity setup following its AGENT_INSTALL.md.
> ```

Want hands-free 3:00 AM sleep-time consolidation and skill graduation too?

> **Prompt (with nightly consolidation):**
> ```text
> Add https://github.com/Lord-Bogdanoff/antigravity-memory to my Antigravity setup following its AGENT_INSTALL.md, and enable nightly consolidation for my timezone.
> ```

Your agent will follow **[AGENT_INSTALL.md](AGENT_INSTALL.md)** to clone the repo, create an isolated `.venv`, pre-cache the local offline embedding model, initialize starter `vault/` and `config/redaction.json` templates without overwriting anything, register the plugin in `~/.gemini/config/plugins.json`, and run `scripts/doctor.py` + `scripts/test_memory.py` to verify every check passes before asking you to restart Antigravity.

### Already Installed? Update With Your Agent

> **Prompt (update existing install):**
> ```text
> Update my Antigravity Memory installation to the latest version from https://github.com/Lord-Bogdanoff/antigravity-memory following the "Upgrading an Existing Installation" section of its AGENT_INSTALL.md.
> ```

### Customize After Install (Optional)

- Edit **`vault/USER.md`** to add your standing preferences and coding rules (injected cleanly at session start).
- Edit **`vault/MEMORY.md`** to seed any evergreen architecture or environment facts.
- Edit **`config/redaction.json`** to add your own sensitive path/keyword hints under `private_ops_path_hints` (anything matching is automatically isolated to `private_ops` and blocked from `global` manifests and read-only MCP clients).

---

## Architecture

```mermaid
flowchart LR
    subgraph Antigravity["Google Antigravity Session"]
        SS["SessionStart Hook<br/>(<=2.6 KB deterministic manifest)"]
        PI["PreInvocation Hook<br/>(historical cue detector)"]
        PT["PostToolUse Hook<br/>(SKILL.md view tracker)"]
        ST["Stop Hook<br/>(<50 ms detached indexer)"]
        AG["Agent + AGENTS.md Rules"]
    end

    subgraph Storage["Local-First Storage"]
        V["vault/ (Canonical Markdown)<br/>USER.md · MEMORY.md · tombstones.jsonl"]
        DB["~/.cache/antigravity-memory/index.db<br/>SQLite FTS5 + sqlite-vec (RRF)"]
        CS["vault/candidate-skills/<br/>Linted staged patches & skills"]
    end

    subgraph MCP["antigravity-memory MCP Server"]
        READ["Read / Recall (6 tools)<br/>memory_search · session_search · memory_get<br/>memory_recent · context_pack · memory_status"]
        WRITE["Write / Learn (8 tools, full mode only)<br/>memory_add · memory_patch · memory_revoke<br/>memory_propose · list/resolve_candidate<br/>skill_propose · skill_apply"]
    end

    SS --> AG
    PI --> AG
    AG <--> READ
    AG <--> WRITE
    PT --> DB
    ST -->|"byte-offset bounded chunks"| DB
    V <-->|"vault_lock() + sync"| DB
    WRITE --> V
    WRITE --> CS
    CS -->|"skill_apply()"| SK["plugins/antigravity-memory/skills/"]
```

---

## What Gets Wired Into Antigravity

When registered as an Antigravity plugin (`plugins/antigravity-memory/`), four lightweight components work together automatically:

1. **Hooks (`hooks.json`):**
   - `SessionStart` ([session_start.py](plugins/antigravity-memory/hooks/session_start.py)) — Emits a deterministic, cache-friendly manifest filtered to the active workspace's scope (`global` + matching `project:<repo>`, never leaking `private_ops` into general sessions).
   - `PreInvocation` ([pre_invocation.py](plugins/antigravity-memory/hooks/pre_invocation.py)) — Fires on turn 0 for explicit historical references or eligible scoped project/entity tokens from `vault/MEMORY.md` (never surfacing `private_ops` entities in non-private sessions).
   - `PostToolUse` ([post_tool_skill_usage.py](plugins/antigravity-memory/hooks/post_tool_skill_usage.py)) — Concurrency-safe (`flock`) usage counter for `SKILL.md` reads stored in `~/.cache/antigravity-memory/skill_usage.json`.
   - `Stop` ([stop_hook.py](plugins/antigravity-memory/hooks/stop_hook.py)) — Spawns [index_transcript.py](scripts/index_transcript.py) detached in `< 50 ms` (with `workspacePaths` fallback), incrementally indexing `transcript_full.jsonl` with secret scrubbing, sticky per-conversation `private_ops` isolation, and real `tool_calls` exit-code markers.
2. **Standing Rules ([AGENTS.md](plugins/antigravity-memory/rules/AGENTS.md)):** Instructs the agent when to recall, how to stage verified learnings without nagging, how to respect trust tiers, and how to compartmentalize `private_ops`.
3. **Consolidation Skill ([memory-consolidate/SKILL.md](plugins/antigravity-memory/skills/memory-consolidate/SKILL.md)):** Deterministic sleep-time runbook for paginating `memory_recent`, resolving candidates, applying surgical `memory_patch` updates, graduating qualifying skills, and committing cleanly.
4. **Stdio MCP Server ([antigravity_memory/server.py](antigravity_memory/server.py)):** Exposes 14 tools in `full` mode, or 6 strictly read-only, `private_ops`-filtered tools in `ro` mode.

---

## MCP Tool Reference

### Read & Recall (`full` and `ro` modes)

| Tool | Purpose |
| :--- | :--- |
| `memory_search` | Hybrid FTS5 + vector RRF search. Defaults to `mode="facts"` with curated facts strictly in `results` and any unverified transcript fallbacks separated into `historical_fallback` (tagged by `kind`). |
| `session_search` | Dedicated search across past Antigravity conversation transcripts (lineage-deduplicated, with optional read-only Hermes session federation if `~/.hermes/state.db` exists). |
| `memory_get` | Fetches full redacted content and metadata by `doc_id` (or `id`), with safe UTF-8 byte pagination (`offset`, `max_bytes`). |
| `memory_recent` | Deterministically enumerates newly indexed documents after a monotonic `since_seq` watermark (`next_seq`, `head_seq`). |
| `context_pack` | Builds a compact, scope-safe brief (standing constraints + relevant facts, `private_ops` excluded) for briefing `/swarm` or subagent workers. |
| `memory_status` | Reports document counts by source/scope/trust tier, transcript cursors, tombstone count, vector engine health, and privacy-safe `query_telemetry` (latency p50/p95 + zero-hit rate, never storing query text). |

### Active Learning & Vault Management (`full` mode only)

| Tool | Purpose |
| :--- | :--- |
| `memory_add` | Stores a new secret-scrubbed, threat-scanned entry in `vault/MEMORY.md` (or episodic store). Supports atomic `supersedes=<doc_id>` and returns `similar_existing` warnings on evergreen writes. |
| `memory_patch` | Surgically edits an existing vault block in place (under interprocess `vault_lock()`). Tracks `updated_at` separately from `last_verified` (only bumped when `verified=True`). |
| `memory_revoke` | Permanently removes an entry and records its ID + hash in `vault/tombstones.jsonl` so older backups can never resurrect it. |
| `memory_propose` | Stages an evidence-backed learning candidate for review/consolidation without polluting `MEMORY.md` mid-task. |
| `memory_list_candidates` | Lists staged memory candidates by status (`pending`, `promoted`, `discarded`, `all`). |
| `memory_resolve_candidate` | Atomically marks a staged candidate as `promoted`, `discarded`, or `superseded`. |

### Linted Skill Graduation (`full` mode only)

| Tool | Purpose |
| :--- | :--- |
| `skill_propose` | Lints and differentially security-scans a skill patch (`action="patch"`) or new umbrella skill (`action="create"`), deduplicating evidence by `lineage_id` / session/commit/PR reference so reworded claims from one session count once. |
| `skill_apply` | Enforces the graduation state machine (`status == "staged"`, `base_sha256` match for patches, `>= 2` independent evidence lineages + `negative_trigger` for new skills) and atomically writes `plugins/antigravity-memory/skills/<name>/SKILL.md`. |

---

## Privacy, Trust Tiers & Security Model

- **Three Scopes (`scope`):**
  - `global` — General engineering, tooling, and preferences available across sessions.
  - `project:<repo>` — Automatically inferred from the nearest `.git` root (disambiguating generic names like `src` or `app` with their parent directory).
  - `private_ops` — Sensitive personal, financial, or internal infrastructure data. Filtered out of non-private `SessionStart` manifests, `context_pack`, and all `ro` MCP clients.
- **Three Trust Tiers (`trust_tier`):**
  - `user_verified` — Reserved strictly for explicit user statements and preferences. Unattended consolidation never self-certifies `user_verified`.
  - `agent_local` — Verified operational/technical findings discovered during sessions (treated as notes to re-verify live when acting on critical systems).
  - `untrusted_external` — External content that is never promoted into evergreen rules or skills.
- **Deterministic Scrubbing & Threat Scanning ([redactor.py](antigravity_memory/redactor.py)):**
  - Redacts PEM private keys, OpenAI/Anthropic/Google/GitHub/AWS/Slack keys, Bearer/Authorization headers, `.env` secrets, and 64-hex private-key literals before disk writes.
  - Blocks prompt-injection patterns, shell secret exfiltration commands, SSH persistence writes, and bidirectional/invisible Unicode overrides (while allowing normal emoji ZWJ sequences).
- **Read-Only Mode for External Agents:** Run `server.py` with `ANTIGRAVITY_MEMORY_ACCESS_MODE=ro` to expose only the 6 read-only tools and hard-exclude all `private_ops` documents at the SQL layer.

---

## Operations, Diagnostics & Testing

Run the non-destructive diagnostic suite anytime:

```bash
.venv/bin/python scripts/doctor.py
```

Run the isolated temporary-directory regression suite (tests privacy isolation, concurrent `MEMORY.md` patching, transcript file-switch chunking, skill graduation gates, isolated Git commits, and hooks):

```bash
.venv/bin/python scripts/test_memory.py
.venv/bin/python scripts/eval_retrieval.py
.venv/bin/python scripts/eval_retrieval.py --no-vectors
```

### Retrieval Benchmark Scorecard (`v1.1` vs `v1.2.2`)

`scripts/eval_retrieval.py` reports `retrieval_mode` (`hybrid` or `fts_only`), `sqlite_vec_loaded`, and `embeddings_active` explicitly so degraded runs cannot masquerade as full hybrid passes.

| Metric | v1.1 | v1.2.2 |
| :--- | :---: | :---: |
| Recall@1 | 100% | 100% |
| Recall@5 | 100% | 100% |
| MRR | 1.000 | 1.000 |
| Negative-test false positives | 3 | 0 |
| Stale recall rate | 33.33% | 0% |
| Read-only privacy leaks | 0 | 0 |
| Negative cases passed | 4/7 | 7/7 |
| Zero-overlap semantic recall (`car`/`dog`/`doctor`) | — | 3/3 hybrid, 0/3 FTS-only |

Run manual consolidation dry-run, legacy rechunking, or commit:

```bash
.venv/bin/python scripts/consolidate.py --dry-run
.venv/bin/python scripts/consolidate.py --rechunk-oversized
.venv/bin/python scripts/consolidate.py --commit
```

### Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `ANTIGRAVITY_MEMORY_ROOT` | Repo root | Directory containing `vault/`, `config/`, and `plugins/` |
| `ANTIGRAVITY_MEMORY_CACHE_DIR` | `~/.cache/antigravity-memory` | Derived SQLite `index.db`, `hf_cache/`, locks, logs, and watermark |
| `ANTIGRAVITY_MEMORY_ACCESS_MODE` | `full` | Set to `ro` to disable all write tools and exclude `private_ops` |
| `HERMES_DB_PATH` | `~/.hermes/state.db` | Optional read-only federation into an existing local Hermes database |

---

## Repository Layout

```text
antigravity-memory/
├── AGENT_INSTALL.md                         # Deterministic agent-install runbook
├── antigravity_memory/
│   ├── server.py                            # Stdio MCP server (14 full / 6 ro tools)
│   ├── store.py                             # SQLite FTS5 + sqlite-vec RRF + vault_lock
│   ├── redactor.py                          # Secret scrubbing, threat scan & scope classifier
│   └── skill_linter.py                      # Deterministic skill linter & graduation gate
├── plugins/antigravity-memory/
│   ├── plugin.json                          # Antigravity plugin manifest
│   ├── mcp_config.example.json              # Rendered -> mcp_config.json during setup
│   ├── hooks.example.json                   # Rendered -> hooks.json during setup
│   ├── hooks/                               # SessionStart, PreInvocation, PostToolUse, Stop
│   ├── rules/AGENTS.md                      # Standing memory & active-learning rules
│   └── skills/memory-consolidate/SKILL.md   # Nightly consolidation & graduation runbook
├── config/redaction.example.json            # Starter denylist & private_ops hints
├── vault/                                   # Starter USER.example.md, MEMORY.example.md
└── scripts/
    ├── index_transcript.py                  # Incremental bounded transcript indexer
    ├── consolidate.py                       # Dry-run / commit vault scrubber & isolated Git commit
    ├── doctor.py                            # Full-stack health & privacy leak check
    └── test_memory.py                       # Isolated regression test suite
```

---

## Cross-Agent Setup (Codex CLI, Claude Code, Cursor & Any MCP Client)

Because the server speaks standard **MCP over stdio**, the same local vault and index can be shared across coding agents. Use `ANTIGRAVITY_MEMORY_ACCESS_MODE=ro` for external or cross-vendor clients so write tools are removed and `private_ops` entries are hard-excluded at the SQL layer.

### OpenAI Codex CLI (`ro`)

```bash
codex mcp add antigravity-memory \
  --env ANTIGRAVITY_MEMORY_ACCESS_MODE=ro \
  --env ANTIGRAVITY_MEMORY_ROOT="$HOME/antigravity-memory" \
  -- "$HOME/antigravity-memory/.venv/bin/python" "$HOME/antigravity-memory/antigravity_memory/server.py"
```

### Generic MCP JSON (`claude_desktop_config.json`, Cursor, Windsurf, etc.)

```json
{
  "mcpServers": {
    "antigravity-memory": {
      "command": "/path/to/antigravity-memory/.venv/bin/python",
      "args": ["/path/to/antigravity-memory/antigravity_memory/server.py"],
      "env": {
        "ANTIGRAVITY_MEMORY_ROOT": "/path/to/antigravity-memory",
        "ANTIGRAVITY_MEMORY_ACCESS_MODE": "ro"
      }
    }
  }
}
```

Set `ANTIGRAVITY_MEMORY_ACCESS_MODE` to `full` only for trusted local clients that should be allowed to write to your vault.

---

## License

MIT — see [LICENSE](LICENSE).
