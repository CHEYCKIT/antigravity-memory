"""Ultra-lightweight PreInvocation hook: emits a 1-line recall reminder ONLY on explicit historical cues (invocationNum == 0)."""

from __future__ import annotations

import json
import re
import sys

_TRIVIAL_RE = re.compile(
    r"^\s*(?:ok|okay|yes|no|y|n|thanks|thank you|go ahead|sounds good|do it|continue|lgtm)[.!?]*\s*$",
    re.IGNORECASE,
)
_HISTORY_CUE_RE = re.compile(
    r"\b(?:remember\s+when|last\s+time|previously|earlier\s+(?:chat|session|conversation)|"
    r"what\s+did\s+we\s+(?:decide|do|use|build)|continue\s+from\s+where|same\s+setup\s+as\s+before|"
    r"we\s+already\s+solved|as\s+we\s+discussed|from\s+last\s+(?:week|session|night))\b",
    re.IGNORECASE,
)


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
        inv = payload.get("invocationNum")
        if not isinstance(inv, int) or inv != 0:
            sys.stdout.write("{}")
            return
        user_input = str(payload.get("lastUserInput") or "").strip()
        if not user_input or len(user_input) < 6 or _TRIVIAL_RE.match(user_input):
            sys.stdout.write("{}")
            return
        if "nightly sleep-time memory consolidation" in user_input.lower():
            sys.stdout.write("{}")
            return
        if not _HISTORY_CUE_RE.search(user_input):
            sys.stdout.write("{}")
            return

        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": (
                            "[Memory Cue] Explicit prior-context reference detected — call "
                            "`memory_search` (curated facts) or `session_search` (past chats) before assuming."
                        )
                    }
                }
            ]
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
    except Exception:
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
