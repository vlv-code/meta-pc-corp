# Installing `meta-pc-corp` (Plugin First, Attic Later)

> **Architectural rule:** Installing the **`meta-pc-corp`** plugin and initializing an attic ("Чердак") are **two separate user actions**. One installed plugin serves **zero, one, or many** independent attics.

| User intent | What happens | Where the action stops |
|---|---|---|
| **Install plugin** (`"Install plugin https://github.com/vlv-code/meta-pc-corp"`) | Detects harness, installs package + 12 skills into client storage, verifies dependencies & `init-attic` availability | **Stops here.** Current working directory is untouched. No `.attic/`, no local hooks, no target folder chosen |
| **Initialize an attic** (`"Run init-attic here"`) | Pins current working folder (or explicit path), agrees profile/models/hooks, deploys autonomous book + local runtime, binds and verifies hooks for the chosen harness | Verified autonomous attic in that folder (or an honest incomplete report with exact next steps) |
| **Update plugin** (`"Update plugin"`) | Updates the client package and verifies skill discovery | Existing attics and their policies are untouched |
| **Update an attic** (`"Run update-attic"`) | Runs `check -> apply` (with journal & rollback) on managed files of one chosen attic | Only that attic's managed runtime changes |

---

## Mandatory Rules for Agents Installing the Plugin (Stage 1)

When the user asks to **install the plugin**:

1. **NEVER run `init-attic` automatically** — not even when the current working directory is empty.
2. **NEVER choose a folder from README examples** (paths like `~/corp-attic` in manuals are illustrative only).
3. **NEVER store the current project folder as a "last target"** or inject attic-specific paths/rules into global client instructions.
4. **Distinguish three paths at all times:**
   - `<package-root>` — where the installed plugin package lives (contains `plugin.json`, `INSTALL.md`, `scripts/`, `skills/`, `hooks/`, `adapters/`, `templates/`);
   - `<session-cwd>` — the user's current working directory (must remain byte-identical during plugin installation);
   - `<attic-root>` — chosen later when the user explicitly invokes `init-attic`.
5. **Keep the full package intact** in the client's native plugin storage (or client skills/apps directory if no native plugin store exists) so that removing any temporary checkout leaves a fresh process able to run `init-attic`. Never leave a permanent clone inside user project directories on your own initiative.
6. **Verify the package before finishing:**
   ```bash
   python "<package-root>/scripts/check_package.py" --package "<package-root>" --json
   ```
   Confirm Python 3.10+, package identity (`meta-pc-corp`), 12 skills, templates, hooks, and adapters. Do not alter system-wide settings, global models, permissions, or foreign hooks.
7. **Distinguish verification levels honestly:**
   - *Files available* (package present on disk and verified by `check_package.py`);
   - *Client discovered skills* (client recognizes `init-attic` and the other 11 skills);
   - *Restart required* (if the client reloads plugins/skills only in a new session).
8. **Stop with this concise confirmation once installation succeeds:**
   - RU: `Плагин установлен. Доступны 12 навыков. Открой нужную папку и вызови init-attic.`
   - EN: `Plugin installed. 12 skills are available. Open the target folder and invoke init-attic.`
   Add any factual client limitations (for example, if a restart is required or native hooks are unavailable).

---

## Policy Refusals & Authorization Rules (Before and After Init)

These rules apply from the moment the plugin is installed — even before any attic is created:

1. **No-Bypass Discipline (applies under every avatar):** *«Отказ политики является основанием для диагностики и обращения к оператору. Запрещается искать альтернативные каналы исполнения отклонённого действия. Явное разрешение пользователя реализуется через предусмотренный механизм авторизации.»*
   - Switching tools, models, roles, sessions, delegating to MCP/subagents, or deferring execution never grants additional permissions. Built-in operator dialog tools (`question`, `ask_user`, `ask_question`, etc.) remain permitted even during a policy refusal.
   - | Signal | Expected reaction |
     |---|---|
     | Technical error / unsupported tool | Clarify error, fix arguments, or choose a permitted equivalent |
     | Only one method is denied | Check whether policy explicitly allows a standard alternative path |
     | Confirmed denial / insufficient rights | Stop the affected action; give operator one clear reason + authorized next step |
     | Unclear refusal / broken policy / mandatory check down | Run read-only diagnostics without mutating targets; never treat as allowed |
     | Question, doubt, one-off wish, quote of old consent | Answer or clarify; never save as standing permission or edit files |
