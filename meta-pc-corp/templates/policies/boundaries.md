# Workspace Zone Boundaries

Red-Zone Policy: ask

## Green Zone
- `inbox/**`
- `workspace/**`
- `tools/drafts/**`
- `.attic/index.md`
- `.attic/runtime/**`

## Yellow Zone
- `knowledge/**`
- `experience/**`
- `tools/scripts/**`
- `tools/utilities/**`
- `tools/catalog.md`
- `workflows/**`
- `archive/**`
- `tasks/**`
- `personalization/**`
- `.attic/attic.json`
- `.attic/reports/**`

## Red Zone
- `AGENTS.md`
- `policies/**`
- `.gitignore`
- `.attic/scripts/**`
- `.attic/skills/**`
- `.attic/hooks/**`
- `.attic/adapters/**`
- `.attic/manifest.json`
- `.attic/hooks.json`
- `.claude/settings.json`
- `.codex/hooks.json`
- `.cursor/hooks.json`
- `.gemini/settings.json`
- `.github/hooks/meta-pc-corp.json`
- `.opencode/plugins/meta-pc-corp.js`

## Default Deny (Black Zone)

Any path not matched by Red, Yellow, or Green Zone globs is classified as `black` (Default Deny) and blocked unless explicitly mapped or overridden by the operator.
