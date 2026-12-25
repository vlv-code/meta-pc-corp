# meta-pc-corp

[English](README.md) | [Русский](README.ru.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)

**Портативный корпоративный «Чердак» (agent attic)** для AI-агентов и CLI-помощников без внешних зависимостей — постоянная книга операционного знания с гейтами приватности, общая для **Claude Code, ZCode, Antigravity, Codex, Gemini CLI, Cursor и GitHub Copilot** на чистом **Python 3.10+ stdlib**.

**Память, которая переживает чат.** Чердак превращает одну выделенную директорию на рабочей станции в постоянную книгу команды: правила, факты, проверенные инструменты и опыт. Любой агент — в новом чате, на новой машине или в команде — продолжает с места, где остановился предыдущий, по циклу `Orient → Recall → Reuse → Work → Capture`.

---

## Содержание

- [Установка](#установка)
- [Как устроен чердак](#как-устроен-чердак)
- [Быстрый старт](#быстрый-старт)
- [11 канонических навыков](#11-канонических-навыков)
- [Модель безопасности](#модель-безопасности)
- [Тестирование и проверка](#тестирование-и-проверка)
- [Документация](#документация)
- [Лицензия](#лицензия)

---

## Установка

Пакет использует изолированное пространство имён **`meta-pc-corp`** и не конфликтует с `meta-project`. Установите плагин для своей среды, затем подключите хуки в рабочую директорию чердака (опционально, рекомендуется):

| Среда | Манифесты пакета | Установка хуков |
|---|---|---|
| **Antigravity** | `plugin.json` + `hooks.json` (`meta-pc-corp-guard`) | `python hooks/install.py install --harness antigravity --target ~/corp-attic` (`.attic/hooks.json`) |
| **Claude Code** | `.claude-plugin/plugin.json` + `marketplace.json` + `hooks/hooks.json` | `python hooks/install.py install --harness claude-code --target ~/corp-attic` (`.claude/settings.json`) |
| **ZCode** | `.claude-plugin/plugin.json` + `hooks/hooks.json` | `python hooks/install.py install --harness zcode --target ~/corp-attic` (`.claude/settings.json`) |
| **Codex** | `skills/` + `hooks/dispatch.py` | `python hooks/install.py install --harness codex --target ~/corp-attic` (`.codex/hooks.json`) |
| **Gemini CLI** | `gemini-extension.json` | `python hooks/install.py install --harness gemini --target ~/corp-attic` (`.gemini/settings.json`) |
| **Cursor** | `.cursor-plugin/plugin.json` + `marketplace.json` | `python hooks/install.py install --harness cursor --target ~/corp-attic` (`.cursor/hooks.json`) |
| **GitHub Copilot** | `hooks/dispatch.py` | `python hooks/install.py install --harness copilot --target ~/corp-attic` (`.github/hooks/meta-pc-corp.json`) |
| **Любой CLI / локальная LLM (Base Fallback Mode)** | `AGENTS.md` + `.attic/scripts/` + `.attic/skills/` | Хуки не требуются; команды запускаются напрямую через `.attic/scripts/*.py` |

> Когда запускаются команды хуков: **после** инициализации чердака, для выбранной среды, и опционально. Установка хуков в целевую папку **до** инициализации приводит к штатному отказу `init_attic` (`REFUSED_NONEMPTY_TARGET`) — сначала инициализация.

Подробности схем хуков, приоритет `Red-Zone Policy` и честные границы безопасности описаны в [hooks/README.md](hooks/README.md).

---

## Как устроен чердак

```text
<attic-root>/
├── AGENTS.md                 # Мануал книги — North Stars и рабочий протокол
├── knowledge/  tools/  experience/  workflows/  inbox/   # Страницы: факты, рецепты, прошлые решения, сырые заметки
├── policies/                 # access.md · privacy.md · work.md — зоны, уровни приватности, Write Policy
├── tasks/  personalization/  # Реестр агентов · локальная идентичность (в gitignore, никогда не пушатся)
└── .attic/                   # Скрытое состояние: оглавление index.md, развёрнутые scripts/ + skills/, reports/
```

Три слоя, одна книга: **Инструкция** (мануал и политики), **Страницы** (накопленное корпоративное знание), **Состояние и оглавление** (индекс `.attic/` и развёрнутый runtime). Зоны доступа — Green (свободная запись), Yellow (запись по протоколу), Red (подтверждение оператора), Black (запрет по умолчанию) — и три профиля приватности (`corp-attic`, `portable-export` и ОПЦИОНАЛЬНЫЙ, отключённый по умолчанию `hive-push`) заданы развёрнутыми политиками; сводка — в разделе [Модель безопасности](#модель-безопасности).

---

## Быстрый старт

1. **Инициализируйте изолированный корпоративный чердак:**
   ```bash
   python scripts/init_attic.py --target ~/corp-attic --harness antigravity --probe-host
   ```
   Поддерживаемые значения `--harness`: `antigravity`, `claude-code`, `zcode`, `codex`, `gemini`, `cursor`, `copilot`, `generic`.

2. **Установите хуки в целевой чердак (опционально, рекомендуется):**
   ```bash
   python hooks/install.py install --harness all --red-policy ask --target ~/corp-attic
   python hooks/install.py verify --harness all --target ~/corp-attic --json
   ```

3. **Откройте директорию чердака в вашем агенте:**
   Агент сначала читает `AGENTS.md` и `.attic/index.md`, вспоминает предыдущий опыт через `.attic/scripts/recall.py` (цикл `Orient → Recall → Reuse → Work → Capture`), складывает черновые заметки в `inbox/` и `tools/drafts/`, а проверенные результаты фиксирует через `.attic/scripts/record_exp.py`.

4. **Короткий путь агента (установка плагина → сохранённое решение → recall в следующем чате):**
   ```bash
   # a) шаг 1 (или навык init-attic) разворачивает воркспейс и доставляет .attic/scripts/
   cd ~/corp-attic
   # b) зафиксируйте решённую проблему В ЭТОЙ СЕССИИ (явное разрешение Write-Policy)
   python .attic/scripts/record_exp.py --root . --kind solution --category "<cat>" --target "<target>" --summary "<problem>" --outcome "<verified fix>" --confirm-write --json
   # c) в СЛЕДУЮЩЕМ чате, тот же воркспейс — recall по ключевым словам или по постоянному ID
   python .attic/scripts/recall.py --root . --query "<problem keywords or SOL-0001>"
   ```

---

## 11 канонических навыков

| Навык | Зона ответственности |
|---|---|
| `init-attic` | Обследование директории (`inspect_attic.py`), недеструктивная инициализация (`init_attic.py`), read-only проба ОС |
| `scan-attic` | Read-only аудит целостности, покрытия границ (`--audit-tree`), приватности, `[STALE]`-рецептов, пересборка индекса |
| `curate-attic` | Разбор `inbox/` и `tools/drafts/`, fail-closed обновление `read_only: true` рецептов, компактификация, архивация |
| `tune-attic` | Анализ трения (`tune_attic.py analyze`) и пакетное применение/откат правок Red Zone (`apply --plan --confirm-sha256 <plan_sha256>`) |
| `harvest-artifact` | Параметризация черновиков, проверка синтаксиса и приватности, подтверждённый перенос в `tools/scripts/`, запись `workflows/` |
| `export-sanitized` | Безопасный экспорт одного файла или `context-pack` в профиле `portable-export` с пост-проверкой |
| `ground-attic` | Восстановление контекста после сжатия или смены модели (`AGENTS.md`, `.attic/index.md`, `check-tasks`) |
| `record-experience` | Атомарная запись решений, неудач и наблюдений через `record_exp.py` с проверкой приватности |
| `triage-attic` | Доказательная диагностика (`probe` → `record-evidence` → `promote` → `close-probe`) в `experience/tasks.md` |
| `update-attic` | Безопасное обновление `.attic/scripts/` и `.attic/skills/` из upstream `meta-pc-corp` с журналом отката |
| `push-to-hive-attic` | Оркестрация ОПЦИОНАЛЬНОГО пуша в корпоративный git / hive чердак по явной инструкции оператора на каждый пуш, с предпуш-гейтами (tracked sweep, battery, hive-push второй фильтр через CLI, push-gate) и честными отчётами |

---

## Модель безопасности

- **Детерминированный recall, сериализованная запись.** Прошлый опыт по `tools/`, `knowledge/`, `experience/` и `workflows/` с постоянными ID книги (`SOL-NNNN` / `FAIL-NNNN` / `OBS-NNNN`), точным поиском по ID и показом конфликтов; немигрированные легаси-книги помечаются для домиграции `migrate-ids`. Каждая мутирующая точка входа CLI работает под кросс-процессной блокировкой.
- **Fail-closed гейты.** Развёрнутая Write Policy проверяется до любой мутации (`--confirm-write` или точное значение `ATTIC_ALLOW_WRITE=1` — никогда неявно); конфликт политик означает отказ; безопасный экспорт проходит обязательную повторную проверку после редактирования.
- **Двухуровневая приватность.** Секреты в чердаке не живут; корпоративный BUSINESS-контекст — легитимное знание, приватные формы PRIVATE-уровня недопустимы; ОПЦИОНАЛЬный второй фильтр `hive-push` отключён по умолчанию. Каноническая модель — в развёрнутом наборе `policies/` и [hooks/README.md](hooks/README.md).
- **Честные границы.** Что shell-хуки могут и чего не могут обеспечить во всех средах — описано явно, а не предполагается: [hooks/README.md](hooks/README.md).

---

## Тестирование и проверка

```bash
# Гейт приватности продукта — из КОРНЯ ПРОДУКТА: строгий профиль
# portable-export, чистота всего репозитория
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json

# Проверка хуков — из КОРНЯ ПАКЕТА, --target указывает на чердак
# (в развёрнутом чердаке hooks/install.py нет)
python hooks/install.py verify --harness all --target <attic-dir> --json
```

> Набор тестов (12 модулей, параллельный runner `tests/run_parallel.py`) поставляется в репозитории разработки и намеренно исключён из публикуемого пакета.

---

## Документация

- [English version](README.md) — this guide in English
- [Мануал продукта (AGENTS.md)](AGENTS.md) — паспорт фреймворка: North Stars, карта репозитория, команды верификации
- [Хуки: схемы, приоритеты, честные границы](hooks/README.md)
- Живой сайт: [vlv-code.github.io/meta-pc-corp](https://vlv-code.github.io/meta-pc-corp/)

---

## Лицензия

[MIT](LICENSE)