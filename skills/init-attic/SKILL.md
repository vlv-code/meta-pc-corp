---
name: init-attic
license: MIT
compatibility: "Requires Python 3.10+"
description: Initialize or non-destructively register a harness on a standalone autonomous corporate workstation attic workspace (AGENTS.md, pages, policies, .attic/ manifest, local scripts, skills, hooks, adapters, and optional read-only host profile).
---

# init-attic

## When to invoke skill

- The user explicitly asks to initialize a corporate operations attic ("Чердак") in the current folder or an explicitly named target directory (NEVER during plugin installation — plugin installation is separate and stops before init).
- An existing attic needs a second harness registered (`HEALTHY_NEW_HARNESS`) or non-destructive recovery (`PARTIAL_CORRUPTED`).
- The user wants to generate or refresh `knowledge/environment/host-profile.md` via `--probe-host`.
- The user explicitly asks to configure or update only the local companion persona/voice (`personalization/avatar.md`, e.g. «настрой только аватар») on an existing attic without re-deploying runtime.

## Responsibility Boundaries

- **Owns:**
  - Pinning the absolute session working directory BEFORE changing directories into `<package-root>`.
  - Read-only workspace survey (`inspect_attic.py`) and read-only detection of already-installed local/global adapters (`hooks/install.py detect`).
  - Asking the operator a short set of plain-language questions (no technical jargon) before any write, recommending **only the current harness** (never `--harness all`).
  - Preflighting active session model/endpoint compatibility BEFORE writing files (`--current-model`, `--current-endpoint`) so initialization never triggers self-lockout; guard activation is deferred until post-init verification passes.
  - Transactional non-destructive scaffolding of templates, `.attic/manifest.json`, `.attic/scripts/`, `.attic/skills/`, `.attic/hooks/`, `.attic/adapters/`, and `.attic/attic.json` via `<package-root>/scripts/init_attic.py`.
  - Installing and verifying hooks for the single active harness **after** the attic structure and local runtime exist (`--install-hooks`).
- **Must NOT do:**
  - Run automatically during plugin installation, even when the current directory is empty.
  - Ask persona/avatar questions during Stage 1 plugin installation (personalization belongs strictly to `init-attic` or explicit re-configuration inside an attic).
  - Save temporary session wishes («сегодня покороче», «без иронии»), answers to «почему», inferred profession guesses, secrets, addresses, or third-party data into `personalization/avatar.md`, or overwrite `personalization/avatar.md` without showing the exact preview and obtaining explicit consent via `pref_ledger.py set --page avatar --personalization`.
  - Treat the avatar name as `personalization/identity.md` (instance ID) or let persona tone weaken policies/boundaries.
  - Pick an example path from documentation (e.g. `~/corp-attic`) or auto-create a child folder without explicit user instruction.
  - Claim that OpenCode (or any already-detected harness) is unsupported without checking `hooks/install.py detect` first.
  - Install hooks before `init_attic.py` creates the attic or recommend `--harness all` by default.
  - Bypass a policy or guard refusal via alternative tools, models, MCP servers, subagents, or manual `sed` edits (policy refusal -> diagnose and ask the operator; use `manage_policy.py` for policy edits).
  - Recommend setting `ATTIC_ALLOW_WRITE=1` globally in client/server environment variables (always keep per-call `--confirm-write`).
  - Overwrite existing user pages, custom policies, or silently update an already-initialized runtime version on re-init (use `update-attic` for upgrades, `repair_attic.py` for missing files).
  - Force-initialize over a `FOREIGN_WORKSPACE`, non-empty unmarked folder, or nested subdirectory of an existing attic without explicit user confirmation (`--force-foreign`, `--confirm-nonempty`, `--allow-nested`).
  - Auto-add wildcard `*` model/provider allowlists or probe/store credentials during host discovery.

## Execution steps

1. **Pin the absolute target directory first** (before any `cd` into `<package-root>`). An explicit user-supplied path takes priority; otherwise capture the current session directory verbatim.
2. **Survey the target and detect already-installed adapters strictly read-only:**
   ```bash
   python "<package-root>/scripts/inspect_attic.py" --target "<abs-target>" --harness <harness> [--model "<active-model>"] --read-only --json
   python "<package-root>/hooks/install.py" detect --target "<abs-target>" --json
   ```
   Review `detected_adapters` and `supported_harnesses` (which includes `opencode`!) so you accurately reflect any integration that is already active instead of guessing.
3. **Inspect the returned `state` and preconditions:**
   - `FOREIGN_WORKSPACE`: STOP and ask the user for explicit confirmation before passing `--force-foreign` (name the detected markers).
   - `INCOMPATIBLE_SCHEMA`: STOP and report the schema mismatch; do not mutate the directory.
   - Non-empty unmarked `NONE`: STOP and ask for explicit confirmation before passing `--confirm-nonempty`.
   - Subdirectory of an existing attic: report the discovered parent attic root and do NOT create a nested attic accidentally.
