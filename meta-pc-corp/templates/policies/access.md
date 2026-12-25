---
# access_profile: corp-strict (default; rendered by init-attic --access-profile)
allowed_harnesses: ["claude-code", "zcode", "antigravity", "codex", "gemini", "cursor", "copilot", "opencode"]
allowed_models: ["local/*", "ollama/*", "vllm/*", "llama.cpp/*"]
unknown_model_policy: deny
allowed_endpoints: ["http://127.0.0.1:*", "http://localhost:*"]
git_remote_policy: forbid
allowed_git_remotes: []
push_policy: disabled
---
# Access & Model Policy

Controls which agent harnesses, model identifiers, provider endpoints, and git remotes are permitted in this attic workspace.

## Access Profiles (fail-closed defaults)

The frontmatter above ships as the **`corp-strict`** profile. `init-attic` renders one of two named profiles into this file at deploy time:

```
python scripts/init_attic.py --target <attic-dir> --access-profile corp-strict
python scripts/init_attic.py --target <attic-dir> --access-profile corp-managed
```

- **`corp-strict`** (default): explicit harness allowlist, local-model allowlist, `unknown_model_policy: deny`, loopback-only `allowed_endpoints`, `git_remote_policy: forbid`. Intended for air-gapped or local-only attics.
- **`corp-managed`**: the same deny-by-default core, with `git_remote_policy: allowlist` and a centrally-managed `allowed_git_remotes` structure. It starts empty (deny all remotes); operators add approved corporate URLs from central configuration instead of weakening the core. It is never weaker than `corp-strict` in any dimension.
- Unknown profile names fail closed: `init-attic` refuses with an error and deploys nothing.

## Push Governance (`push_policy`)

Push is **OPTIONAL** and ships **disabled by default** (v1.2 §D / s4): `push_policy: disabled` means nothing is pushed from this attic without an explicit operator instruction. Enabling push is a deliberate Red-Zone policy edit — set the frontmatter value to `enabled` by hand (`init-attic` never overwrites this file, so the edit survives re-initialization). `git_remote_policy` remains the second gate, unchanged: `forbid` blocks remotes outright; `allowlist` admits only centrally-approved URLs. Check the gate verdict any time with `python .attic/scripts/check_access.py --push-gate --json` (allowed only when `push_policy: enabled` AND `git_remote_policy` is not `forbid`).

When push is enabled, the pre-push gates are engine primitives: tracked-mode privacy sweep CLEAN, the full test battery, and the `hive-push` second filter over the whole pushed set (`check_privacy.py --profile hive-push` — secrets and private-tier PII BLOCK; business context is allowed; `tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/`, `personalization/` content is push-scope excluded and REFUSES the scan visibly — it never leaves). The `push-to-hive-attic` skill (v1.2 §D — the skill directory lands in s6) orchestrates these primitives per push. The framework repo itself may be pushed **through** these gates («можно спокойно пушить» — gates, not around them).

### Endpoint semantics

`allowed_endpoints` is checked when a provider endpoint is presented (`check_access.py --endpoint <url>` or a hook that can observe it). Presented values are normalized — lowercased, trailing `/` stripped, `http://` assumed when no scheme is given — then matched as globs against the list. An **empty list denies any presented endpoint**; when no endpoint is observable, the check is skipped and the harness/model contract applies (see below). Approved corporate inference servers can be added explicitly, for example `https://inference.corp.example:8443`.

## Customizing Beyond the Profiles

`init-attic` never overwrites an existing `policies/access.md`, so local edits survive re-initialization. When editing by hand, keep `unknown_model_policy: deny` and avoid wildcard `*` entries: the engine fails closed on every unknown input, and each widened list widens the attack surface.

## Hook-Level Model Visibility Boundary

Pre-tool or session hooks may not always receive an authoritative upstream model identifier or provider endpoint from every harness. When a hook cannot observe the active model name, `check_access.py` treats the model as unknown and applies `unknown_model_policy` (`warn` or `deny`) rather than claiming certainty it does not have. The endpoint allowlist is likewise engine-side: hooks enforce it only for the endpoint strings their harness payload actually exposes.

## Honest Security Boundary

These profiles and the hooks that enforce them govern **cooperative** agents inside this workspace. They are configuration-level policy, not a security perimeter: a determined or non-cooperative process can bypass them entirely. Hard isolation requires OS-level controls (dedicated user accounts, sandboxing, file permissions) and network-level controls (firewall egress rules, DNS policy). Treat this policy as a fail-closed default that honest tooling enforces, and as a documented statement of intent that adversarial tooling may ignore.
