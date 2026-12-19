# Thin Cross-Harness Hooks Layer (`hooks/`)

`hooks/` provides a zero-dependency Python 3.10+ adapter connecting 7 AI coding harnesses to the policy and inspection scripts in `scripts/`.

## Architecture

- **`hooks/dispatch.py`**: Single CLI entrypoint invoked by harness hook events. Reads one JSON payload from `stdin` and emits strictly one valid JSON object to `stdout` (diagnostics go to `stderr`).
- **Zero Duplicated Policy Engines**: Delegates directly to `scripts/inspect_attic.py`, `scripts/check_boundaries.py`, `scripts/check_access.py`, `scripts/compact_memory.py`, and `scripts/triage_incident.py`.
- **Silent No-Op Outside Attic**: If `.attic/attic.json` or `policies/boundaries.md` is missing from the workspace (including inside a `meta-project` repo with `.agents/`), `dispatch.py` immediately returns `{}` with exit code `0` and performs zero writes.
- **Zero Workspace Writes**: `session-start`, `pre-tool-use`, `pre-invocation`, and `pre-compact` perform zero filesystem writes. Circuit Breaker state for `post-tool-use` / `post-tool-use-failure` lives strictly in `Path(tempfile.gettempdir()) / "meta-pc-corp-cb"`.

## Supported Events & Behavior

- **`session-start`**: Evaluates `policies/access.md`, inspects workspace state, open `PROBE` count, stale `source-recipe` paths, and memory compaction status, injecting a compact digest (`<= 4000` chars) with `Read .attic/index.md before exploring the workspace.`
- **`pre-tool-use`**:
  1. Evaluates `policies/access.md` (`allowed_harnesses`, `allowed_models`, `unknown_model_policy`) across all harnesses.
  2. Applies ADR #15 read-only exemption (`read`, `read_file`, `view_file`, `grep`, `grep_search`, `glob`, `list_dir`, `find_by_name`, `ls`) so Red-Zone reads are never blocked.
  3. Guards shell tools (`bash`, `run_command`, `shell`, `terminal`, `execute_command`, `powershell`, etc.) against `git push` / external `git remote` under `git_remote_policy: forbid`, `git commit --no-verify`, token leaks, and inline `apply_patch` heredocs. `ATTIC_ALLOW_RED_ZONE=1` never bypasses shell `git push` or secret guards.
  4. Classifies file write/edit targets and all paths touched by Codex `apply_patch` (`*** Update/Add/Delete File:` and `*** Move to:`) against `policies/boundaries.md`.
- **`post-tool-use` / `post-tool-use-failure` / `pre-invocation`**: Tracks repeated tool errors in a 5-minute sliding window in OS temp and emits a Circuit Breaker reminder recommending `triage-attic` (`PROBE -> record-evidence -> promote`) at `>= 2` failures.
- **`pre-compact`**: Reminds the agent of open `PROBE` items and pending `experience/*.md` compaction.

## `Red-Zone Policy` Precedence

1. `policies/boundaries.md` (`Red-Zone Policy: ask | force_ask | deny`) always overrides the CLI `--red-policy` flag.
2. Parse errors or conflicting directives in `policies/boundaries.md` fail closed to `deny`.
3. `ATTIC_ALLOW_RED_ZONE=1` permits Red/Black file edits only; shell `git push`, `--no-verify`, and secret guards remain enforced.
4. On harnesses without interactive `ask` (`codex`, `cursor`), `ask` and `force_ask` degrade fail-closed to `block` / `deny` (`rc=2`).
5. The Write-Policy layer (v1.2 §B) stacks on top: in a `Write Policy: deny` workspace, non-Green-Zone edits are denied even with `ATTIC_ALLOW_RED_ZONE=1` unless `ATTIC_ALLOW_WRITE=1` (exact value) is exported — the Write Policy demands its own authorization.

## Honest Boundaries

