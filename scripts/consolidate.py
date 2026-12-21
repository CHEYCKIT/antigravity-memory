"""Periodic consolidation & vault maintenance script for Antigravity Memory."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
ROOT = Path(
    os.environ.get("ANTIGRAVITY_MEMORY_ROOT")
    or os.environ.get("AGENT_BRAIN_ROOT")
    or CODE_ROOT
)
for _p in (str(CODE_ROOT), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from antigravity_memory.redactor import infer_scope, is_denied_path, load_redaction_config, scrub_text
from antigravity_memory.store import MemoryStore, _AB_META_RE, _atomic_write_text, _parse_iso_age_days
from scripts.index_transcript import index_one


def _read_tail_max_step(tp: Path, tail_bytes: int = 32768) -> int:
    """Read only the last ~32 KB of a transcript in binary mode to find the latest step_index."""
    try:
        size = tp.stat().st_size
        with tp.open("rb") as f:
            if size > tail_bytes:
                f.seek(size - tail_bytes)
            chunk = f.read().decode("utf-8", errors="replace")
    except Exception:
        return -1
    max_idx = -1
    for line in chunk.splitlines()[-25:]:
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and isinstance(obj.get("step_index"), int):
                max_idx = max(max_idx, obj["step_index"])
        except Exception:
            continue
    return max_idx


def _isolated_git_commit(root_dir: Path, rel_paths: list[str], message: str) -> dict:
    """Commit ONLY rel_paths using an isolated temporary GIT_INDEX_FILE initialized from HEAD."""
    existing_paths = [p for p in rel_paths if (root_dir / p).exists()]
    if not existing_paths:
        return {"committed": False, "reason": "no_paths"}

    with tempfile.TemporaryDirectory(prefix="ab_git_idx_") as td:
        tmp_index = str(Path(td) / "index")
        env = dict(os.environ, GIT_INDEX_FILE=tmp_index)
        # Initialize temp index from HEAD (ignore if repo has no HEAD yet)
        subprocess.run(
            ["git", "-C", str(root_dir), "read-tree", "HEAD"],
            env=env,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            ["git", "-C", str(root_dir), "add", "--", *existing_paths],
            env=env,
            check=True,
        )
        diff = subprocess.run(
            ["git", "-C", str(root_dir), "diff", "--cached", "--name-only"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        changed_files = [f for f in diff.stdout.strip().splitlines() if f]
        if not changed_files:
            return {"committed": False, "reason": "clean"}
        c = subprocess.run(
            ["git", "-C", str(root_dir), "commit", "-m", message],
            env=env,
            capture_output=True,
            text=True,
        )
        if c.returncode != 0:
            raise RuntimeError(f"git commit failed (rc={c.returncode}): {c.stderr.strip() or c.stdout.strip()}")
        # Refresh normal index for those paths so working tree status stays in sync with HEAD
        subprocess.run(
            ["git", "-C", str(root_dir), "reset", "--mixed", "HEAD", "--", *existing_paths],
            capture_output=True,
            text=True,
        )
        return {"committed": True, "files": changed_files, "stdout": c.stdout.strip()}

_TEMP_PREFIXES = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")


def _is_temp_path(p: str) -> bool:
    if not p:
        return False
    norm = p.replace("\\", "/")
    if norm in ("/tmp", "/private/tmp"):
        return True
    return any(norm.startswith(pref) for pref in _TEMP_PREFIXES)


def _discover_transcripts(cfg: dict, max_age_days: int | None = None) -> tuple[list[tuple[str, Path]], int]:
    """Discover one canonical transcript file per conversation (preferring transcript_full.jsonl)."""
    gemini_dir = Path.home() / ".gemini"
    cutoff = (time.time() - max_age_days * 86400.0) if max_age_days is not None else None
    found: dict[str, Path] = {}
    skipped_dirs = 0
    for base_name in ("antigravity", "antigravity-cli", "antigravity-ide"):
        brain_dir = gemini_dir / base_name / "brain"
        if not brain_dir.exists():
            continue
        try:
            conv_dirs = sorted(brain_dir.iterdir())
        except PermissionError:
            skipped_dirs += 1
            continue
        for conv_dir in conv_dirs:
            try:
                if not conv_dir.is_dir():
                    continue
                logs_dir = conv_dir / ".system_generated" / "logs"
                tp = logs_dir / "transcript_full.jsonl"
                if not tp.exists():
                    tp = logs_dir / "transcript.jsonl"
                if not tp.exists() or tp.stat().st_size == 0:
                    continue
                if is_denied_path(str(tp), cfg):
                    continue
                if cutoff is not None and tp.stat().st_mtime < cutoff:
                    continue
                found[conv_dir.name] = tp
            except PermissionError:
                skipped_dirs += 1
                continue
    return sorted(found.items(), key=lambda kv: kv[0]), skipped_dirs


def _ingest_completed_codex_jobs(
    store: MemoryStore, cache_dir: Path, cfg: dict, dry_run: bool = False
) -> dict[str, int]:
    """Index compact completed codex-bridge job summaries directly into index.db (no Git Markdown bloat)."""
    jobs_dir = cache_dir / "codex-jobs"
    if not jobs_dir.exists():
        return {"pending": 0, "ingested": 0, "skipped_temp": 0}

    with store._db_lock:
        conn = store._connect()
        try:
            seen_ids = {
                r["id"]
                for r in conn.execute("SELECT id FROM documents WHERE source = 'codex_bridge'").fetchall()
            }
        finally:
            conn.close()

    pending = 0
    ingested = 0
    skipped_temp = 0
    rejected_malformed = 0

    for jf in sorted(jobs_dir.glob("codex-*.json")):
        try:
            raw = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            rejected_malformed += 1
            continue
        if not isinstance(raw, dict):
            rejected_malformed += 1
            continue
        if str(raw.get("status") or "") != "done":
            continue
        job_id = str(raw.get("job_id") or jf.stem)
        doc_id = f"codex-job:{job_id}"
        if doc_id in seen_ids:
            continue

        cwd = str(raw.get("cwd") or "").strip()
        if _is_temp_path(cwd) or is_denied_path(cwd, cfg):
            skipped_temp += 1
            continue

        res = raw.get("result")
        if not isinstance(res, dict):
            rejected_malformed += 1
            continue
        final_msg = scrub_text(str(res.get("final_message") or "")).strip()
        if not final_msg:
            continue

        pending += 1
        seen_ids.add(doc_id)
        if dry_run:
            continue

        try:
            ts = float(raw.get("finished_at") or raw.get("created_at") or time.time())
        except (TypeError, ValueError):
            ts = time.time()
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        iso_ts = dt.replace(microsecond=0).isoformat()

        job_name = scrub_text(str(raw.get("name") or job_id)).strip()
        profile = str(raw.get("profile") or "codex")
        snippet = final_msg[:600]
        if len(final_msg) > 600:
            snippet += "\n...(truncated)"

        title = f"Codex {profile}: {job_name}"
        body = (
            f"## {title}\n"
            f"Job `{job_id}` | Profile `{profile}` | CWD `{cwd or '-'}` | Duration {res.get('duration_sec')}s\n\n"
            f"{snippet}"
        )
        scope = infer_scope(f"{title}\n{body}", cwd, cfg)
        ok = store.upsert_document(
            doc_id=doc_id,
            path=str(jf),
            title=title,
            body=body,
            source="codex_bridge",
            trust_tier="agent_local",
            scope=scope,
            valid_from=iso_ts,
            valid_to=None,
            evergreen=False,
        )
        if ok:
            ingested += 1

    return {
        "pending": pending,
        "ingested": ingested,
        "skipped_temp": skipped_temp,
        "rejected_malformed": rejected_malformed,
    }


def _summarize_skill_usage(cache_dir: Path) -> dict:
    usage_path = cache_dir / "skill_usage.json"
    if not usage_path.exists():
        return {"tracked_skills": 0, "top_skills": []}
    try:
        data = json.loads(usage_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"tracked_skills": 0, "top_skills": []}
        ranked = sorted(
            (
                {
                    "name": k,
                    "views": int((v or {}).get("views", 0)),
                    "last_viewed_at": (v or {}).get("last_viewed_at"),
                }
                for k, v in data.items()
                if isinstance(v, dict)
            ),
            key=lambda item: item["views"],
            reverse=True,
        )
        return {"tracked_skills": len(ranked), "top_skills": ranked[:10]}
    except Exception:
        return {"tracked_skills": 0, "top_skills": []}


def _vault_hygiene_summary(root_dir: Path, store: MemoryStore) -> dict:
    with store._db_lock:
        conn = store._connect()
        try:
            ev_rows = conn.execute(
                "SELECT scope, COUNT(*) AS cnt FROM documents WHERE evergreen = 1 GROUP BY scope"
            ).fetchall()
            evergreen_by_scope = {str(r["scope"]): int(r["cnt"]) for r in ev_rows}
            oversized = int(
                conn.execute(
                    "SELECT COUNT(*) FROM documents WHERE source = 'antigravity' AND length(body) > 5000"
                ).fetchone()[0]
            )
            generic_spam = int(
                conn.execute(
                    "SELECT COUNT(*) FROM documents WHERE source = 'antigravity' AND body LIKE '%[tool:GENERIC%'"
                ).fetchone()[0]
            )
            ag_rows = conn.execute("SELECT id, scope FROM documents WHERE source = 'antigravity'").fetchall()
        finally:
            conn.close()

    conv_scopes: dict[str, set[str]] = {}
    for r in ag_rows:
        parts = str(r["id"]).split(":")
        if len(parts) >= 2:
            conv_scopes.setdefault(parts[1], set()).add(str(r["scope"]))
    mixed_convs = sum(1 for sc in conv_scopes.values() if "private_ops" in sc and "global" in sc)

    manifest_bytes = 0
    try:
        ss_path = root_dir / "plugins" / "antigravity-memory" / "hooks" / "session_start.py"
        if ss_path.exists():
            proc = subprocess.run(
                [sys.executable, str(ss_path)],
                input="{}",
                text=True,
                capture_output=True,
                env=dict(os.environ, ANTIGRAVITY_MEMORY_ROOT=str(root_dir)),
                timeout=5,
            )
            if proc.returncode == 0:
                msg = json.loads(proc.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
                manifest_bytes = len(msg.encode("utf-8"))
    except Exception:
        pass

    stale_evergreen: list[dict] = []
    mem_md = root_dir / "vault" / "MEMORY.md"
    if mem_md.exists():
        raw_mem = mem_md.read_text(encoding="utf-8", errors="replace")
        for m in _AB_META_RE.finditer(raw_mem):
            try:
                meta = json.loads(m.group(1))
            except Exception:
                continue
            ref_ts = meta.get("last_verified") or meta.get("valid_from")
            age = _parse_iso_age_days(ref_ts)
            if age > 30.0:
                stale_evergreen.append(
                    {
                        "id": str(meta.get("id") or ""),
                        "title": str(meta.get("title") or ""),
                        "last_verified": ref_ts,
                        "age_days": round(age, 1),
                    }
                )

    return {
        "evergreen_by_scope": evergreen_by_scope,
        "session_start_manifest_bytes": manifest_bytes,
        "session_start_budget_bytes": 2600,
        "oversized_antigravity_chunks": oversized,
        "generic_tool_spam_chunks": generic_spam,
        "mixed_scope_conversations": mixed_convs,
        "stale_evergreen_unverified_30d": stale_evergreen,
    }


def _rechunk_oversized_transcripts(store: MemoryStore) -> dict[str, int]:
    """Re-index antigravity conversations that have legacy >5KB chunks or [tool:GENERIC spam."""
    with store._db_lock:
        conn = store._connect()
        try:
            bad_rows = conn.execute(
                """
                SELECT DISTINCT substr(id, 5, 12) AS pref, path
                FROM documents
                WHERE source = 'antigravity'
                  AND (length(body) > 5000 OR body LIKE '%[tool:GENERIC%')
                """
            ).fetchall()
            cursor_rows = conn.execute(
                "SELECT conversation_id, transcript_path, cwd, scope FROM transcript_cursors"
            ).fetchall()
        finally:
            conn.close()

    cursor_by_pref = {str(r["conversation_id"])[:12]: r for r in cursor_rows}
    targets: dict[str, tuple[str, Path, str, str]] = {}
    for r in bad_rows:
        pref = str(r["pref"])
        cr = cursor_by_pref.get(pref)
        if cr:
            cid = str(cr["conversation_id"])
            tpath = Path(str(cr["transcript_path"] or r["path"]))
            cwd = str(cr["cwd"] or "")
            scope = str(cr["scope"] or "")
        else:
            cid = pref
            tpath = Path(str(r["path"]))
            cwd = ""
            scope = ""
        if tpath.exists():
            targets[pref] = (cid, tpath, cwd, scope)

    convs_rechunked = 0
    chunks_indexed = 0
    skipped_missing = len({str(r["pref"]) for r in bad_rows}) - len(targets)

    for pref, (cid, tpath, cwd, scope) in sorted(targets.items()):
        with store._db_lock:
            conn = store._connect()
            try:
                old_rows = conn.execute(
                    "SELECT id, scope FROM documents WHERE id LIKE ?",
                    (f"agy:{pref}:%",),
                ).fetchall()
                was_private = (scope == "private_ops") or any(orow["scope"] == "private_ops" for orow in old_rows)
                for orow in old_rows:
                    store._delete_doc_rows(conn, str(orow["id"]))
                conn.execute(
                    "UPDATE transcript_cursors SET last_step_index = -1, byte_offset = 0, scope = ? WHERE conversation_id = ?",
                    ("private_ops" if was_private else scope, cid),
                )
                conn.commit()
            finally:
                conn.close()
        res = index_one(cid, tpath, cwd, store)
        convs_rechunked += 1
        chunks_indexed += int(res.get("indexed", 0))

    return {
        "conversations_targeted": len(targets),
        "conversations_rechunked": convs_rechunked,
        "chunks_indexed": chunks_indexed,
        "skipped_missing_transcript": skipped_missing,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Consolidate Antigravity Memory vault, re-sync index, and commit Git.")
    parser.add_argument("--dry-run", action="store_true", help="Inspect without modifying vault or committing.")
    parser.add_argument("--rebuild", action="store_true", help="Full rebuild of index.db from vault + recent transcripts.")
    parser.add_argument("--rechunk-oversized", action="store_true", help="Re-chunk legacy >5KB or [tool:GENERIC] antigravity conversations.")
    parser.add_argument("--days", type=int, default=14, help="Max age (days) for Antigravity transcript catch-up indexing.")
    parser.add_argument("--commit", action="store_true", help="Commit vault/skill changes to local Git repo.")
    args = parser.parse_args()

    cfg = load_redaction_config(ROOT)
    store = MemoryStore(root_dir=ROOT)
    cache_dir = store.cache_dir

    all_transcripts, skipped_dirs = _discover_transcripts(cfg, max_age_days=None)
    recent_transcripts, _ = _discover_transcripts(cfg, max_age_days=args.days)

    pending_transcripts = 0
    for conv_id, tp in recent_transcripts:
        last_idx = store.get_cursor(conv_id)
        max_idx = _read_tail_max_step(tp)
        if max_idx > last_idx:
            pending_transcripts += 1

    if args.dry_run:
        codex_stats = _ingest_completed_codex_jobs(store, cache_dir, cfg, dry_run=True)
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "discovered_transcripts": len(all_transcripts),
                    "recent_transcripts_window": len(recent_transcripts),
                    "pending_transcript_updates": pending_transcripts,
                    "transcript_dirs_skipped_sandbox": skipped_dirs,
                    "degraded_sandbox_transcripts": skipped_dirs > 0,
                    "codex_jobs": codex_stats,
                    "skill_usage": _summarize_skill_usage(cache_dir),
                    "vault_hygiene": _vault_hygiene_summary(ROOT, store),
                    "status": store.status(),
                },
                indent=2,
            )
        )
        return

    codex_stats = _ingest_completed_codex_jobs(store, cache_dir, cfg, dry_run=False)

    # Ensure every vault Markdown file is secret-scrubbed atomically under vault_lock
    scrubbed_files = 0
    with store.vault_lock():
        for md in sorted((ROOT / "vault").rglob("*.md")):
            raw = md.read_text(encoding="utf-8", errors="replace")
            clean = scrub_text(raw)
            if clean != raw:
                _atomic_write_text(md, clean)
                scrubbed_files += 1

    sync_stats = store.sync_vault(full_rebuild=args.rebuild)

    rechunk_stats = None
    if args.rechunk_oversized:
        rechunk_stats = _rechunk_oversized_transcripts(store)

    # Catch up / re-index recent Antigravity transcripts (preserving stored cwd & serialized by indexer.lock)
    transcripts_indexed = 0
    for conv_id, tp in recent_transcripts:
        res = index_one(conv_id, tp, "", store)
        transcripts_indexed += int(res.get("indexed", 0))

    scope_repair = store.repair_mixed_conversation_scopes()

    git_res = None
    if args.commit and (ROOT / ".git").exists():
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        git_res = _isolated_git_commit(
            ROOT,
            ["vault", "plugins/antigravity-memory/skills"],
            f"antigravity-memory: consolidate vault & skills ({ts})",
        )

    print(
        json.dumps(
            {
                "scrubbed_files": scrubbed_files,
                "pending_transcripts_seen": pending_transcripts,
                "transcripts_indexed": transcripts_indexed,
                "transcript_dirs_skipped_sandbox": skipped_dirs,
                "degraded_sandbox_transcripts": skipped_dirs > 0,
                "codex_jobs": codex_stats,
                "sync_stats": sync_stats,
                "rechunk_stats": rechunk_stats,
                "scope_repair": scope_repair,
                "skill_usage": _summarize_skill_usage(cache_dir),
                "vault_hygiene": _vault_hygiene_summary(ROOT, store),
                "git": git_res,
                "status": store.status(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
