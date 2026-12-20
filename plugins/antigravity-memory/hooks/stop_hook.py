"""Non-blocking fail-open Stop hook that spawns detached transcript indexing in <50ms."""

from __future__ import annotations

import json
import os
import subprocess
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

from antigravity_memory.redactor import is_denied_path, load_redaction_config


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

        conv_id = str(payload.get("conversationId") or "").strip()
        transcript_path = str(payload.get("transcriptPath") or "").strip()
        cwd = str(payload.get("cwd") or "").strip()
        if not cwd:
            ws = payload.get("workspacePaths")
            if isinstance(ws, list) and ws:
                cwd = str(ws[0] or "").strip()
        term_reason = str(payload.get("terminationReason") or "").strip()

        if not conv_id or not transcript_path:
            sys.stdout.write("{}")
            return

        tpath = Path(transcript_path)
        if tpath.name == "transcript.jsonl":
            full_candidate = tpath.with_name("transcript_full.jsonl")
            if full_candidate.exists() and full_candidate.stat().st_size > 0:
                tpath = full_candidate
                transcript_path = str(tpath)

        if not tpath.exists() or tpath.stat().st_size == 0:
            sys.stdout.write("{}")
            return
        if term_reason == "USER_CANCELED" and tpath.stat().st_size < 128:
            sys.stdout.write("{}")
            return

        cfg = load_redaction_config(ROOT)
        if is_denied_path(cwd, cfg) or is_denied_path(transcript_path, cfg):
            sys.stdout.write("{}")
            return

        cache_dir = Path(
            os.environ.get("ANTIGRAVITY_MEMORY_CACHE_DIR")
            or os.environ.get("AGENT_BRAIN_CACHE_DIR")
            or Path.home() / ".cache" / "antigravity-memory"
        )
        cache_dir.mkdir(parents=True, exist_ok=True)
        log_path = cache_dir / "indexer.log"
        venv_py = CODE_ROOT / ".venv" / "bin" / "python"
        py_bin = str(venv_py) if venv_py.exists() else sys.executable
        indexer = CODE_ROOT / "scripts" / "index_transcript.py"

        with log_path.open("ab") as log_f:
            subprocess.Popen(
                [
                    str(py_bin),
                    str(indexer),
                    "--conversation-id",
                    conv_id,
                    "--transcript-path",
                    transcript_path,
                    "--cwd",
                    cwd,
                ],
                stdin=subprocess.DEVNULL,
                stdout=log_f,
                stderr=log_f,
                start_new_session=True,
                close_fds=True,
            )
    except Exception:
        pass
    sys.stdout.write("{}")


if __name__ == "__main__":
    main()
