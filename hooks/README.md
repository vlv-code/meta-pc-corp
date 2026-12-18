# Meta-Project Thin Harness Hooks Ecosystem

The `hooks/` layer provides a **zero-dependency** (Python 3.10+ standard library), cross-platform (Windows, Linux, macOS) hook integration connecting AI coding harnesses directly to Meta-Project governance policies.

---

## 1. Architecture & Design Principles

1. **Thin Adapter Pattern:** The hooks layer contains **no duplicate policy engines**. It directly imports and delegates to the established Meta-Project scripts (`scripts/check_boundaries.py`, `scripts/inspect_meta_project.py`, `scripts/compact_memory.py`, `scripts/triage_incident.py`).
2. **Strict `stdout` Purity (Gemini CLI Golden Rule):** Every hook event emits **strictly one valid JSON object** on `stdout`. All diagnostic logs and errors are routed to `stderr`. Internal script invocations redirect and suppress standard output.
3. **Silent No-Op Outside Meta-Project Repositories:** When executed outside a repository containing `.agents/project_knowledge/boundaries.md`, `hooks/dispatch.py` immediately exits `0` with an empty or `allow` response without writing any files or generating latency.
4. **Zero-Write Read-Only Safety:** `session-start`, `pre-tool-use`, and `pre-compact` perform zero filesystem writes and create zero `.lock` files. `post-tool-use-failure` operates strictly via a temporary directory sliding window without touching the repository.

---

## 2. Supported Harnesses & Matrix

| Harness | Configuration File | Supported Events | PreToolUse Decision | Ask Policy | SessionStart Injected Context |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `claude-code` | `.claude/settings.json` | `SessionStart`, `PreToolUse` (`Edit`, `Bash`), `PostToolUseFailure`, `PreCompact` | `allow` / `ask` / `deny` (`rc=2`) | Supported (`ask`, default; `force_ask` -> `ask`) | `hookSpecificOutput.additionalContext` |
| `zcode` | `.claude/settings.json` | `SessionStart`, `PreToolUse` (`Edit`, `Bash`), `PostToolUseFailure`, `PreCompact` | `allow` / `ask` / `deny` (`rc=2`) | Supported (`ask`, default; `force_ask` -> `ask`) | `hookSpecificOutput.additionalContext` |
| `cursor` | `.cursor/hooks.json` | `sessionStart`, `preToolUse` | `allow` / `deny` (`rc=2`, `failClosed: true`) | Fail-closed → `deny` | `additionalContext` |
| `gemini` | `.gemini/settings.json` | `SessionStart`, `BeforeTool`, `AfterTool` | `allow` / `ask` / `deny` (`rc=0`) | Supported (`ask`, default; `force_ask` -> `ask`) | `systemMessage` |
| `copilot` | `.github/hooks/meta-project.json` | `sessionStart`, `preToolUse` | `allow` / `deny` (`rc=2`) | Fail-closed → `deny` | `additionalContext` |
| `codex` | `.codex/hooks.json` | `SessionStart`, `PreToolUse` | `allow` / `block` (`rc=2`) | Fail-closed → `deny` | `additionalContext` |
| `antigravity` | `.agents/hooks.json` (or plugin root `hooks.json`) | `SessionStart`, `PreToolUse` (`edit`/`write`/`run_command`), `PostToolUse`, `PreInvocation` | `allow` / `ask` / `force_ask` / `deny` (`rc=0`) | Supported (`ask`, default; `force_ask` native `rc=0`) | `injectSteps[].systemMessage.systemMessage` |

---

## 3. Security Boundaries & Important Caveats

1. **Bash Anti-Bypass Guard:** `PreToolUse` hooks targeting `Bash` actively intercept and reject known safety bypasses:
   - `git commit --no-verify` or `git commit -n` (prevents bypassing Git pre-commit boundary checks).
   - `git push --force`, `-f`, or `--force-with-lease` (prevents destructive remote rewrites).
   - Safe shell commands (`git status`, `git diff`, test runners, linters) execute unhindered.
   - Arbitrary shell mutations outside git remain caught by the git pre-commit hook and CI boundary gates (defense-in-depth).
