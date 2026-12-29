# meta-pc-corp

[English](README.md) | [Русский](README.ru.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)

**Портативный корпоративный «Чердак» (agent attic)** для AI-агентов и CLI-помощников без внешних зависимостей — постоянная книга операционного знания с гейтами приватности, общая для **Claude Code, ZCode, Antigravity, Codex, Gemini CLI, Cursor, GitHub Copilot и OpenCode** на чистом **Python 3.10+ stdlib**.

> **Выбор действия (два раздельных шага):**
> - **Установить плагин** (рабочая папка не меняется, Чердак не создаётся) → инструкция в [INSTALL.md](INSTALL.md).
> - **Создать Чердак позже** в выбранной папке → вызвать `init-attic` внутри этой папки. Один установленный плагин обслуживает 0, 1 или несколько независимых Чердаков.
> - **Обновить плагин** и **выполнить `update-attic`** → два отдельных действия; обновление плагина не меняет существующие Чердаки.

**Память, которая переживает чат.** Чердак превращает одну выделенную директорию на рабочей станции в постоянную книгу команды: правила, факты, проверенные инструменты и опыт. Любой агент — в новом чате, на новой машине или в команде — продолжает с места, где остановился предыдущий, по циклу `Orient → Recall → Reuse → Work → Capture`.

---

## Содержание

