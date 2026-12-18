#!/usr/bin/env bash
set -euo pipefail

# Bolt-on installer for Antigravity Memory
# Usage:
#   ./install.sh [--with-nightly] [--tz America/New_York] [--skip-plugin-register] [--skip-model-warmup]

INSTALL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WITH_NIGHTLY=0
SKIP_PLUGIN_REGISTER=0
SKIP_MODEL_WARMUP=0
TZ_NAME="UTC"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --with-nightly)
      WITH_NIGHTLY=1
      shift
      ;;
    --tz)
      TZ_NAME="${2:?Missing timezone after --tz}"
      shift 2
      ;;
    --skip-plugin-register)
      SKIP_PLUGIN_REGISTER=1
      shift
      ;;
    --skip-model-warmup)
      SKIP_MODEL_WARMUP=1
      shift
      ;;
    -h|--help)
      sed -n '3,6p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

echo "==> Installing Antigravity Memory in: ${INSTALL_DIR}"

# 1. Create Python virtual environment and install dependencies
if command -v uv >/dev/null 2>&1; then
  echo "==> Creating .venv with uv..."
  uv venv --python 3.12 "${INSTALL_DIR}/.venv" 2>/dev/null || uv venv "${INSTALL_DIR}/.venv"
  uv pip install --python "${INSTALL_DIR}/.venv/bin/python" -r "${INSTALL_DIR}/requirements.txt"
else
  PYTHON_CMD="$(command -v python3.12 || command -v python3 || true)"
  if [[ -z "${PYTHON_CMD}" ]]; then
    echo "Error: python3 (3.10+) or uv is required." >&2
    exit 1
  fi
  echo "==> Creating .venv with ${PYTHON_CMD}..."
  "${PYTHON_CMD}" -m venv "${INSTALL_DIR}/.venv"
  "${INSTALL_DIR}/.venv/bin/python" -m pip install --upgrade pip >/dev/null
  "${INSTALL_DIR}/.venv/bin/python" -m pip install -r "${INSTALL_DIR}/requirements.txt"
fi

VENV_PY="${INSTALL_DIR}/.venv/bin/python"

# 2. Initialize local config & starter vault files (non-destructive)
if [[ ! -f "${INSTALL_DIR}/config/redaction.json" ]]; then
  cp "${INSTALL_DIR}/config/redaction.example.json" "${INSTALL_DIR}/config/redaction.json"
  echo "==> Created config/redaction.json from template"
fi
if [[ ! -f "${INSTALL_DIR}/vault/USER.md" ]]; then
  cp "${INSTALL_DIR}/vault/USER.example.md" "${INSTALL_DIR}/vault/USER.md"
  echo "==> Created vault/USER.md from template"
fi
if [[ ! -f "${INSTALL_DIR}/vault/MEMORY.md" ]]; then
  cp "${INSTALL_DIR}/vault/MEMORY.example.md" "${INSTALL_DIR}/vault/MEMORY.md"
  echo "==> Created vault/MEMORY.md from template"
fi
if [[ ! -f "${INSTALL_DIR}/vault/tombstones.jsonl" ]]; then
  : > "${INSTALL_DIR}/vault/tombstones.jsonl"
fi

# 3. Render plugin mcp_config.json and hooks.json with exact install path
"${VENV_PY}" - "${INSTALL_DIR}" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
plugin_dir = root / "plugins" / "antigravity-memory"
for src_name, dst_name in (
    ("mcp_config.example.json", "mcp_config.json"),
    ("hooks.example.json", "hooks.json"),
):
    raw = (plugin_dir / src_name).read_text(encoding="utf-8")
    rendered = raw.replace("{{INSTALL_DIR}}", str(root))
    (plugin_dir / dst_name).write_text(rendered, encoding="utf-8")
print(f"==> Rendered {plugin_dir / 'mcp_config.json'} and {plugin_dir / 'hooks.json'}")
PY

# 4. Pre-warm local offline embedding model (minishlab/potion-retrieval-32M)
if [[ "${SKIP_MODEL_WARMUP}" -eq 0 ]]; then
  echo "==> Caching local embedding model (minishlab/potion-retrieval-32M) for offline use..."
  "${VENV_PY}" - "${INSTALL_DIR}" <<'PY'
import os, sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
cache_dir = Path(os.environ.get("ANTIGRAVITY_MEMORY_CACHE_DIR") or Path.home() / ".cache" / "antigravity-memory")
hf_cache = cache_dir / "hf_cache"
hf_cache.mkdir(parents=True, exist_ok=True)
os.environ["HF_HOME"] = str(hf_cache)
os.environ["HF_HUB_CACHE"] = str(hf_cache / "hub")
from model2vec import StaticModel
StaticModel.from_pretrained("minishlab/potion-retrieval-32M")
print(f"==> Model cached at {hf_cache}")
PY
fi

