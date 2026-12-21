"""Comprehensive regression suite for Antigravity Memory (isolated temp dir)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from antigravity_memory.redactor import (
    check_codex_egress,
    infer_scope,
    load_redaction_config,
    scan_threat_content,
)
from antigravity_memory.skill_linter import apply_skill_candidate, propose_skill
from antigravity_memory.store import MemoryStore, _is_cron_or_consolidation, _safe_fts_query
from scripts.consolidate import _isolated_git_commit
from scripts.index_transcript import _extract_turns_incremental, _summarize_tool_step, index_one


def _make_isolated_root(tmp: Path) -> tuple[Path, Path]:
    root = tmp / "antigravity-memory"
    cache = tmp / "cache"
    (root / "vault").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    (root / "plugins" / "antigravity-memory" / "skills").mkdir(parents=True)
    (root / "config" / "redaction.json").write_text(
        (ROOT / "config" / "redaction.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return root, cache


def test_privacy_manifest_classifier_precision_and_egress() -> None:
    with tempfile.TemporaryDirectory() as td:
        root, _ = _make_isolated_root(Path(td))
        (root / "vault" / "USER.md").write_text(
            '<!-- ab:meta {"id":"u1","title":"Standing Rule","scope":"global","trust_tier":"user_verified","evergreen":true} -->\n'
            "## Standing Rule\n\nAlways verify live.\n",
            encoding="utf-8",
        )
        blocks = [
            '<!-- ab:meta {"id":"m_priv","title":"Private Ops Notes","scope":"private_ops","trust_tier":"user_verified","evergreen":true} -->\n'
            "## Private Ops Notes\n\nInternal infrastructure layout.\n",
        ]
        for i in range(1, 11):
            blocks.append(
                f'<!-- ab:meta {{"id":"m_g{i}","title":"Global Topic {i}","scope":"global","trust_tier":"agent_local","evergreen":true}} -->\n'
                f"## Global Topic {i}\n\nDetails for global topic {i}.\n"
            )
        (root / "vault" / "MEMORY.md").write_text("# Evergreen\n\n" + "\n".join(blocks), encoding="utf-8")

        env = dict(os.environ, ANTIGRAVITY_MEMORY_ROOT=str(root))
        proc = subprocess.run(
            [sys.executable, str(ROOT / "plugins" / "antigravity-memory" / "hooks" / "session_start.py")],
            input=json.dumps({"cwd": "/tmp/non-private-project"}),
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        manifest = json.loads(proc.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "Private Ops Notes" not in manifest, "private_ops leaked into global SessionStart!"
        assert "Global Topic 10" in manifest, "Newest evergreen entry was dropped!"

        cfg = load_redaction_config(root)
        # Word-boundary precision: /projects/wireframes must NOT be misclassified as private_ops
        assert infer_scope("design review", "/projects/wireframes", cfg) == "global"
        assert infer_scope("notes", "/projects/private-ops/runbook", cfg) == "private_ops"
        # Standard ZWJ emoji must NOT be flagged as invisible Unicode obfuscation
        assert scan_threat_content("Engineer \U0001f469\u200d\U0001f4bb approved") == []
        # Bidi override MUST still be flagged
        assert scan_threat_content("hidden \u202e override") != []
        # Egress guard blocks API key and allows clean prompts
        assert check_codex_egress("Here is sk-proj-1234567890abcdefghij123456", "/tmp", cfg)
        assert check_codex_egress("Clean prompt for wireframes", "/projects/wireframes", cfg) == []


def test_concurrency_metadata_sync_candidates_and_rebuild() -> None:
    with tempfile.TemporaryDirectory() as td:
        root, cache = _make_isolated_root(Path(td))
        store = MemoryStore(root_dir=root, cache_dir=cache)

        e1 = store.add_memory("Entry One", "Value alpha original", scope="global", evergreen=True)
        e2 = store.add_memory("Entry Two", "Value beta original", scope="global", evergreen=True)
        errors: list[Exception] = []

        def _do_patch(doc_id: str, old: str, new: str) -> None:
            try:
                store.patch_memory(doc_id, old, new)
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=_do_patch, args=(e1["id"], "alpha original", "alpha updated"))
        t2 = threading.Thread(target=_do_patch, args=(e2["id"], "beta original", "beta updated"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert not errors, f"Concurrent patch errors: {errors}"
        store.sync_vault(full_rebuild=False)
        d1 = store.get_document(e1["id"])
        d2 = store.get_document(e2["id"])
        assert d1 and "alpha updated" in d1["body"]
        assert d2 and "beta updated" in d2["body"]

        # Whitespace-normalized patch + empty-body rejection
        e3 = store.add_memory("Space Entry", "red   apple   pie", scope="global", evergreen=True)
        store.patch_memory(e3["id"], "red apple", "green pear")
        d3 = store.get_document(e3["id"])
        assert d3 and "green pear" in d3["body"]
        try:
            store.patch_memory(e3["id"], "## Space Entry\n\ngreen pear   pie", "")
            raise AssertionError("Should reject empty resulting body")
        except ValueError:
            pass

        # Metadata-only edit (scope global -> private_ops) must propagate in sync_vault
        mem_md = root / "vault" / "MEMORY.md"
        mem_md.write_text(
            mem_md.read_text(encoding="utf-8").replace(
                f'"id":"{e1["id"]}","title":"Entry One","source":"agent_brain","trust_tier":"agent_local","scope":"global"',
                f'"id":"{e1["id"]}","title":"Entry One","source":"agent_brain","trust_tier":"agent_local","scope":"private_ops"',
            ),
            encoding="utf-8",
        )
        store.sync_vault(full_rebuild=False)
        assert store.get_document(e1["id"])["scope"] == "private_ops"

        # Markdown files in vault/candidates/ and vault/candidate-skills/ must be excluded from sync_vault
        (root / "vault" / "candidates").mkdir(parents=True, exist_ok=True)
        (root / "vault" / "candidates" / "draft.md").write_text("## Secret Draft\n\nUNINDEXED_DRAFT_TOKEN_999\n", encoding="utf-8")
        (root / "vault" / "candidate-skills").mkdir(parents=True, exist_ok=True)
        (root / "vault" / "candidate-skills" / "draft_skill.md").write_text("## Skill Draft\n\nUNINDEXED_SKILL_TOKEN_888\n", encoding="utf-8")
        store.sync_vault(full_rebuild=False)
        assert store.search("UNINDEXED_DRAFT_TOKEN_999", mode="all") == []
        assert store.search("UNINDEXED_SKILL_TOKEN_888", mode="all") == []

        # Candidate lifecycle: propose -> list -> resolve
        cand = store.propose_memory("Cand Title", "Verified claim X", "pytest exit=0", scope="global")
        pending = store.list_candidates(status="pending")
        assert any(c["id"] == cand["candidate_id"] for c in pending["candidates"])
        store.resolve_candidate(cand["candidate_id"], "promoted", result_doc_id=e2["id"])
        pending_after = store.list_candidates(status="pending")
        assert not any(c["id"] == cand["candidate_id"] for c in pending_after["candidates"])

        # full_rebuild preserves antigravity rows & cursors
        store.upsert_document(
            doc_id="agy:deadbeef1234:0-5",
            path="/tmp/t.jsonl",
            title="Old Session",
            body="Historical antigravity conversation content",
            source="antigravity",
            trust_tier="agent_local",
            scope="global",
            compute_vec=False,
        )
        store.set_cursor("deadbeef1234", "/tmp/t.jsonl", 5, byte_offset=123, cwd="/tmp/proj")
        store.sync_vault(full_rebuild=True)
        assert store.get_document("agy:deadbeef1234:0-5") is not None
        assert store.get_cursor_state("deadbeef1234") == (5, 123, "/tmp/t.jsonl", "/tmp/proj")


def test_retrieval_chunking_file_switch_and_tool_markers() -> None:
    with tempfile.TemporaryDirectory() as td:
        root, cache = _make_isolated_root(Path(td))
        store = MemoryStore(root_dir=root, cache_dir=cache)

        try:
            store.search("hello", mode="typo_mode")
            raise AssertionError("Should reject invalid search mode")
        except ValueError:
            pass

        u_res = store.add_memory("Unicode Doc", "\U0001f680" * 400, scope="global", evergreen=False)
        u_page = store.get_document(u_res["id"], offset=0, max_bytes=600)
        assert u_page is not None and len(u_page["body"].encode("utf-8")) <= 600
        rec = store.recent_documents(since_seq=0, limit=5)
        assert rec["count"] >= 1 and rec["next_seq"] > 0 and rec["head_seq"] >= rec["next_seq"]

        assert _summarize_tool_step({"type": "TOOL", "tool_name": "run_command", "status": "pending", "output": "test"}) is None
        assert _summarize_tool_step({"type": "TOOL", "tool_name": "run_command", "status": "completed", "output": "Command exited with code 0"}) == "[tool:run_command exit=0]"

        compact_tp = Path(td) / "transcript.jsonl"
        full_tp = Path(td) / "transcript_full.jsonl"
        compact_tp.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-17T10:00:00Z", "content": "Start compact step 0 " + "x" * 200}) + "\n",
            encoding="utf-8",
        )
        r1 = index_one("switchconv1234", compact_tp, "/tmp/my-alpha-repo", store)
        assert r1["indexed"] == 1 and r1["scope"] == "project:my-alpha-repo"

        full_lines = [
            json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-17T10:00:00Z", "content": "Start full step 0"}),
            json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-17T10:01:00Z", "content": "CRITICAL_STEP_ONE_NEEDLE"}),
            json.dumps({"step_index": 2, "type": "USER_INPUT", "created_at": "2026-12-17T10:02:00Z", "content": ("long body " * 500) + " SINGLE_TURN_TAIL_MARKER"}),
        ]
        full_tp.write_text("\n".join(full_lines) + "\n", encoding="utf-8")
        r2 = index_one("switchconv1234", full_tp, "", store)
        assert r2["indexed"] >= 2 and r2["scope"] == "project:my-alpha-repo"
        s1 = store.session_search("CRITICAL_STEP_ONE_NEEDLE", include_hermes=False)
        assert s1 and "CRITICAL_STEP_ONE_NEEDLE" in store.get_document(s1[0]["id"])["body"]
        s2 = store.session_search("SINGLE_TURN_TAIL_MARKER", include_hermes=False)
        assert s2 and "SINGLE_TURN_TAIL_MARKER" in store.get_document(s2[0]["id"])["body"]


def test_skill_state_machine_isolated_git_and_hooks() -> None:
    with tempfile.TemporaryDirectory() as td:
        root, cache = _make_isolated_root(Path(td))
        good_skill = (
            "---\nname: demo-workflow\n"
            "description: Use when running deterministic demo verification checks across local Python repositories.\n---\n"
            "# Demo Workflow\n\n1. Run pytest.\n2. Verify exit code 0.\n"
        )
        propose_skill(
            root_dir=root,
            action="create",
            name="demo-workflow",
            evidence="Session A verified pytest loop",
            verification="pytest exited 0",
            negative_trigger="Do not use for non-Python repos",
            content=good_skill,
        )
        try:
            apply_skill_candidate(root_dir=root, name="demo-workflow", force=False)
            raise AssertionError("Should require >=2 independent evidence lineages!")
        except ValueError:
            pass

        st2 = propose_skill(
            root_dir=root,
            action="create",
            name="demo-workflow",
            evidence="Session B independently verified pytest loop",
            verification="pytest exited 0",
            negative_trigger="Do not use for non-Python repos",
            content=good_skill,
        )
        assert st2["evidence_count"] == 2
        grad = apply_skill_candidate(root_dir=root, name="demo-workflow", force=False)
        assert grad["graduated"] is True

        try:
            apply_skill_candidate(root_dir=root, name="demo-workflow", force=True)
            raise AssertionError("Should refuse reapplying already-graduated candidate!")
        except ValueError:
            pass

        subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "test@local"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
        (root / "README.md").write_text("init\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-m", "init"], check=True, capture_output=True)

        (root / "unrelated.txt").write_text("user staged work\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "unrelated.txt"], check=True)
        (root / "vault" / "MEMORY.md").write_text("# Memory\n", encoding="utf-8")
        git_res = _isolated_git_commit(root, ["vault", "plugins/antigravity-memory/skills"], "consolidate")
        assert git_res["committed"] is True
        assert "unrelated.txt" not in git_res["files"], "Isolated commit leaked pre-staged unrelated.txt!"
        assert any(f.startswith("vault/") for f in git_res["files"])

        hook_py = ROOT / "plugins" / "antigravity-memory" / "hooks" / "pre_invocation.py"
        r_short = subprocess.run([sys.executable, str(hook_py)], input=json.dumps({"invocationNum": 0, "lastUserInput": "Last time?"}), text=True, capture_output=True, check=True)
        assert "Memory Cue" in r_short.stdout
        r_missing = subprocess.run([sys.executable, str(hook_py)], input=json.dumps({"lastUserInput": "Last time?"}), text=True, capture_output=True, check=True)
        assert r_missing.stdout.strip() == "{}"

        usage_py = ROOT / "plugins" / "antigravity-memory" / "hooks" / "post_tool_skill_usage.py"
        env = dict(os.environ, ANTIGRAVITY_MEMORY_CACHE_DIR=str(cache))
        live_skill = root / "plugins" / "antigravity-memory" / "skills" / "demo-workflow" / "SKILL.md"
        payload = json.dumps({"toolCall": {"args": {"Path": str(live_skill)}}})
        procs = [
            subprocess.Popen([sys.executable, str(usage_py)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
            for _ in range(5)
        ]
        for p in procs:
            p.communicate(payload)
            assert p.returncode == 0
        usage_data = json.loads((cache / "skill_usage.json").read_text(encoding="utf-8"))
        assert usage_data["demo-workflow"]["views"] == 5, f"Lost concurrent updates: {usage_data}"


def test_ranking_stopwords_sticky_scope_tool_extraction_and_telemetry() -> None:
    with tempfile.TemporaryDirectory() as td:
        root, cache = _make_isolated_root(Path(td))
        store = MemoryStore(root_dir=root, cache_dir=cache)

        # 1. Stopword filtering (preserves fallback when all tokens are stopwords)
        assert '"how"' not in _safe_fts_query("how to configure the local compute server")
        assert '"compute"' in _safe_fts_query("how to configure the local compute server")
        assert _safe_fts_query("to be or not") != ""

        # 2. Ranking calibration: #1 agent_local doc MUST beat lower-ranked user_verified docs
        store.add_memory(
            "Dedicated Linux Build Server",
            "Bare metal Linux server host build-node-01 with discrete GPU for profiling and builds.",
            scope="global",
            trust_tier="agent_local",
            evergreen=True,
        )
        for i in range(6):
            store.add_memory(
                f"User Policy {i}",
                f"General server policy note {i} mentioning compute guidelines and GPU safety rules.",
                scope="global",
                trust_tier="user_verified",
                evergreen=True,
            )
        hits = store.search("Dedicated Linux build-node-01 server and GPU", limit=4, mode="facts")
        assert hits and hits[0]["title"] == "Dedicated Linux Build Server", f"Expected agent_local #1, got: {hits}"

        # 3. Noise rejection: unrelated gibberish returns 0 hits
        gib = store.search("nonexistent xyzzy foobarbaz 99999", limit=4, mode="facts")
        assert gib == [], f"Expected 0 hits for gibberish, got: {gib}"

        # 4. Exact subset vector scoring works even with >500 noisy session docs
        with store._db_lock:
            conn = store._connect()
            try:
                fake_vec = b"\x00" * (512 * 4)
                for i in range(520):
                    cur = conn.execute(
                        "INSERT INTO documents(id,path,title,source,trust_tier,scope,valid_from,valid_to,ingested_at,content_hash,body,evergreen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (f"agy:noise{i:04d}:0-1", "/tmp/n.jsonl", f"Noise {i}", "antigravity", "agent_local", "global", "2026-12-19T00:00:00Z", None, "2026-12-19T00:00:00Z", f"h{i}", f"Noise body {i}", 0),
                    )
                    if store._vec_enabled:
                        conn.execute("INSERT INTO documents_vec(rowid, embedding) VALUES (?, ?)", (cur.lastrowid, fake_vec))
                conn.commit()
            finally:
                conn.close()
        fact_hits = store.search("Dedicated Linux Build Server", limit=3, mode="facts")
        assert fact_hits and fact_hits[0]["title"] == "Dedicated Linux Build Server"

        # 5. Sticky private_ops conversation scope (retroactive + forward + ro blocked)
        priv_tp = Path(td) / "priv_conv.jsonl"
        priv_tp.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-20T10:00:00Z", "content": "Hello ALPHA_EARLY_GLOBAL_TOKEN"}) + "\n",
            encoding="utf-8",
        )
        r_a = index_one("privconv123456", priv_tp, "", store)
        assert r_a["scope"] == "global"
        with priv_tp.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"step_index": 1, "type": "USER_INPUT", "created_at": "2026-12-20T10:01:00Z", "content": "Check private-ops runbook BETA_PRIVATE_TRIGGER"}) + "\n")
        r_b = index_one("privconv123456", priv_tp, "", store)
        assert r_b["scope"] == "private_ops"
        with priv_tp.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"step_index": 2, "type": "USER_INPUT", "created_at": "2026-12-20T10:02:00Z", "content": "Follow up question GAMMA_LATER_TOKEN"}) + "\n")
        r_c = index_one("privconv123456", priv_tp, "", store)
        assert r_c["scope"] == "private_ops"
        ro_store = MemoryStore(root_dir=root, cache_dir=cache, access_mode="ro")
        for tok in ("ALPHA_EARLY_GLOBAL_TOKEN", "BETA_PRIVATE_TRIGGER", "GAMMA_LATER_TOKEN"):
            assert ro_store.session_search(tok, include_hermes=False) == [], f"ro mode leaked {tok}!"
        assert store.get_cursor_scope("privconv123456") == "private_ops"

        # 6. Real tool_calls extraction (skips update_focus, CHECKPOINT, and GENERIC)
        tc_tp = Path(td) / "tc.jsonl"
        tc_lines = [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-20T11:00:00Z", "content": "Run checks"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-20T11:00:01Z",
                "tool_calls": [
                    {"name": "update_focus", "args": {"focus": "working"}},
                    {"name": "run_command", "args": {"CommandLine": "pytest"}},
                    {"name": "call_mcp_tool", "args": {"ServerName": "mem", "ToolName": "memory_search"}},
                ],
            },
            {"step_index": 2, "type": "GENERIC", "status": "DONE", "created_at": "2026-12-20T11:00:02Z", "content": "OK"},
            {"step_index": 3, "type": "GENERIC", "status": "DONE", "exit_code": 0, "created_at": "2026-12-20T11:00:03Z", "content": "ok"},
            {"step_index": 4, "type": "GENERIC", "status": "DONE", "created_at": "2026-12-20T11:00:04Z", "content": "{}"},
            {"step_index": 5, "type": "CHECKPOINT", "status": "DONE", "created_at": "2026-12-20T11:00:05Z", "content": "snap"},
        ]
        tc_tp.write_text("\n".join(json.dumps(x) for x in tc_lines) + "\n", encoding="utf-8")
        _, _, turns = _extract_turns_incremental(tc_tp, -1, 0)
        tool_texts = [t["text"] for t in turns if t["role"] == "tool"]
        assert tool_texts == ["[tool:run_command exit=0]", "[tool:mcp:memory_search ok]"], f"Unexpected tool markers: {tool_texts}"
        assert _summarize_tool_step({"type": "GENERIC", "status": "DONE", "content": "ok"}) is None

        # 7. Updated cron title demotion
        assert _is_cron_or_consolidation("Session abc: Run autonomous hands-free nightly memory consolidation", "summary")
        assert _is_cron_or_consolidation("Session xyz", "Nightly memory consolidation completed")

        # 8. stop_hook.py workspacePaths fallback
        stop_py = ROOT / "plugins" / "antigravity-memory" / "hooks" / "stop_hook.py"
        ws_tp = Path(td) / "ws.jsonl"
        ws_tp.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-20T12:00:00Z", "content": "WORKSPACE_FALLBACK_NEEDLE"}) + "\n",
            encoding="utf-8",
        )
        env = dict(os.environ, ANTIGRAVITY_MEMORY_ROOT=str(root), ANTIGRAVITY_MEMORY_CACHE_DIR=str(cache))
        subprocess.run(
            [sys.executable, str(stop_py)],
            input=json.dumps({"conversationId": "wsconv123456", "transcriptPath": str(ws_tp), "cwd": "", "workspacePaths": ["/tmp/my-ws-repo"]}),
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        import time
        for _ in range(30):
            if store.get_cursor_state("wsconv123456")[3] == "/tmp/my-ws-repo":
                break
            time.sleep(0.1)
        assert store.get_cursor_state("wsconv123456")[3] == "/tmp/my-ws-repo", "stop_hook missed workspacePaths fallback!"

        # 9. context_pack title dedup & private_ops slot guarantee
        store.add_memory("Secret Ops Runbook", "Rotate keys using hardware token only.", scope="private_ops", trust_tier="agent_local", evergreen=True)
        cp = store.build_context_pack(task="Rotate keys using hardware token", scope="private_ops", audience="swarm")
        assert "Secret Ops Runbook" in cp["brief"], f"private_ops fact crowded out: {cp['brief']}"
        assert "## Secret Ops Runbook" not in cp["brief"], f"Leading heading not stripped from snippet: {cp['brief']}"

        # 10. Privacy-safe query telemetry (never stores raw query text)
        tlog = cache / "query_telemetry.jsonl"
        assert tlog.exists()
        raw_tlog = tlog.read_text(encoding="utf-8")
        assert "xyzzy" not in raw_tlog and "Rotate keys" not in raw_tlog, "Telemetry leaked raw query text!"
        tstat = store.status()["query_telemetry"]
        assert tstat["total_calls"] >= 4 and tstat["zero_hit_calls"] >= 1


def test_v12_eligibility_separation_supersedes_entity_cue_and_skill_lineage() -> None:
    with tempfile.TemporaryDirectory() as td:
        root, cache = _make_isolated_root(Path(td))
        store = MemoryStore(root_dir=root, cache_dir=cache)

        # 1. Shared eligibility in build_context_pack (expired, wrong project, tombstoned USER.md entries excluded)
        (root / "vault" / "USER.md").write_text(
            '<!-- ab:meta {"id":"u_ok","title":"Active Rule","scope":"global","trust_tier":"user_verified","evergreen":true} -->\n'
            "## Active Rule\n\nKeep checks deterministic.\n\n"
            '<!-- ab:meta {"id":"u_exp","title":"Expired Rule","scope":"global","trust_tier":"user_verified","valid_to":"2020-01-01T00:00:00+00:00","evergreen":true} -->\n'
            "## Expired Rule\n\nEXPIRED_USER_RULE_TOKEN\n\n"
            '<!-- ab:meta {"id":"u_proj","title":"Other Project Rule","scope":"project:other","trust_tier":"user_verified","evergreen":true} -->\n'
            "## Other Project Rule\n\nWRONG_PROJECT_USER_TOKEN\n\n"
            '<!-- ab:meta {"id":"u_tomb","title":"Revoked Rule","scope":"global","trust_tier":"user_verified","evergreen":true} -->\n'
            "## Revoked Rule\n\nREVOKED_USER_RULE_TOKEN\n",
            encoding="utf-8",
        )
        (root / "vault" / "tombstones.jsonl").write_text(json.dumps({"id": "u_tomb"}) + "\n", encoding="utf-8")
        cp = store.build_context_pack(task="run checks", scope="global", audience="swarm")
        assert "Active Rule" in cp["brief"]
        assert "EXPIRED_USER_RULE_TOKEN" not in cp["brief"]
        assert "WRONG_PROJECT_USER_TOKEN" not in cp["brief"]
        assert "REVOKED_USER_RULE_TOKEN" not in cp["brief"]

        # 2. First-class supersedes, similar_existing warning, and last_verified vs updated_at
        old_m = store.add_memory(
            "Widget Compute Ceiling Old",
            "Limit Widget compute allocation to 50 percent on laptop hosts.",
            scope="global",
            trust_tier="user_verified",
            evergreen=True,
        )
        dup_m = store.add_memory(
            "Widget Compute Ceiling Duplicate",
            "Limit Widget compute allocation to 80 percent total on laptop hosts.",
            scope="global",
            trust_tier="user_verified",
            evergreen=True,
        )
        assert any(s["id"] == old_m["id"] for s in dup_m["similar_existing"]), f"Missing similar_existing warning: {dup_m}"
        new_m = store.add_memory(
            "Widget Compute Ceiling Final",
            "Enforce Widget 80 percent total ceiling including OS.",
            scope="global",
            trust_tier="user_verified",
            evergreen=True,
            supersedes=old_m["id"],
        )
        assert new_m.get("superseded") == old_m["id"]
        assert store.get_document(old_m["id"]) is None, "Superseded memory should be revoked!"
        import re as _re
        meta_before = {}
        for mm in _re.finditer(r"<!--\s*ab:meta\s+(\{.*?\})\s*-->", (root / "vault" / "MEMORY.md").read_text(encoding="utf-8")):
            obj = json.loads(mm.group(1))
            if obj.get("id") == new_m["id"]:
                meta_before = obj
                break
        assert meta_before.get("supersedes") == old_m["id"]
        assert meta_before.get("last_verified")
        mem_path = root / "vault" / "MEMORY.md"
        mem_path.write_text(mem_path.read_text(encoding="utf-8").replace(f'"last_verified":"{meta_before["last_verified"]}"', '"last_verified":"2026-01-01T00:00:00+00:00"'), encoding="utf-8")
        p1 = store.patch_memory(new_m["id"], "80 percent total", "80% TOTAL", verified=False)
        assert p1["last_verified"] == "2026-01-01T00:00:00+00:00", f"verified=False should not bump last_verified: {p1}"
        p2 = store.patch_memory(new_m["id"], "80% TOTAL", "80% total", verified=True)
        assert p2["last_verified"] != "2026-01-01T00:00:00+00:00", f"verified=True must bump last_verified: {p2}"

        # 3. MCP memory_search separates curated `results` from `historical_fallback`
        store.upsert_document(
            doc_id="agy:spec99990000:0-1",
            path="/tmp/s.jsonl",
            title="Speculative Session",
            body="SPECULATIVE_TRANSCRIPT_NEEDLE_77 maybe port 8899 works",
            source="antigravity",
            trust_tier="agent_local",
            scope="global",
            evergreen=False,
        )
        srv = ROOT / "antigravity_memory" / "server.py"
        env = dict(os.environ, ANTIGRAVITY_MEMORY_ROOT=str(root), ANTIGRAVITY_MEMORY_CACHE_DIR=str(cache))
        proc = subprocess.Popen(
            [sys.executable, str(srv)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            def _rpc(req: dict) -> dict:
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                while True:
                    line = proc.stdout.readline()
                    msg = json.loads(line)
                    if msg.get("id") == req["id"]:
                        return msg

            _rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n")
            proc.stdin.flush()
            sr = _rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "memory_search", "arguments": {"query": "SPECULATIVE_TRANSCRIPT_NEEDLE_77", "mode": "facts"}}})
            parsed = json.loads(sr["result"]["content"][0]["text"])
            assert parsed["count"] == 0 and parsed["results"] == [], f"Transcript leaked into curated results: {parsed}"
            assert parsed["historical_fallback_count"] == 1
            assert parsed["historical_fallback"][0]["kind"] == "unverified_transcript"
            assert "historical_fallback_note" in parsed
        finally:
            proc.terminate()
            proc.wait(timeout=5)

        # 4. PreInvocation scoped entity recall (eligible matches trigger; private_ops NEVER leaks)
        store.add_memory("Burnonomics Token Architecture", "Burnonomics design rules.", scope="global", evergreen=True)
        store.add_memory("ShadowVault Secret Ops", "Internal secret vault.", scope="private_ops", evergreen=True)
        pre_py = ROOT / "plugins" / "antigravity-memory" / "hooks" / "pre_invocation.py"
        r_ent = subprocess.run(
            [sys.executable, str(pre_py)],
            input=json.dumps({"invocationNum": 0, "lastUserInput": "Let's work on Burnonomics today", "cwd": "/tmp/foo"}),
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        assert "Burnonomics" in r_ent.stdout, f"Entity cue did not fire: {r_ent.stdout}"
        r_priv = subprocess.run(
            [sys.executable, str(pre_py)],
            input=json.dumps({"invocationNum": 0, "lastUserInput": "Check ShadowVault status", "cwd": "/tmp/foo"}),
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        assert r_priv.stdout.strip() == "{}", f"private_ops entity leaked into global PreInvocation: {r_priv.stdout}"

        # 5. Distinct skill evidence lineage keys (reworded unattributed or same session count once!)
        sk_content = (
            "---\nname: lineage-test\n"
            "description: Use when validating distinct skill evidence lineage checks in isolated tests.\n---\n"
            "# Lineage Test\n\n1. Run check.\n"
        )
        s1 = propose_skill(root_dir=root, action="create", name="lineage-test", evidence="Saw this work once", verification="ok", negative_trigger="none", content=sk_content)
        s2 = propose_skill(root_dir=root, action="create", name="lineage-test", evidence="Different wording for same unattributed event", verification="ok", negative_trigger="none", content=sk_content)
        assert s1["evidence_count"] == 1 and s2["evidence_count"] == 1, f"Unattributed strings bypassed lineage check: {s2}"
        s3 = propose_skill(root_dir=root, action="create", name="lineage-test", evidence="Session alpha ran first check", verification="ok", negative_trigger="none", content=sk_content)
        s4 = propose_skill(root_dir=root, action="create", name="lineage-test", evidence="Session alpha ran second wording", verification="ok", negative_trigger="none", content=sk_content)
        assert s3["evidence_count"] == 2 and s4["evidence_count"] == 2, f"Same session counted twice: {s4}"
        s5 = propose_skill(root_dir=root, action="create", name="lineage-test", evidence="Independent replay verified", verification="ok", negative_trigger="none", content=sk_content, lineage_id="conv-xyz-999")
        assert s5["evidence_count"] == 3



def main() -> None:
    tests = [
        test_privacy_manifest_classifier_precision_and_egress,
        test_concurrency_metadata_sync_candidates_and_rebuild,
        test_retrieval_chunking_file_switch_and_tool_markers,
        test_skill_state_machine_isolated_git_and_hooks,
        test_ranking_stopwords_sticky_scope_tool_extraction_and_telemetry,
        test_v12_eligibility_separation_supersedes_entity_cue_and_skill_lineage,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"ALL {len(tests)} REGRESSION SUITES PASSED")


if __name__ == "__main__":
    main()