- **Gemini CLI `SessionStart`**: `SessionStart` is advisory-only in Gemini CLI and cannot block session startup; access policy enforcement (`allowed_harnesses`, `allowed_models`) is enforced on `BeforeTool` (`pre-tool-use`).
- **GitHub Copilot Timeout**: Copilot hooks run with a platform timeout and fail open if a hook process hangs or times out; keeping `dispatch.py` stdlib-only and fast avoids timeout drift.
- **Model Identifier Visibility**: Some harnesses omit the active model ID from hook payloads (`ATTIC_MODEL` may also be used); when unknown, `check_access.py` applies `unknown_model_policy` (`warn` or `deny`).
- **Endpoint Allowlist Visibility**: `allowed_endpoints` is an engine-side check (`check_access.py --endpoint <url>`); hook payloads do not yet expose the provider endpoint, so in-hook enforcement applies only to endpoint strings a harness actually reports. An empty allowlist denies any presented endpoint (fail closed).
- **Cooperative-Agent Boundary**: These hooks and `policies/access.md` are configuration-level policy for **cooperative** agents, not a security perimeter — a non-cooperative process can bypass them. Hard isolation requires OS-level controls (dedicated user accounts, sandboxing, file permissions) and network-level egress controls; see the "Honest Security Boundary" section in `policies/access.md`.
- **Write-Policy Boundary (v1.2 §B / s2)**: the Write-Policy mutation class in `dispatch.py` governs **cooperative** agents that deliver mutation payloads through supported harness tools — Edit/Write-shaped calls targeting non-Green-Zone paths, and mutation-shaped Bash commands, deny under `Write Policy: deny` unless `ATTIC_ALLOW_WRITE=1` (exact value) is exported. A payload-blind or determined path mutates regardless: **the CLI layer (the mutator gates in `scripts/*.py`) is the enforceable core**, and the Write Policy is a policy gate, not an OS sandbox — hard isolation requires filesystem-level controls. The Green Zone (`inbox/`, `workspace/`, `tools/drafts/`, `.attic/runtime/`) stays free-write; the gate engages only when `policies/work.md` exists and stays a silent no-op outside attics.

## CLI Usage

```bash
# Install hooks for all supported harnesses in a target attic workspace
python hooks/install.py install --harness all --red-policy ask --target /path/to/attic

# Verify config markers, dispatch syntax, and live dry-run probes
python hooks/install.py verify --harness all --target /path/to/attic --json

# Cleanly remove only meta-pc-corp entries (preserves user & meta-project hooks)
python hooks/install.py uninstall --harness all --target /path/to/attic
```

Target config paths relative to `--target`:
- `claude-code` / `zcode`: `.claude/settings.json`
- `antigravity`: `.attic/hooks.json`
- `codex`: `.codex/hooks.json`
- `gemini`: `.gemini/settings.json`
- `cursor`: `.cursor/hooks.json`
- `copilot`: `.github/hooks/meta-pc-corp.json`

### Verify Probes and Access Profiles

`verify` is a **configuration sanity check for cooperative agents — not a security perimeter**: it confirms the installed hooks are wired correctly and return honest verdicts. It cannot constrain a non-cooperative process (see "Honest Boundaries" above).

Since the fail-closed access profiles (Step 12), probes run under an explicit, deterministic **probe identity** `local/attic-verify`, declared via `ATTIC_MODEL` for each probe subprocess. The identity is legitimate under every shipped profile (`corp-strict` / `corp-managed` allow `local/*`; legacy wildcard policies accept anything), so access-policy evaluation passes and the probes surface the *boundary* verdicts they exist to check (green → allow, red → effective red policy, ADR-15 read exemption → allow, `git push` → block/deny).

Before the live probes, `verify` runs an **honest preflight** against the deployed `policies/access.md`:

- malformed or missing policy → `FAIL` naming the parse error (fail closed; live probes are not run);
- probe identity or harness not allowed by the deployed allowlists → `FAIL` naming the identity and reason — never a silent pass;
- otherwise an `access_policy: true` check is added and all five probes run.

Legacy warn-era workspaces (wildcard or local-model allowlists) verify exactly as before. An attic whose policy deliberately excludes the probe identity gets an honest fail-closed verdict: widen `allowed_models` (e.g., add `local/*`) or re-initialize with a standard profile.

## Compatibility Truth Matrix

| Harness | Schema | Integration | Live |
|---|---|---|---|
| Antigravity | PASS | PASS | PENDING |
| Claude Code | PASS | PASS | PENDING |
| ZCode | PASS | PASS | PENDING |
| Codex | PASS | PASS | PENDING |
| Gemini CLI | PASS | PASS | PENDING |
| GitHub Copilot | PASS | PASS | PENDING |
| Cursor | PASS | PASS | PENDING |

**Live-column status (audit 2026-12-18, Step 14 reduced route):** the `Schema` and `Integration` cells were re-verified against the implemented code — `install.py` carries a per-harness schema builder for all 7 rows (config paths exactly as listed above), `dispatch.py` accepts all 7 as `--harness` choices with per-harness decision/exit-code mapping, and the `verify` surface (5 probes under the declared `local/attic-verify` identity with honest fail-closed preflight) matches the "Verify Probes and Access Profiles" section. `Live` stays `PENDING` for every harness: the target harness CLIs (`codex`, `gemini`, `copilot`, `claude`, `agentapi`) are absent from the operator's current host PATH (probe 2026-12-18), so live client verification is environmentally impossible here. Live runs are deferred to a host that carries the target CLIs; a `Live` cell is flipped only by an actual live run (backlog §4 rule), never by static audit.