# 5. Register plugin directory in ~/.gemini/config/plugins.json (idempotent)
if [[ "${SKIP_PLUGIN_REGISTER}" -eq 0 ]]; then
  "${VENV_PY}" - "${INSTALL_DIR}" <<'PY'
import json, sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
plugins_path = str(root / "plugins")
cfg_path = Path.home() / ".gemini" / "config" / "plugins.json"
cfg_path.parent.mkdir(parents=True, exist_ok=True)

data = {"entries": []}
if cfg_path.exists():
    try:
        parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict) and isinstance(parsed.get("entries"), list):
            data = parsed
    except Exception:
        pass

existing_paths = {
    str(Path(str(e.get("path", ""))).expanduser().resolve())
    for e in data["entries"]
    if isinstance(e, dict) and e.get("path")
}
if plugins_path not in existing_paths:
    data["entries"].append({"path": plugins_path})
    cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"==> Registered {plugins_path} in {cfg_path}")
else:
    print(f"==> Plugin directory already registered in {cfg_path}")
PY
fi

# 6. Optional: install nightly sleep-time consolidation sidecar
if [[ "${WITH_NIGHTLY}" -eq 1 ]]; then
  "${VENV_PY}" - "${INSTALL_DIR}" "${TZ_NAME}" <<'PY'
import json, sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
tz_name = sys.argv[2]
cache_dir = Path.home() / ".cache" / "antigravity-memory"
sidecar_dir = Path.home() / ".gemini" / "config" / "sidecars" / "nightly-memory-consolidation"
sidecar_dir.mkdir(parents=True, exist_ok=True)
sidecar_path = sidecar_dir / "sidecar.json"

py_bin = str(root / ".venv" / "bin" / "python")
consolidate_py = str(root / "scripts" / "consolidate.py")
skill_md = str(root / "plugins" / "antigravity-memory" / "skills" / "memory-consolidate" / "SKILL.md")
watermark_json = str(cache_dir / "consolidation_watermark.json")

prompt = (
    f"Run autonomous hands-free nightly memory consolidation and skill graduation for {root} "
    f"following {skill_md}. Steps: "
    f"(1) Run `{py_bin} {consolidate_py} --dry-run`. "
    f"(2) Paginate `memory_recent(since_seq=...)` using `{watermark_json}` (default 0; advance using `next_seq`, never skipping unprocessed pages to `head_seq`), "
    f"call `memory_list_candidates(status=\"pending\")`, and inspect `{root / 'vault' / 'candidate-skills'}/`. "
    f"(3) Apply surgical updates via `memory_patch`, promote verified durable facts via `memory_add(..., evergreen=True, trust_tier=\"agent_local\")` "
    f"(use `user_verified` ONLY for explicit user statements), resolve processed candidates via `memory_resolve_candidate`, and `memory_revoke` superseded entries. "
    f"Never promote `untrusted_external` content and never mix `private_ops` into `global`. "
    f"(4) Autonomously patch existing skills or graduate linted umbrella skills via `skill_propose` + `skill_apply` when evidence & verification criteria are met (default to no-op if nothing qualifies). "
    f"(5) Run `{py_bin} {consolidate_py} --commit`, and ONLY AFTER it succeeds update `{watermark_json}` to the last processed `next_seq`. Output a concise summary."
)

sidecar = {
    "builtin": "schedule",
    "args": [
        f"CRON_TZ={tz_name} 0 3 * * *",
        "agentapi",
        "new-conversation",
        "--model=gemini-4-hydrogen-xhigh",
        "--",
        prompt,
    ],
    "restart_policy": "always",
    "display_name": "Nightly Memory Consolidation",
    "description": f"Every day at 3:00 AM ({tz_name}), runs hands-free sleep-time memory consolidation and linted skill graduation over {root}.",
    "agent_permissions": {
        "workspace_uris": [f"file://{root}"],
        "access_grants": [
            f"command({py_bin} {consolidate_py})",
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
            f"read_file({root / 'vault'})",
            f"read_file({root / 'plugins' / 'antigravity-memory' / 'skills'})",
            f"read_file({watermark_json})",
            f"write_file({watermark_json})",
        ],
    },
}
sidecar_path.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
print(f"==> Installed nightly consolidation sidecar at {sidecar_path} (3:00 AM {tz_name})")
PY
fi

# 7. Run initial sync & full-stack doctor check
echo "==> Running diagnostic verification..."
"${VENV_PY}" "${INSTALL_DIR}/scripts/doctor.py"

echo ""
echo "Done! Restart Google Antigravity to activate the Antigravity Memory plugin."
