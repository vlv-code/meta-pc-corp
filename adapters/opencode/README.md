# OpenCode Adapter (`meta-pc-corp`)

Native OpenCode **Plugin API V2** (`v2.5.1+`) integration for `meta-pc-corp` ("Чердак").

## Architecture

- **`bridge.py`** — Python 3.10+ stdlib engine adapter (native harness identity `opencode`). Handles access policy (including structured `{providerID, id|modelID}` model objects), zone boundaries, Write Policy, session/root isolation, stricter-decision merge, and redacted diagnostics across `permission-evaluate`, `session-context`, `pre-tool-use`, `post-tool-use`, and `pre-compact`.
- **`plugin.js`** — Thin zero-dependency OpenCode V2 ES module (`export default { id: "meta-pc-corp", apiVersion: 2, async setup(ctx) { ... } }`) registering:
  - `ctx.permission.hook("evaluate", ...)` — mutates `ev.effect` strictly (`deny` > `ask` > `allow`) without weakening client denials;
  - `ctx.session.hook("context", ...)` — injects Orient digest, access-gated avatar reminder, and no-bypass footer;
  - `ctx.session.hook("compaction", ...)` — carries observed `(model, endpoint)` for the same `(session, atticRoot)` into `pre-compact` while preserving `unknown_model_policy` when model is absent;
  - `ctx.tool.hook("execute.before", ...)` / `ctx.tool.hook("execute.after", ...)` — defense-in-depth tool guard and per-session Circuit Breaker.
- Installed at:
  - Per-attic project directory: `<attic>/.opencode/plugins/meta-pc-corp.js` (installed by `init-attic --harness opencode --install-hooks` or `hooks/install.py install --harness opencode --target <attic>`);
  - Optional global plugin directory: `~/.config/opencode/plugins/meta-pc-corp.js` (installed via `hooks/install.py install-global --harness opencode`).

## Safety & Isolation Guarantees

1. **Silent outside attics:** In ordinary folders (or `meta-project` repositories), `plugin.js` checks markers in JS and returns immediately — **no Python subprocess**, no file reads/writes, no prompt injection.
2. **Dynamic discovery:** Root detection runs on every event; absence of an attic is never permanently cached, so creating an attic with `init-attic` inside an open chat takes effect immediately.
3. **Trust gate & deferred init:** Arbitrary directories carrying fake `.attic/` files never execute local code automatically. Active hooks only run for attics registered in the user-profile trust registry (`$XDG_CONFIG_HOME/meta-pc-corp/trusted-attics.json` or `META_PC_CORP_TRUST_REGISTRY`), and stay deferred while `.attic/runtime/init-state.json` marks first-time initialization in progress.
4. **Co-installation deduplication:** Shared plugin ID (`meta-pc-corp`) plus in-process event/call deduplication ensure that co-installing global and per-attic copies evaluates each call strictly once.
5. **Session & root separation:** Model, endpoint, circuit-breaker, and policy evaluations are fresh per event and scoped by `(session, attic_root)`. Switching attics or models resets cached session identity and re-evaluates `policies/access.md`.
6. **Operator dialog passthrough:** Built-in dialog tools (`question`, `ask_user`, `ask_question`, etc.) remain reachable even during policy refusals or required-mode verification failures.
7. **Redacted diagnostics:** Error messages and diagnostics report only `{operation, component, category, outcome}` — never raw commands, file contents, tokens, or raw session IDs.
8. **Honest boundaries:** This adapter is cooperative integration for OpenCode sessions, not OS-level sandboxing. Verify live client loading explicitly via `opencode debug agents --standalone --log-level debug --print-logs` (or `hooks/install.py verify --harness opencode --probe-opencode-loader`).