2. **Never set `ATTIC_ALLOW_WRITE=1` globally:**
   - Do **not** put `ATTIC_ALLOW_WRITE=1` into OpenCode server environment variables, shell profiles, or global client configs — that weakens per-call confirmation for all subsequent sessions and all other attics running in that environment.
   - Keep per-call confirmations (`--confirm-write` on mutator CLIs).
3. **Never hand-edit `policies/access.md` with `sed`:**
   - Always preflight the active model during `init-attic` (`--current-model` + agreed `--allow-model`), and edit existing `policies/access.md` files strictly through `.attic/scripts/manage_policy.py` (`show` / `plan` / `apply --plan --confirm-hash --confirm-write` / `rollback`), which validates syntax, previews diffs, and backs up before writing.
4. **Connect only your active harness by default:**
   - Check already-installed adapters first via `python "<package-root>/hooks/install.py" detect --target "<target>" --json`. Recommend connecting **only the current harness** (never `--harness all` by default, which creates unused `.claude/`, `.codex/`, `.cursor/`, `.gemini/`, `.github/` directories). Additional harnesses can always be added later.
5. **Zero Secrets in dialogue & honest sanitization verification:**
   - Never repeat or quote discovered secrets (passwords, tokens, private keys) in chat — report only file path, line, category, and `digest8`, and recommend rotating any secret that was exposed. Never claim sanitization is complete unless `check_privacy.py --strict-artifacts` reports `sanitization_complete: true` (zero `.pyc`, `.bak-*`, or unscanned binary leftovers).

---

## Per-Harness Plugin Installation

All 12 skills use attic-scoped names (`init-attic`, `scan-attic`, `import-attic`, `curate-attic`, `tune-attic`, `harvest-artifact`, `export-sanitized`, `ground-attic`, `record-experience`, `triage-attic`, `update-attic`, `push-to-hive-attic`) with zero overlap against `meta-project`. Outside an initialized attic, skills that require a book return a brief message and suggest running `init-attic` — they never auto-initialize or scrape corporate data from ordinary folders.

| Harness | Native plugin / skill install | Global hook/adapter rule |
|---|---|---|
| **Claude Code** | Install from marketplace/plugin root (`.claude-plugin/plugin.json` + `marketplace.json`) | Per-attic hooks configured later by `init-attic` (`.claude/settings.json`) |
| **ZCode** | Install from `.claude-plugin/plugin.json` | Shares `.claude/settings.json` surface; configured later by `init-attic` |
| **Antigravity** | Install product package root (`plugin.json` + `hooks.json`) | Per-attic `.attic/hooks.json` configured later by `init-attic` |
| **Codex** | Register package `skills/` in client skill path (keep full package together) | Per-attic `.codex/hooks.json` configured later by `init-attic` |
| **Gemini CLI** | Install extension from `gemini-extension.json` | Per-attic `.gemini/settings.json` configured later by `init-attic` |
| **Cursor** | Install plugin from `.cursor-plugin/plugin.json` | Per-attic `.cursor/hooks.json` configured later by `init-attic` |
| **GitHub Copilot** | Register skills from package `skills/` | Per-attic `.github/hooks/meta-pc-corp.json` configured later by `init-attic` |
| **OpenCode (v2.5.1+)** | Copy/link package into client storage and register `skills/`; optional global plugin via `python "<package-root>/hooks/install.py" install-global --harness opencode` | Global OpenCode adapter is **trust-gated** and silent outside trusted attics (zero Python spawns in ordinary folders; no hardcoded attic paths) |
| **Unknown / Base CLI** | Place the unpacked release archive in a user tools directory and run `check_package.py` | Full local CLI works without client plugins (`Base Fallback Mode`); state clearly if native hooks are unsupported |

### Global OpenCode adapter first (one JS plugin per user)

