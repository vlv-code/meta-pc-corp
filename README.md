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
├── scripts/  hooks/  skills/  templates/   # meta-project runtime (verbatim, framework_version 1.0.0-beta.7)
├── .agents/                       # single meta-project workspace (registry, knowledge slices, reports)
├── .claude-plugin/  .cursor-plugin/        # marketplace manifests forwarding to ./meta-pc-corp
└── meta-pc-corp/                  # THE PRODUCT — self-contained subproject
    ├── AGENTS.md                  # product manual (attic framework passport)
    ├── README.md / README.ru.md   # product documentation
    ├── scripts/  hooks/  skills/  templates/  tests/  docs/
    └── plugin.json  hooks.json  gemini-extension.json  .claude-plugin/  .cursor-plugin/
```

## Working with the repository

- **Product work** (the attic framework): operate from `meta-pc-corp/` — product manual [`meta-pc-corp/AGENTS.md`](meta-pc-corp/AGENTS.md), test battery `python tests/run_parallel.py`, privacy gate `python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json`.
- **Workspace work** (wrapper layer, agent environment): operate from the repository root — inspect `python scripts/inspect_meta_project.py --harness auto --read-only --json`, knowledge slices in [`.agents/project_knowledge/`](.agents/project_knowledge/), governance passport [AGENTS.md](AGENTS.md).
- **Layer invariant:** wrapper tooling runs from the root, product tooling runs from `meta-pc-corp/`; never invoke one layer's tools from the other layer's directory.

## Installing the product plugin

The product plugin identity (`name: "meta-pc-corp"`) lives in `meta-pc-corp/`. Root marketplace manifests (`.claude-plugin/`, `.cursor-plugin/`) forward to `./meta-pc-corp`, so `claude plugin marketplace add vlv-code/meta-pc-corp` keeps working. Antigravity / Gemini / Codex / Copilot installations should point at the `meta-pc-corp/` subdirectory (manifests moved with the product).

## Documentation

- [English product documentation](meta-pc-corp/README.md) | [Русская документация продукта](meta-pc-corp/README.ru.md)
- Workspace governance: [AGENTS.md](AGENTS.md) | Design spec & plan: [`meta-pc-corp/docs/superpowers/`](meta-pc-corp/docs/superpowers/) | v1.1 backlog: [`meta-pc-corp/docs/review-backlog.md`](meta-pc-corp/docs/review-backlog.md)

---

*License: the wrapper layer is MIT-licensed meta-project (see root `LICENSE`); the product tree carries its own `meta-pc-corp/LICENSE`.*
