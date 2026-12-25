# meta-pc-corp (repository)

<!-- META-PROJECT:ENTRY:BEGIN -->
[![Built with Meta-Project](https://img.shields.io/badge/Built%20with-Meta--Project-blueviolet)](https://github.com/vlv-code/meta-project)

Agent instructions: [AGENTS.md](AGENTS.md) | Policy: [.agents/project_knowledge/boundaries.md](.agents/project_knowledge/boundaries.md)
*To inspect, configure, or adapt your environment, run `python scripts/inspect_meta_project.py` or invoke the `init-meta-project` skill.*
<!-- META-PROJECT:ENTRY:END -->

This repository is laid out as a **two-layer tree**: the [meta-project](https://github.com/vlv-code/meta-project) wrapper framework stands at the base (canonical deployment at the repository root) and governs the whole tree, while the **meta-pc-corp product** — a zero-dependency corporate workstation agent attic ("Чердак") framework — is hosted as a self-contained subproject in [`meta-pc-corp/`](meta-pc-corp/).

```text
meta-pc-corp/                      # repository root = meta-project wrapper (canonical layout)
├── AGENTS.md                      # workspace passport (governs the whole tree)
├── scripts/  hooks/  skills/  templates/   # meta-project runtime (verbatim; deployed version pinned by .agents/framework-lock.json)
├── .agents/                       # single meta-project workspace (registry, knowledge slices, reports)
├── .claude-plugin/  .cursor-plugin/        # marketplace manifests forwarding to ./meta-pc-corp
└── meta-pc-corp/                  # THE PRODUCT — self-contained subproject
    ├── AGENTS.md                  # product manual (attic framework passport)
    ├── README.md / README.ru.md   # product documentation
    ├── scripts/  hooks/  skills/  templates/  tests/  docs/
    └── plugin.json  hooks.json  gemini-extension.json  .claude-plugin/  .cursor-plugin/
```

## Install «Чердак» (user path)

1. **Install the product plugin** for your harness. The product plugin identity (`name: "meta-pc-corp"`) lives in `meta-pc-corp/`; root marketplace manifests (`.claude-plugin/`, `.cursor-plugin/`) forward to `./meta-pc-corp`, so `claude plugin marketplace add vlv-code/meta-pc-corp` keeps working. Antigravity / Gemini / Codex / Copilot installations should point at the `meta-pc-corp/` subdirectory (manifests moved with the product).
2. **Initialize your attic** in a chosen folder — from the repository root, or through the `init-attic` skill inside your agent:
   ```bash
   python meta-pc-corp/scripts/init_attic.py --target ~/corp-attic --harness <harness> --probe-host
   ```
3. **Optional — install harness hooks** into the attic workspace:
   ```bash
   python meta-pc-corp/hooks/install.py install --harness all --red-policy ask --target ~/corp-attic
   ```
4. **Open the folder in your agent** — it reads `AGENTS.md` and `.attic/index.md` first (the `Orient → Recall → Reuse → Work → Capture` loop). Full product documentation: [English](meta-pc-corp/README.md) | [Русская](meta-pc-corp/README.ru.md).

## Working with the repository

- **Product work** (the attic framework): operate from `meta-pc-corp/` — product manual [`meta-pc-corp/AGENTS.md`](meta-pc-corp/AGENTS.md), test battery `python tests/run_parallel.py`, privacy gate `python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json`.
- **Layer invariant:** wrapper tooling runs from the root, product tooling runs from `meta-pc-corp/`; never invoke one layer's tools from the other layer's directory.

## Developer section — wrapper servicing (meta-project layer)

- Operate from the repository root — inspect `python scripts/inspect_meta_project.py --harness auto --read-only --json`, knowledge slices in [`.agents/project_knowledge/`](.agents/project_knowledge/), governance passport [AGENTS.md](AGENTS.md).
- Wrapper environment maintenance runs through the `init-meta-project` / `update-meta-project` / `manage-meta-project` skills (engine-managed tree — hand edits are documented deviations). The user path for the product itself is the install section above.

## Documentation

- [English product documentation](meta-pc-corp/README.md) | [Русская документация продукта](meta-pc-corp/README.ru.md)
- Workspace governance: [AGENTS.md](AGENTS.md) | Design spec & plan: [`meta-pc-corp/docs/superpowers/`](meta-pc-corp/docs/superpowers/) | Hardening backlogs: [v1.1](meta-pc-corp/docs/review-backlog.md) · [v1.2](meta-pc-corp/docs/review-backlog-v1.2.md) · [v1.3](meta-pc-corp/docs/review-backlog-v1.3.md) · [v1.4](meta-pc-corp/docs/review-backlog-v1.4.md) | Compatibility matrix: [`meta-pc-corp/docs/compatibility-matrix.md`](meta-pc-corp/docs/compatibility-matrix.md)
- Public one-page site: [vlv-code.github.io/meta-pc-corp](https://vlv-code.github.io/meta-pc-corp/) — source: `meta-pc-corp/docs/site/`, published from the `gh-pages` branch

---

*License: the wrapper layer is MIT-licensed meta-project (see root `LICENSE`); the product tree carries its own `meta-pc-corp/LICENSE`.*