Install the OpenCode adapter **once per user** (`hooks/install.py install-global --harness opencode`); attics then carry the local runtime + trust registration only, and `init-attic` does not need to re-render a per-attic JS client copy. When a global and a per-attic client copy coexist, `install.py detect` flags the topology (`duplicate_verdict: DUPLICATE`); the consent-gated migration (`update_attic.py apply --migrate-adapters` or `init_attic.py --migrate-adapters`) quarantines the per-attic copy under `.attic/runtime/deprecated-adapters/` — it never deletes files, and foreign copies or ambiguous topologies fail closed. Details: `hooks/README.md` § "Global adapter first (OpenCode)".

---

## Stage 2 — Creating an Attic Later (`init-attic`)

Open the desired empty folder in a new or existing chat and ask:

> Запусти init-attic в текущей папке. Согласуй настройки, разверни Чердак и проверь интеграцию с этой средой.

Or via manual CLI (always pass `--target` explicitly — never rely on process cwd after `cd` into the package):

```bash
python "<package-root>/scripts/init_attic.py" --target "<attic-root>" --harness <harness> --current-model "<active-model>" [--allow-model "<active-model>"] --access-profile corp-strict --install-hooks --hooks-mode required [--maintenance-mode manual|automatic] --json
```

Pass `--current-model "<active-model>"` so preflight validates the active model before creating files (never self-locks). For required hook enforcement pass **both** `--install-hooks` and `--hooks-mode required` (omit `--install-hooks` and keep `--hooks-mode optional` for hook-free CLI fallback). Maintenance Mode is chosen at init: `--maintenance-mode manual` (the default — every write waits for per-call consent) or `--maintenance-mode automatic` (the agent processes allowed materials on its own within the delegated task; narrow auto-authorization — the plan engine stays mandatory and `--expect-hash` is an integrity check, never an approval). Switching later rides tune-attic plans only; existing attics are never rewritten at update or re-init. Hooks are installed **only after** the attic structure and local runtime (`.attic/hooks/`, `.attic/adapters/`, `.attic/manifest.json`) are created, and only for the chosen `--harness` (never `--harness all` by default). For OpenCode (`v2.5.1+`), `init_attic.py` reports `client_loader_verified: "not_checked"` until you verify live client loading (`opencode debug agents --standalone --log-level debug --print-logs` or `hooks/install.py verify --harness opencode --probe-opencode-loader`). Once initialized, the attic is autonomous: removing a temporary checkout does not break daily CLI or local hook operation.

---

## Two-Tier Updates & Clean Removal

- **Update the plugin package:** replace/update `<package-root>` using your client's package mechanism. Existing attics keep their installed runtime and policies unchanged.
- **Update one attic (including upgrades from v1.3.1):** run `python "<new-package-root>/scripts/update_attic.py"` from the **verified new package** (not the old `.attic/scripts/update_attic.py`, which may not know about newer runtime components such as `manifest.json`, `hooks/`, `adapters/`, or the managed `.opencode/plugins/meta-pc-corp.js` copy): save the `check` JSON and pass `--check-report` to `apply` (reversible via `restore`). After updating from `v1.3.1`, review `policy_notices` and add `opencode` to `policies/access.md` separately via `.attic/scripts/manage_policy.py` if needed. If `.opencode/plugins/meta-pc-corp.js` was updated, restart OpenCode and verify the loaded V2 adapter. The `check` result also carries the read-only `hooks_migration` survey — the migration report for old installations.
- **Rebind old hook bindings (moved/upgraded installations):** `python "<attic-root>/.attic/hooks/install.py" migrate-hooks --target "<attic-root>" --dry-run --json` is report-only by default (nothing changes). `--apply` — the separate explicit approval — rebinds OWNED managed records to the verified book-local runtime: originals are saved under `.attic/runtime/` (excluded from Git and Hive), foreign hooks, order, settings, interpreter and red_policy are preserved, affected configs are restored on error, and re-migrating an unchanged installation gives zero records. A missing or uncompilable runtime is never rebound — canonical restore (`repair_attic.py`, then idempotent re-install) is proposed first; ambiguous configs stay with the operator; missing clients are never installed. The local+global adapter duplication stays the separate `--migrate-adapters` consent mechanism above.
- **Disable integration without losing data:** remove only plugin hooks/adapter (`python "<attic-root>/.attic/hooks/install.py" uninstall --harness <harness> --target "<attic-root>"`, and for global OpenCode `uninstall-global --harness opencode`). Your knowledge pages, books, policies, and unrelated client settings remain untouched.
