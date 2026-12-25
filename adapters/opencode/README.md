# OpenCode Adapter (`meta-pc-corp`)

Native OpenCode (`v2.5.1+`) integration for `meta-pc-corp` ("Чердак").

## Architecture

- **`bridge.py`** — Python 3.10+ stdlib engine adapter (native harness identity `opencode`). Handles access policy, zone boundaries, Write Policy, session/root isolation, stricter-decision merge, and redacted diagnostics.
- **`plugin.js`** — Thin zero-dependency ES module loaded by OpenCode from either:
  - Per-attic project directory: `<attic>/.opencode/plugins/meta-pc-corp.js` (installed by `init-attic --harness opencode --install-hooks` or `hooks/install.py install --harness opencode --target <attic>`);
  - Optional global plugin directory: `~/.config/opencode/plugins/meta-pc-corp.js` (installed via `hooks/install.py install-global --harness opencode`).

## Safety & Isolation Guarantees

1. **Silent outside attics:** In ordinary folders (or `meta-project` repositories), `plugin.js` checks markers in JS and returns immediately — **no Python subprocess**, no file reads/writes, no prompt injection.
2. **Dynamic discovery:** Root detection runs on every event; absence of an attic is never permanently cached, so creating an attic with `init-attic` inside an open chat takes effect immediately.
3. **Trust gate:** Arbitrary directories carrying fake `.attic/` files never execute local code automatically. Active hooks only run for attics registered in the user-profile trust registry (`$XDG_CONFIG_HOME/meta-pc-corp/trusted-attics.json` or `META_PC_CORP_TRUST_REGISTRY`).
4. **Session & root separation:** Model, endpoint, circuit-breaker, and policy evaluations are fresh per event and scoped by `(session, attic_root)`.
5. **Redacted diagnostics:** Error messages and diagnostics report only `{operation, component, category, outcome}` — never raw commands, file contents, tokens, or raw session IDs.
6. **Honest boundaries:** This adapter is cooperative integration for OpenCode sessions, not OS-level sandboxing. If a chat switches directories after attic messages were already sent to the model, the adapter stops new injections and advises starting a fresh chat for full history isolation.