4. **Ask the operator ONE compact set of plain-language questions before writing** (avoid jargon like `access_profile`, `allowlist_endpoints`, `red_policy` — explain the choice in simple human words with clear defaults):
   - *Folder:* «Развернуть Чердак прямо в папке `<abs-target>`?» (English: "Initialize the attic in `<abs-target>`?")
   - *Knowledge-base mode:* «Как вести базу знаний? Вручную — покажу план и дождусь согласия перед записью. Автоматически — сам разберу рабочие материалы, сохраню знания, проверю результат и покажу отчёт. Спрошу, если потребуется решение за пределами этого режима.» (English: "How should the knowledge base be maintained? Manually — I will show a plan and wait for consent before writing. Automatically — I will process the working materials myself, save the knowledge, verify the result, and show a report; I will ask if a decision is needed beyond this mode.") Carry the answer as `--maintenance-mode manual|automatic` (default: manual). The mode changes WHEN consent is asked — never WHAT may be touched; switching it later rides tune-attic only (preview + rollback), never a chat remark.
   - *Current model:* «Вы сейчас работаете в `<harness>` с моделью `<active-model>`. Разрешить этой модели работать с этим Чердаком? (Если модель запущена на корпоративном сервере, можно также указать его адрес.)» (English: "You are using `<harness>` with model `<active-model>`. Allow this model in this attic? Optionally add your corporate inference URL.")
   - *Automatic checks (hooks):* «Подключить автоматическую защиту (хуки) для `<harness>`? Рекомендую только текущую среду — остальные можно подключить позже.» (English: "Enable automatic guard hooks for `<harness>`? Recommended: current harness only — others can be added later.")
   - *Strict mode & host notes:* «Оставить строгий корпоративный режим по умолчанию (облачные модели запрещены, отправка наружу выключена) и нужно ли снять краткую сводку об ОС/инструментах этой машины?» (English: "Keep strict corporate defaults (no external models, no outbound push) and optionally record basic host OS/tool metadata?")
   - *Optional onboarding depth (user may skip any time):*
     - **Fast (default):** neutral communication style, ready book immediately; personalization can be added later.
     - **Personalized (opt-in):** after the book is verified `OK`, run a brief voice interview (work focus, preferred companion role/address/tone, 2 quick calibration examples on familiar admin situations — see `docs/personalization/calibration.ru.md` in dev repo), show the exact resulting `personalization/avatar.md` (target ≤ 30 lines, ~2 KB UTF-8, real `last_verified` date, observable behaviors rather than vague adjectives), and save ONLY after explicit approval via:
       ```bash
       python .attic/scripts/pref_ledger.py set --root "<abs-target>" --page avatar --content-file "<draft-path>" --personalization --json
       ```
     - **Extended (opt-in):** optional additional harnesses, agreed script/doc import locations, or voluntary team-sharing discussion (`push_policy` stays `disabled` by default in both profiles).
   - **Avatar-only mode («настрой только аватар» on an existing attic):** read existing `personalization/avatar.md` + `pref_ledger.py list`, agree changes, show exact diff/preview, and save via `pref_ledger.py set --page avatar --personalization` without touching runtime or policies.
5. **Run the single transactional initialization plan with explicit `--target` and `--current-model`:**
   ```bash
   python "<package-root>/scripts/init_attic.py" --target "<abs-target>" --harness <harness> --current-model "<active-model>" [--current-endpoint "<url>"] --access-profile corp-strict [--allow-model "<pattern>"] [--allow-endpoint "<url>"] [--probe-host] [--maintenance-mode manual|automatic] [--install-hooks --red-policy ask] --json
   ```
   - **Preflight compatibility (zero writes on mismatch):** if `--current-model` is denied by the planned policy, `init_attic.py` refuses with `REFUSED_MODEL_INCOMPATIBLE` **before** creating any files and before activating the guard. Ask the operator whether to add `--allow-model "<active-model>"` or switch models — never work around the refusal.
   - **Deferred guard activation:** during fresh init, `.attic/runtime/init-state.json` keeps the guard inactive until structure, policies, runtime, index, hooks, and post-init model compatibility checks ALL succeed, and only then registers the attic in the trust registry.
   - On **re-init** (e.g. adding a second harness under `Write Policy: deny`, with explicit per-call `--confirm-write`), existing pages, policies, and runtime files are preserved untouched; if the package build differs from `.attic/manifest.json`, report `update_available: true` and advise `update-attic` instead of silently overwriting. The `--maintenance-mode` choice applies to FRESH init only — re-init never rewrites the book's policy (the result discloses `maintenance_mode_applied: false` with an honest note).
   - To add/remove models or harnesses later on an existing attic, ALWAYS use `.attic/scripts/manage_policy.py` (`show` / `plan` / `apply --plan --confirm-hash --confirm-write` / `rollback`), NEVER manual `sed`.
6. **Check the JSON `status` honestly (never assume success):**
   - After successful init only, `python -I -B .attic/scripts/credentials.py doctor` from the target can report optional input and keyring candidates. No secret is needed at init. A missing helper does not block init. Never enable client flags or change permissions for this. A candidate is not proof of a functioning dialog. Only at the operator's request, use `test-input` with the public phrase `attic-test` to verify a live dialog. Use only a helper listed under `dialog_candidates`, optionally selected with `--dialog`. In Windows CredUI use the Password field and keep the application alias.
   - `OK` (`rc=0`): report created/skipped counts, registered harness, local `.attic/manifest.json` build ID, hook verification verdict, `guard_activated`, and any `update_hint` / policy notes.
   - `REFUSED_MODEL_INCOMPATIBLE`, `INCOMPLETE_INIT`, or `INIT_ROLLED_BACK` (`rc=1`): surface `reason`, `warnings`, and `next_step` verbatim to the operator so they can decide cleanly.
