# Candidate Skills (Staged Graduation)

This directory holds linted, security-scanned skill patches and new umbrella skill drafts staged by `skill_propose(...)` before autonomous graduation via `skill_apply(name)`.

## Lifecycle

1. **Stage (`skill_propose`):** Validates YAML frontmatter, body size, secret/threat differential scans, and non-overreach rules, then writes `<name>.json` with `status: "staged"`.
2. **Evidence Gate:**
   - Patching an existing skill checks `base_sha256` against the live `SKILL.md` so stale patches never clobber newer edits.
   - Creating a brand-new skill requires `>= 2` independent evidence lineages and a non-empty `negative_trigger` (unless explicitly forced by the user).
3. **Graduate (`skill_apply`):** Atomically writes `plugins/antigravity-memory/skills/<name>/SKILL.md` and marks `<name>.json` as `status: "graduated"`.