2. **Circuit Breaker Sliding Window:** `PostToolUseFailure` maintains a 5-minute sliding window cache in the OS temp directory (`%TEMP%` / `/tmp`). When the same tool fails >=2 times, an advisory circuit-breaker message advises stopping blind iterative changes and using `triage-incident`. For `antigravity` (where `PostToolUseFailure` is absent and `PostToolUse` emits `{}`), `post-tool-use` records failures whenever `payload["error"]` is truthy and queues a one-shot hint delivered on the next `pre-invocation` (`injectSteps`).
3. **Pre-Compact & Grounding:** `PreCompact` checks for open unverified diagnostic probes by their form, through `scripts/triage_incident.py` (a `PROBE` or `FIX` row, a question-mark row, a hypothesis line — never a row that merely names a `DIAG-*` id), and memory table sizes before compaction. `SessionStart` provides Post-Compaction Grounding to distinguish verified facts from unverified hypotheses; its Epistemic Alert counts the same items through the same classification.
4. **Codex CLI Trust:** Codex requires an interactive one-time `/hooks` command approval in its TUI before hooks in `.codex/hooks.json` are activated.
5. **ZCode Verification:** Verified using synthetic dry-run probes against `.claude/settings.json` hook schemas; live execution should be confirmed inside an active ZCode Desktop session. A workspace hook in the `.zcode/config.json` of a project needs a one-time trust before its first run (observed live on ZCode Desktop 4.2.0 build `f472766a`, 2026-12-12: the runner creates a review request, the trust is selected, and only then does the hook run). The official `zcode-guide` skill (0.3.0) says configuration hooks have no trust gate — untrue for project hooks on that build; the upstream plugin fix is the owner's word.
6. **Antigravity Schema & `cwd` Contract:** Antigravity hooks always exit `0` and communicate decisions via `decision` (`allow`/`deny`/`ask`) on `PreToolUse` and `injectSteps` on `SessionStart`/`PreInvocation` (`PostToolUse` strictly returns `{}`). Commands run with `cwd` equal to the directory of `hooks.json`: repository-local `.agents/hooks.json` invokes `python ../hooks/dispatch.py`, while the plugin root `hooks.json` invokes `python ./hooks/dispatch.py`.
7. **ADR #15 Read Permissions Invariant:** Read-only inspection tools (`Read`, `read_file`, `view_file`, `grep`, `glob`, `list_dir`) are never restricted by boundary gates even when targeting Red Zone files. This ensures agents can read boundaries and weak spots without deadlocking.
8. **Session-Tool Guard (Wave U, Tier 2):** On `pre-tool-use`, `hooks/dispatch.py` governs the session tools (a PascalCase name with the word `Session`/`Sessions`, `SendToSession` and `SetSessionArchived` alike; the `Cron*` tools; and a `DeferredToolCall` wrapper by its inner name; `mcp__*` names are third-party tools) for one kind of caller only: a chat the latest manage report records as a launched role chat, other than the intake dispatcher's own chat.
   - The calling chat is the payload's `session_id`, `sessionId` or `conversationId`, else `ZCODE_SESSION_ID`, `CLAUDE_SESSION_ID` or `CLAUDE_CODE_SESSION_ID`. `session_id` and `sessionId` were observed live (ZCode Desktop 4.2.0 build `f472766a`, 2026-12-12); `conversationId` is tested and was never seen on a live call. No identity, a missing or unreadable `.agents/meta-project.json`, or — on an `orchestrator-hosted` installation — a latest manage report that is unreadable or missing from an existing reports directory means `deny`; an installation without a reports directory, or whose report launched no chat, has no role chat to govern.
   - **Mode source order**, read on every call: the `mode:` line of the newest open Assignment in `.agents/project_knowledge/tasks.md` first; with no open Assignment, the `mode` of the intake dispatcher's first packet in the chat's own store; else the installation's `interaction_mode`. The line is parsed with `find_assignment_rows` and `assignment_mode` of `scripts/record_step.py` (the ledger tool's own parsers) and must be exactly `route` or `chain` — a missing or malformed line, or a ledger that exists but cannot be read, is `route` for the guard.
   - `route` mode denies every session tool to a role chat. `chain` mode admits `SendToSession` and `OpenSession` to a recorded roster peer and to the dispatcher's chat (an escalation, a final report) and `WaitSessions`/`ReadSession` without a target check; every other session tool stays denied in both modes. A `chain` the installation cannot run (`orchestrator-hosted` with `handoff_relay: enabled`) is `route`.
   - **No hand writes to the ledger:** `.agents/project_knowledge/tasks.md` is written by `scripts/record_step.py` alone. A write tool called on it from a governed role chat is denied under any spelling of the path (absolute, relative to the call's working directory, through a link); `Bash` stays the tool path, and a correction of the file itself goes to the intake dispatcher.
   - The guard reads only and never returns the hook environment. The payload `mode` and `permission_mode` (the chat's permission mode) are never read.
   - Wiring: the plugin manifest `hooks/hooks.json` routes these tools to the dispatcher through a third `PreToolUse` matcher (`Session|Cron|DeferredToolCall`). `hooks/install.py` does not write that matcher into a local harness configuration.
   - Both rules ship with the repository hook. They reach a session through the installed plugin only: they apply from the release that carries them, after the plugin is updated.
9. **CSRF-Token Print Guard (Antigravity; every conversation, dispatcher included).** On every `pre-tool-use` shell line (`bash`/`run_command`-class tools), the guard denies any command that would print or expand the value of `ANTIGRAVITY_CSRF_TOKEN` in any access syntax (`echo $VAR`, `printenv`, `set`, whole-environment dumps, prefix wildcard listings such as `set ANTIGRAVITY_CSRF*`; quoted segments are scanned too). Presence tests that do not emit the value stay allowed (`[ -n "$ANTIGRAVITY_CSRF_TOKEN" ]`, `if defined ANTIGRAVITY_CSRF_TOKEN`, `Test-Path env:ANTIGRAVITY_CSRF_TOKEN`, `'ANTIGRAVITY_CSRF_TOKEN' in os.environ`). The guard stands before the `META_PROJECT_ALLOW_RED_ZONE=1` override — a secret is not a red-zone permission — and is fail closed: an internal error of the guard denies the line. The `handoff_channel.py push` helper passes its environment to the `agentapi` child untouched and reads nothing of the token itself; the single exception is the dispatcher-only loopback `conv-*` client, which reads the token in memory alone — for the `x-antigravity-csrf-token` header of the loopback request — and never prints, logs, or passes it to a shell command.
10. **Agentapi Monopoly Guard (Antigravity role conversations).** The `agentapi` subcommands `new-conversation` and `send-message` — starting and addressing conversations — are the intake dispatcher's monopoly. A `pre-tool-use` shell line that carries either call in a command position (the two-word `language_server(.exe) agentapi` wrapper included) is denied in every conversation that the latest manage report does not record as the intake dispatcher's chat; that recorded dispatcher conversation is admitted, and a caller whose conversation id no launch record names is treated as a role chat (fail closed). The interaction mode is read the way the session-tool guard reads it (the newest open Assignment's `mode:` line, else the dispatcher's first packet, else the installation resolver, else `route`; a `chain` that cannot run is `route`), and the monopoly binds in `route` mode. Fail closed like every guard.
   **The honest boundary** (verbatim from `skills/relay-handoff/references/dispatcher-loop.md`): "The honest boundary: these guards prevent casual disclosure and casual monopoly calls from a command line; they are not a sandbox — a role with a shell reaches the environment through code (python, node, a compiled program) and runs the carrier through variable indirection, a script file, an `-EncodedCommand` payload, code embedding or an unknown interpreter or launcher."
11. **What SessionStart injects (read-only, budget <= 4000 characters).** In a Meta-Project repository: the classified repository state and facts digest; an Epistemic Alert counting open unverified items in `tasks.md` (the same form classification as `triage_incident.py check-tasks`); a Memory Advisory when observations or tasks exceed compaction thresholds; Post-Compaction Grounding on a compaction-sourced start; and, inside an Antigravity conversation, the identity block of the recorded role (`Meta-Project Identity: actor=... | role=... | installation=...`) or an explicit UNRESOLVED block telling the chat to fail closed and report an unresolved identity; plus, when the scenario enables the relay and packets are pending, the line `Handoff relay: N packet(s) pending — <role> (<count>); read with: python scripts/handoff_channel.py list --role <your role>`. The hook never writes files and never creates locks.

---

## 4. Red-Zone Policy (`ask` vs `force_ask` vs `deny`)

1. **Why plugins default to `--red-policy ask`:** Meta-Project defines the Red Zone as *"Prohibited Without Direct User Confirmation"*. Shipping global plugins (`hooks.json`, `hooks/hooks.json`) with `--red-policy ask` ensures interactive coding harnesses pause to ask the user instead of dead-ending legitimate user-approved work, while non-interactive or ask-unsupported harnesses (`cursor`, `copilot`, `codex`) automatically degrade fail-closed to `deny`/`block` (`rc=2`).
2. **`ask` vs `force_ask` (Antigravity):**
   - `ask`: Prompts via harness UI and respects Antigravity's `"Always Allow"` permission cache.
   - `force_ask`: Always prompts the user on every Red Zone tool attempt in Antigravity (ignores `"Always Allow"` cache). On `claude-code`, `zcode`, and `gemini`, `force_ask` maps cleanly to `ask`; on `cursor`, `copilot`, and `codex`, it degrades fail-closed to `deny`/`block`.
   - `deny`: Unconditional hard block across all harnesses (`rc=0` with `decision: "deny"` on `antigravity`/`gemini`, `rc=2` elsewhere).
3. **Precedence & Trust Boundary (`boundaries.md > CLI --red-policy > default ask`):**
   - A repository sets its own policy inside Red-Zone `.agents/project_knowledge/boundaries.md` using a single directive outside code blocks:
     `Red-Zone Policy: ask` (or `force_ask`, or `deny`, or HTML comment `<!-- red-zone-policy: deny -->`).
   - Because `boundaries.md` overrides global plugin CLI flags (`--red-policy ask`), a strict repository can enforce `deny` or `force_ask` without modifying global plugin manifests.
   - **Why NOT `.agents/meta-project.json`:** `.agents/meta-project.json` is Yellow Zone; storing Red-Zone enforcement settings there would allow an agent editing Yellow Zone files to downgrade its own Red-Zone gate. Any policy key in `meta-project.json` is ignored. Invalid values or duplicate/conflicting directives in `boundaries.md` fail closed to `deny`.
4. **How to Override for a Single Repository or Command:**
   - **Per-repository (recommended):** Edit `.agents/project_knowledge/boundaries.md` (with user confirmation) and set `Red-Zone Policy: deny` (or `force_ask` / `ask`).
   - **Per-harness local install:** Run `python hooks/install.py install --harness <harness> --red-policy <ask|force_ask|deny>`.
   - **Temporary sanctioned operator override:** Export `META_PROJECT_ALLOW_RED_ZONE=1` for a single shell/process or Git commit (`META_PROJECT_ALLOW_RED_ZONE=1 git commit ...`).

---

## 5. CLI Usage

### Installation (`hooks/install.py`)

```bash
# Install hooks for a specific harness using the default interactive --red-policy ask (chains git pre-commit by default)
python hooks/install.py install --harness claude-code

# Install hooks for all supported harnesses without git hook (deduplicates claude-code / zcode settings)
python hooks/install.py install --harness all --no-git-hook

# Install with strict per-prompt confirmation in Antigravity (skips "Always Allow" cache)
python hooks/install.py install --harness antigravity --red-policy force_ask

# Install with unconditional fail-closed Red Zone blocking
python hooks/install.py install --harness claude-code --red-policy deny

# Install with opt-in read journal gating for Yellow Zone files
python hooks/install.py install --harness claude-code --with-read-gate
```

### Verification (`hooks/install.py verify`)

Runs syntax checks, marker validation, and 5 live dry-run probes (`session-start`, `pre-tool-use` green allow, `pre-tool-use` red `ask`/`force_ask`/`deny` honoring `boundaries.md` precedence, `pre-tool-use` read on Red Zone per ADR #15, and `pre-tool-use` Bash anti-bypass guard):

```bash
python hooks/install.py verify --harness claude-code
python hooks/install.py verify --harness all
```

### Uninstallation (`hooks/install.py uninstall`)

Safely removes only Meta-Project hook entries, leaving user hooks and custom configuration keys intact:

```bash
python hooks/install.py uninstall --harness claude-code
python hooks/install.py uninstall --harness all --with-git-hook
```

### Event Dispatcher (`hooks/dispatch.py`)

Direct dispatcher invocation (normally invoked by harness runner via `stdin`):

```bash
python hooks/dispatch.py --harness claude-code --event pre-tool-use
python hooks/dispatch.py --harness antigravity --event pre-tool-use --red-policy force_ask
python hooks/dispatch.py --harness cursor --event session-start
python hooks/dispatch.py --harness gemini --event pre-tool-use --with-read-gate
```
