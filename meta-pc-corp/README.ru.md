# meta-pc-corp

**Портативный корпоративный «Чердак» (agent attic)** для AI-агентов и CLI-помощников без внешних зависимостей.

`meta-pc-corp` превращает отдельную рабочую директорию на корпоративном ПК в структурированную книгу знаний, проверенных скриптов, опыта и регламентов, общую для **Claude Code, ZCode, Antigravity, Codex, Gemini CLI, Cursor и GitHub Copilot** — на чистом **Python 3.10+ stdlib**.

> English documentation: [README.md](README.md).

---

## Метафора книги

| Слой | Роль в книге | Расположение в рабочей директории |
|---|---|---|
| **Инструкция** | Руководство пользователя книги | Корневой `AGENTS.md` |
| **Страницы** | Корпоративные факты, утилиты, опыт, сценарии, сырые заметки, политики | `knowledge/`, `tools/`, `experience/`, `workflows/`, `inbox/`, `workspace/`, `archive/`, `policies/` |
| **Состояние и оглавление** | Живое оглавление, реестр, локальные копии скриптов и навыков, отчёты | Скрытая папка `.attic/` (`index.md`, `attic.json`, `scripts/`, `skills/`, `reports/`, `runtime/`) |

### Зоны доступа (`policies/boundaries.md`)
- **Green Zone** (свободная запись): `inbox/**`, `workspace/**`, `tools/drafts/**`, `.attic/index.md`, `.attic/runtime/**`
- **Yellow Zone** (запись по протоколу / через CLI): `knowledge/**`, `experience/**`, `tools/scripts/**`, `tools/utilities/**`, `tools/catalog.md`, `workflows/**`, `archive/**`, `.attic/attic.json`, `.attic/reports/**`
- **Red Zone** (требуется подтверждение оператора): `AGENTS.md`, `policies/**`, `.gitignore`, `.attic/scripts/**`, `.attic/skills/**`
- **Black Zone** (запрет по умолчанию): любые пути вне явного сопоставления

### Трёхпрофильная модель приватности
- **`corp-attic` (внутри чердака):** Жёстко блокирует секреты (`PRIVATE_KEY`, `CREDENTIAL`); разрешает корпоративные адреса и имена (`INTERNAL_IP`, `INTERNAL_DNS`, `UNC_PATH`, `HOSTNAME`); помечает `DOMAIN_ACCOUNT`, `EMAIL`, `SESSION_ID` на проверку (`REVIEW`).
- **`portable-export` (внешний экспорт и CI репозитория):** Блокирует секреты и редактирует/блокирует внутренние IP, внутренние DNS, UNC-пути, доменные учётные записи, локальные пути пользователей, email и идентификаторы сессий с обязательной повторной проверкой после редактирования (`scripts/export_sanitized.py`).
- **`hive-push` (отправка знаний отдела — ОПЦИОНАЛЬНО):** второй фильтр перед пушем в корпоративный git / hive чердак; **отключён по умолчанию** (`push_policy: disabled` в `policies/access.md`). Исключаемые области пуша (`tasks/`, `tools/drafts/`, `inbox/`, `archive/inbox/`, `personalization/`) никогда не покидают чердак — видимый отказ `REFUSED_PUSH_SCOPE` (перечисляет пути, не содержимое).
- **Граница детекции:** детектор `DOMAIN_ACCOUNT` использует форму исключения meta-project 1.0.1 (escape-последовательности после разделителя домена не считаются частью учётной записи); оставшийся документированный класс пропусков — escape-вид user-частей — адъюдицирован и зафиксирован в примечании о границе детекции.

### Детерминированный recall и конкурентная безопасность (v1.1)
- **`scripts/recall.py`** — детерминированный поиск предыдущего опыта по `tools/`, `knowledge/`, `experience/` (стабильные ID `SOL-NNNN` / `FAIL-NNNN` / `OBS-NNNN` — постоянные серийные номера книг, выдаваемые под блокировкой в момент создания, в отдельной ведущей колонке ID, переживающие ротацию и git-обмен нетронутыми; идентичность берётся только из ID-колонки; немигрированные легаси-книги помечаются и домигрировываются `record_exp.py migrate-ids`) и `workflows/`; четыре фиксированные секции (`RELEVANT TOOLS`, `RELEVANT KNOWLEDGE`, `KNOWN PITFALLS`, `PREVIOUS SOLUTIONS`); `--budget <chars>` и `--json`; в развёрнутом чердаке — `.attic/scripts/recall.py`.
- **`attic_lock()`** — все мутирующие точки входа CLI чердачного набора сериализованы кросс-процессной блокировкой (атомарный лок-файл `O_CREAT | O_EXCL`, PID + stale-TTL) для инициализированных чердаков; параллельные агенты не могут потерять read-modify-write обновления. По состоянию на v1.1: 13 точек входа в 7 скриптах-мутаторах; текущее состояние (v1.3): **19 точек входа в 9 скриптах с блокировкой** — `task_ledger.py` и `pref_ledger.py` присоединились в волне v1.2 (s3/s5); на `compact_memory.py` / `build_index.py` — две низкоуровневые критические секции `attic_lock`.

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

---

## Установка для всех 7 сред (и Base Fallback Mode)

Пакет использует изолированное пространство имён **`meta-pc-corp`** и не конфликтует с `meta-project`:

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

Подробности схем хуков, приоритет `Red-Zone Policy` и честные границы безопасности описаны в [hooks/README.md](hooks/README.md).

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

## Тестирование и проверка

```bash
# Аудит всего репозитория по строгому профилю portable-export
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json

# Проверка установленных hook-конфигураций в развёрнутом чердаке
python hooks/install.py verify --harness all --target <attic-dir> --json
```

> Набор тестов (12 модулей, параллельный runner `tests/run_parallel.py`) поставляется в репозитории разработки и намеренно исключён из публикуемого пакета.

## Лицензия

[MIT](LICENSE)
