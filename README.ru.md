# meta-pc-corp (репозиторий)

<!-- META-PROJECT:ENTRY:BEGIN -->
[![Built with Meta-Project](https://img.shields.io/badge/Built%20with-Meta--Project-blueviolet)](https://github.com/vlv-code/meta-project)

Agent instructions: [AGENTS.md](AGENTS.md) | Policy: [.agents/project_knowledge/boundaries.md](.agents/project_knowledge/boundaries.md)
*To inspect, configure, or adapt your environment, run `python scripts/inspect_meta_project.py` or invoke the `init-meta-project` skill.*
<!-- META-PROJECT:ENTRY:END -->

Репозиторий построен как **двухслойное дерево**: фреймворк-обвязка [meta-project](https://github.com/vlv-code/meta-project) стоит в основе (каноничное развёртывание в корне репозитория) и управляет всем деревом, а **продукт meta-pc-corp** — фреймворк корпоративного «Чердака» (agent attic) для рабочих станций без внешних зависимостей — размещён как самодостаточный подпроект в [`meta-pc-corp/`](meta-pc-corp/).

```text
meta-pc-corp/                      # корень репозитория = обвязка meta-project (каноничный layout)
├── AGENTS.md                      # паспорт workspace (управляет всем деревом)
├── scripts/  hooks/  skills/  templates/   # runtime meta-project (verbatim, framework_version 1.0.0-beta.7)
├── .agents/                       # единственный workspace meta-project (реестр, срезы знаний, отчёты)
├── .claude-plugin/  .cursor-plugin/        # манифесты маркетплейса, перенаправляющие в ./meta-pc-corp
└── meta-pc-corp/                  # ПРОДУКТ — самодостаточный подпроект
    ├── AGENTS.md                  # ручка продукта (паспорт attic-фреймворка)
    ├── README.md / README.ru.md   # документация продукта
    ├── scripts/  hooks/  skills/  templates/  tests/  docs/
    └── plugin.json  hooks.json  gemini-extension.json  .claude-plugin/  .cursor-plugin/
```

## Работа с репозиторием

- **Работа с продуктом** (attic-фреймворк): из каталога `meta-pc-corp/` — ручка продукта [`meta-pc-corp/AGENTS.md`](meta-pc-corp/AGENTS.md), тестовый прогон `python tests/run_parallel.py`, privacy-гейт `python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json`.
- **Работа с workspace** (слой обвязки, агентная среда): из корня репозитория — инспекция `python scripts/inspect_meta_project.py --harness auto --read-only --json`, срезы знаний в [`.agents/project_knowledge/`](.agents/project_knowledge/), паспорт управления [AGENTS.md](AGENTS.md).
- **Инвариант слоёв:** инструменты обвязки запускаются из корня, инструменты продукта — из `meta-pc-corp/`; никогда не вызывайте инструменты одного слоя из каталога другого.

## Установка плагина продукта

Идентичность плагина продукта (`name: "meta-pc-corp"`) живёт в `meta-pc-corp/`. Корневые манифесты маркетплейса (`.claude-plugin/`, `.cursor-plugin/`) форвардят в `./meta-pc-corp`, поэтому `claude plugin marketplace add vlv-code/meta-pc-corp` продолжает работать. Установки Antigravity / Gemini / Codex / Copilot следует нацеливать на подкаталог `meta-pc-corp/` (манифесты переехали вместе с продуктом).

## Документация

- [Английская документация продукта](meta-pc-corp/README.md) | [Product documentation (English)](meta-pc-corp/README.md)
- Управление workspace: [AGENTS.md](AGENTS.md) | Спецификация и план: [`meta-pc-corp/docs/superpowers/`](meta-pc-corp/docs/superpowers/) | Бэклог v1.1: [`meta-pc-corp/docs/review-backlog.md`](meta-pc-corp/docs/review-backlog.md)

---

*Лицензия: слой обвязки — MIT-лицензия meta-project (корневой `LICENSE`); дерево продукта несёт собственный `meta-pc-corp/LICENSE`.*