- [Установка](#установка)
- [Как устроен чердак](#как-устроен-чердак)
- [Быстрый старт](#быстрый-старт)
- [12 канонических навыков](#12-канонических-навыков)
- [Модель безопасности](#модель-безопасности)
- [Тестирование и проверка](#тестирование-и-проверка)
- [Документация](#документация)
- [Лицензия](#лицензия)

---

## Установка

**Шаг 1 — Установить только плагин** (подробности по средам и OpenCode — в [INSTALL.md](INSTALL.md)):

> Установи плагин https://github.com/vlv-code/meta-pc-corp. Проверь зависимости и доступность init-attic.

Агент устанавливает пакет и 12 навыков и на этом останавливается — текущая рабочая папка остаётся неизменной.

**Шаг 2 — Развернуть Чердак позже** (в выбранной пустой папке, в новом или том же чате):

> Запусти init-attic в текущей папке. Согласуй настройки, разверни Чердак и проверь интеграцию с этой средой.

Пакет использует изолированное пространство имён **`meta-pc-corp`** и не конфликтует с `meta-project`. Команды хуков ниже запускаются **после** инициализации, только для **одной** выбранной среды (опционально):

| Среда | Манифесты пакета | Подключение хуков (после `init-attic`) |
|---|---|---|
| **Antigravity** | `plugin.json` + `hooks.json` (`meta-pc-corp-guard`) | `python <attic-dir>/.attic/hooks/install.py install --harness antigravity --target <attic-dir>` (`.attic/hooks.json`) |
| **Claude Code** | `.claude-plugin/plugin.json` + `marketplace.json` + `hooks/hooks.json` | `python <attic-dir>/.attic/hooks/install.py install --harness claude-code --target <attic-dir>` (`.claude/settings.json`) |
| **ZCode** | `.claude-plugin/plugin.json` + `hooks/hooks.json` | `python <attic-dir>/.attic/hooks/install.py install --harness zcode --target <attic-dir>` (`.claude/settings.json`) |
| **Codex** | `skills/` + `hooks/dispatch.py` | `python <attic-dir>/.attic/hooks/install.py install --harness codex --target <attic-dir>` (`.codex/hooks.json`) |
| **Gemini CLI** | `gemini-extension.json` | `python <attic-dir>/.attic/hooks/install.py install --harness gemini --target <attic-dir>` (`.gemini/settings.json`) |
| **Cursor** | `.cursor-plugin/plugin.json` + `marketplace.json` | `python <attic-dir>/.attic/hooks/install.py install --harness cursor --target <attic-dir>` (`.cursor/hooks.json`) |
| **GitHub Copilot** | `hooks/dispatch.py` | `python <attic-dir>/.attic/hooks/install.py install --harness copilot --target <attic-dir>` (`.github/hooks/meta-pc-corp.json`) |
| **OpenCode** | `adapters/opencode/` (`plugin.js` + `bridge.py`) | `python <attic-dir>/.attic/hooks/install.py install --harness opencode --target <attic-dir>` (`.opencode/plugins/meta-pc-corp.js`) |
| **Любой CLI / локальная LLM (Base Fallback Mode)** | `AGENTS.md` + `.attic/scripts/` + `.attic/skills/` | Хуки не требуются; команды запускаются напрямую через `.attic/scripts/*.py` |

> Когда запускаются команды хуков: **после** инициализации чердака, для одной выбранной среды и опционально (не `--harness all` по умолчанию). Установка хуков **до** инициализации приводит к штатному отказу `init_attic` (`REFUSED_NONEMPTY_TARGET`). До инициализации установщик находится в `<package-dir>/hooks/install.py`; после инициализации каждый Чердак несёт автономный `<attic-dir>/.attic/hooks/install.py`.

Подробности см. в [INSTALL.md](INSTALL.md) и [hooks/README.md](hooks/README.md).

---

## Как устроен чердак

```text
<attic-root>/
├── AGENTS.md                 # Мануал книги — North Stars и рабочий протокол
├── knowledge/  tools/  experience/  workflows/  inbox/   # Страницы: факты, рецепты, прошлые решения, сырые заметки
├── policies/                 # access.md · privacy.md · work.md — зоны, уровни приватности, Write Policy
├── tasks/  personalization/  # Реестр агентов · локальная идентичность (в gitignore, никогда не пушатся)
└── .attic/                   # Скрытое состояние: attic.json, manifest.json, index.md, scripts/, skills/, hooks/, adapters/, reports/, runtime/
```

Три слоя, одна книга: **Инструкция** (мануал и политики), **Страницы** (накопленное корпоративное знание), **Состояние и оглавление** (индекс `.attic/` и развёрнутый runtime). Зоны доступа — Green (свободная запись), Yellow (запись по протоколу), Red (подтверждение оператора), Black (запрет по умолчанию) — и три профиля приватности (`corp-attic`, `portable-export` и ОПЦИОНАЛЬНЫЙ, отключённый по умолчанию `hive-push`) заданы развёрнутыми политиками; сводка — в разделе [Модель безопасности](#модель-безопасности).

---

## Быстрый старт

1. **Проверьте установленный пакет (`<package-dir>`) — без изменений рабочих папок:**
   ```bash
   python "<package-dir>/scripts/check_package.py" --package "<package-dir>" --json
   ```

2. **Инициализируйте автономный чердак в выбранной пустой папке (`<attic-dir>`):**
   ```bash
   python "<package-dir>/scripts/init_attic.py" --target "<attic-dir>" --harness <harness> --current-model "<active-model>" --access-profile corp-strict --install-hooks --hooks-mode required --json
   ```
   Поддерживаемые `--harness`: `antigravity`, `claude-code`, `zcode`, `codex`, `gemini`, `cursor`, `copilot`, `opencode`, `generic`. Всегда передавайте `--current-model "<active-model>"` (и `--allow-model "<active-model>"` при согласовании корпоративной модели вне `local/*`), чтобы совместимость модели проверялась до записи файлов. Для обязательных хуков передавайте **оба** флага — `--install-hooks` и `--hooks-mode required` (для автономного CLI-режима без хуков опустите `--install-hooks` и оставьте `--hooks-mode optional`). В OpenCode загрузку плагина клиентом проверяйте отдельно через `opencode debug agents --standalone --log-level debug --print-logs` (или `hooks/install.py verify --harness opencode --probe-opencode-loader`). Режим обслуживания выбирается при инициализации: `--maintenance-mode manual` (по умолчанию — каждая запись ждёт разового согласия) или `--maintenance-mode automatic` (агент сам обрабатывает допустимые материалы в рамках делегированной задачи; узкая автоавторизация — см. «Модель безопасности»). Переключение — только через планы tune-attic; существующие книги никогда не перезаписываются при обновлении или повторной инициализации.

3. **Откройте `<attic-dir>` в агенте — запись и поиск в следующем чате:**
   ```bash
   cd "<attic-dir>"
   # зафиксировать проверенное решение (явное разрешение Write-Policy)
   python .attic/scripts/record_exp.py --root . --kind solution --category "<cat>" --target "<target>" --summary "<problem>" --outcome "<verified fix>" --confirm-write --json
   # в СЛЕДУЮЩЕМ чате в той же папке — recall по ключевым словам или постоянному ID
   python .attic/scripts/recall.py --root . --query "<problem keywords or SOL-0001>"
   ```

4. **Повседневные сценарии (повторный init, второй клиент, автономность, обновления, отключение):**
   - **Добавить второй клиент:** повторный `init_attic.py --target "<attic-dir>" --harness <second-harness> --confirm-write` регистрирует среду и сохраняет страницы, политики и установленную версию без необъявленного update.
   - **Автономная работа:** после инициализации `<attic-dir>` работает из локальных `.attic/scripts/`, `.attic/hooks/`, `.attic/adapters/` даже после удаления временного checkout.
   - **Двухуровневое обновление:** обновление пакета `<package-dir>` не меняет существующие Чердаки; обновление конкретного экземпляра запускайте скриптом `python "<package-dir>/scripts/update_attic.py"` из **нового проверенного пакета** (`check` → сохранить отчёт → `apply --check-report`, откат через `restore`; также обновляет установленную управляемую копию `.opencode/plugins/meta-pc-corp.js`). При переходе с `v1.3.1` отдельно проверьте `policy_notices` и допуск `opencode` в `policies/access.md` через `.attic/scripts/manage_policy.py`.
   - **Старые привязки хуков после переноса/обновления:** `python "<attic-dir>/.attic/hooks/install.py" migrate-hooks --target "<attic-dir>" --dry-run --json` показывает управляемые записи, требующие перевязки (по умолчанию — только отчёт, ничего не меняется). `--apply` (отдельное явное одобрение) перевязывает их к проверенному локальному runtime книги: оригиналы сохраняются в `.attic/runtime/` (исключены из Git и Hive), посторонние хуки, порядок, настройки, интерпретатор и red_policy сохраняются, затронутые конфиги восстанавливаются при ошибке, повторная миграция неизменённой установки даёт ноль записей. Отсутствующий runtime никогда не перевязывается — сначала предлагается штатное восстановление. Дублирование локальной и глобальной клиентских копий остаётся отдельным механизмом согласия `update_attic.py apply --migrate-adapters`.
   - **Отключить интеграцию без потери данных:** `python "<attic-dir>/.attic/hooks/install.py" uninstall --harness <harness> --target "<attic-dir>"` (и `uninstall-global --harness opencode` для глобального адаптера). Простое обсуждение или вопрос «почему» не запускают перенос, удаление или миграцию.

---

## 12 канонических навыков

| Навык | Зона ответственности |
|---|---|
| `init-attic` | Обследование директории (`inspect_attic.py`), недеструктивная инициализация (`init_attic.py`), read-only проба ОС |
| `scan-attic` | Read-only аудит целостности, покрытия границ (`--audit-tree`), приватности, `[STALE]`-рецептов, пересборка индекса |
| `import-attic` | Первичный импорт внешних папок: 6-классовая классификация корпоративного и личного, сохранение правил в `personalization/import-rules.md`, исключение кэшей/бэкапов/бинарников, пакетное обезличивание, единый `apply_changes.py` (`plan → apply → rollback`), проверка через `recall.py` |
| `curate-attic` | Разбор `inbox/` и `tools/drafts/`, авторизованное пополнение `knowledge/` через `apply_changes.py`, fail-closed обновление `read_only: true` рецептов, компактификация, архивация |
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
- **Fail-closed гейты и запрет обхода отказов.** Развёрнутая Write Policy проверяется до любой мутации (используйте разовый `--confirm-write`; не задавайте `ATTIC_ALLOW_WRITE=1` глобально в окружении клиента/сервера); конфликт политик означает отказ; безопасный экспорт проходит обязательную повторную проверку. Отказ политики является основанием для диагностики и обращения к оператору (инструменты диалога остаются доступны) — без поиска обходных каналов через другие инструменты, модели, MCP, субагентов или ручной `sed`. Управляйте `policies/access.md` через `.attic/scripts/manage_policy.py` (`show` / `plan` / `apply` / `rollback`), а установленные адаптеры проверяйте через `hooks/install.py detect`.
- **Режим обслуживания (manual | automatic).** Развёрнутый `policies/work.md` несёт директиву `Maintenance Mode:` — `manual` (по умолчанию: один консолидированный план, разовое согласие на запись) или `automatic` (агент самостоятельно обрабатывает РАЗРЕШЁННЫЕ материалы в рамках делегированной задачи: страницы знаний/процессов через движок планов, добавления опыта, обратимое архивирование с подтверждённым происхождением и целостностью содержимого — движок планов остаётся обязательным, а `--expect-hash` есть проверка целостности, но никогда не согласие). Смешанный план никогда не применяется автоматически целиком и не усекается; продвижение, правила доступа, доверие, удаления и публикация остаются отдельными решениями оператора в ОБЕИХ режимах. Отсутствующая директива означает manual; пустая/повторяющаяся/противоречивая/неизвестная директива БЛОКИРУЕТ автоматические полномочия (fail-closed — ошибка политики никогда не есть согласие); переключение — только через планы tune-attic, существующие книги никогда не перезаписываются при обновлении или повторной инициализации.
- **Двухуровневая приватность.** Секреты в чердаке не живут; корпоративный BUSINESS-контекст — легитимное знание, приватные формы PRIVATE-уровня недопустимы; ОПЦИОНАЛЬный второй фильтр `hive-push` отключён по умолчанию. Каноническая модель — в развёрнутом наборе `policies/` и [hooks/README.md](hooks/README.md).
- **Честные границы.** Что shell-хуки могут и чего не могут обеспечить во всех средах — описано явно, а не предполагается: [hooks/README.md](hooks/README.md).

---

## Пароль без ввода в чат

В Чердаке с зарегистрированным доверием можно запросить пароль через **системное окно**, даже если клиент чата не умеет запрашивать секреты. При первом запуске согласуйте с оператором конкретный инструмент и задачу. Имя профиля — нейтральная метка. Инициализация не запрашивает пароль.

```bash
python -I -B .attic/scripts/credentials.py doctor
python -I -B .attic/scripts/credentials.py request --profile windows-admin --tool audit.py
```

Проверка окна по желанию оператора — `python -I -B .attic/scripts/credentials.py test-input`. Введите только `attic-test` в самом окне. Статус `INPUT_VERIFIED` подтверждает обратную передачу строки. Данные не сохраняются.

Здесь `audit.py` — условный пример уже проверенного инструмента. Запрос запускает его один раз. Для повторяющейся задачи с отдельного согласия оператора можно сразу выбрать сохранение в системном хранилище Linux или Windows.

```bash
python -I -B .attic/scripts/credentials.py request --profile windows-admin --tool audit.py --remember --confirm-write
python -I -B .attic/scripts/credentials.py status --profile windows-admin
python -I -B .attic/scripts/credentials.py run --profile windows-admin
python -I -B .attic/scripts/credentials.py rotate --profile windows-admin --confirm-write
python -I -B .attic/scripts/credentials.py forget --profile windows-admin --confirm-write
```

- `doctor` показывает кандидатов без запроса доступа к связке ключей. Поле `dialog_candidates` перечисляет доступные варианты. Выбрать одно окно можно через `--dialog` для `test-input`, `request` и `rotate`. После отказа, отмены или ошибки повторного запроса через другой канал нет.
- **Linux.** Поддерживаются Pinentry, Zenity и KDialog. Для проверки конкретного окна используйте `test-input --dialog pinentry-qt` или `test-input --dialog zenity`. Для сохранения требуются `secret-tool` и служба Secret Service.
- **Windows.** В интерактивной сессии открывается [системное окно CredUI](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-creduipromptforcredentialsw). Введите значение в поле Password, имя приложения оставьте без изменений. По отдельному согласию [Диспетчер учётных данных](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-credwritew) сохраняет запись для текущего пользователя на этом компьютере с префиксом `meta-pc-corp:v1:`. Ограничение для сохранения — 2560 байт UTF-8.
- `--terminal` и `--dialog` взаимоисключающие. В консоли без GUI оператор может сам запустить `request` или `rotate` в своём терминале с `--terminal`. Скрытый ввод обязателен. На других ОС доступен разовый ввод через терминал. В случае отмены или отказа остановитесь.
- `status` проверяет локальную привязку и контрольную сумму. Состояние `BOUND` не гарантирует, что связка ключей разблокирована. `INCOMPLETE` после сбоя сохранения блокирует запуск до явного `rotate` или `forget`. Замена и удаление касаются только локального значения. Пароль на сервере они не меняют.
- В `tools/scripts/` требуются проверенный одиночный Python-файл и карточка `audit.meta.json` со статусом `verified`, безопасностью `read-only` и актуальным `sha256`. После изменения кода нужна новая проверка и отдельное согласие на `forget` и повторную привязку. Перед переносом или удалением Чердака выполните `forget`. Локальная привязка вне книги учитывает путь, время создания, регистрацию доверия и профиль.
- Инструмент получает байты UTF-8 из `sys.stdin.buffer.read()` до EOF. Запуск из временного каталога в режиме `-I -S -B`, только стандартная библиотека, без параметров и наследования окружения агента. Вывод инструмента отбрасывается. Коды 0, 10, 11, 12 означают успех, нет данных, недоступность и отказ соответственно. Остальные ненулевые коды дают `TOOL_FAILED`. Лимит выполнения 90 секунд. Если `stored=true`, привязка уже сохранена даже при ошибке инструмента.
- Проверяйте получателя и назначение до передачи пароля. Инструмент видит открытое значение и работает с правами пользователя. Контрольная сумма фиксирует проверенную версию. Она не изолирует вредоносный код, другие программы пользователя или дампы памяти. Не передавайте секрет через чат, командную строку, файл, общий экспорт переменных или отчёт.

## Тестирование и проверка

```bash
# Гейт приватности продукта — из КОРНЯ ПРОДУКТА: строгий профиль
# portable-export, чистота всего репозитория
python scripts/check_privacy.py --profile portable-export --audit-tree --root . --json

# Проверка установленного пакета — из <package-dir> (только чтение)
python scripts/check_package.py --package . --json

# Проверка хуков — из <attic-dir> (автономный локальный runtime) или <package-dir>
python .attic/hooks/install.py verify --harness <harness> --target . --json
```

> Набор тестов поставляется в репозитории разработки и намеренно исключён из публикуемого пакета.

---

## Документация

- [Инструкция по установке (INSTALL.md)](INSTALL.md) — раздельная установка плагина и `init-attic`, среды, двухуровневые обновления
- [English version](README.md) — this guide in English
- [Мануал продукта (AGENTS.md)](AGENTS.md) — паспорт фреймворка: North Stars, карта репозитория, команды верификации
- [Хуки: схемы, приоритеты, честные границы](hooks/README.md) — матрица совместимости по средам с честной колонкой Live: статус поддержки и верификации каждого клиента (непроверенные остаются PENDING с причиной; ячейка меняется ТОЛЬКО реальным живым прогоном, никогда статическим аудитом)
- [Адаптер OpenCode](adapters/opencode/README.md)
- Живой сайт: [vlv-code.github.io/meta-pc-corp](https://vlv-code.github.io/meta-pc-corp/)

---

## Лицензия

[MIT](LICENSE)