# Независимый аудит продукта `meta-pc-corp/` (2026-12-20)

- **Область:** исключительно продукт `meta-pc-corp/` (обвязка и рабочий процесс вне этого документа).
- **Базовый HEAD:** `2a6cfd6`; на момент аудита в рабочем дереве `meta-pc-corp/` находились незакоммиченные правки волны `B1/M1` (`scripts/record_exp.py`, `scripts/compact_memory.py`, `scripts/recall.py`, `templates/experience/*.md`, `skills/record-experience/SKILL.md`, `README.md`, `README.ru.md`, `tests/test_acceptance_e2e.py`, `tests/test_experience_and_triage.py`, `tests/test_recall.py`).
- **Режим:** строго read-only; исходный код, тесты, манифесты и шаблоны не изменялись.
- **Гигиена документа:** воспроизводящие литералы секретов, `PRIVATE_PII`, корпоративных IP/DNS/UNC и локальных путей намеренно описаны в обезличенной форме, чтобы файл проходил `portable-export` privacy-гейт.

## Базовые проверки (`проверено`)

| Проверка (из `meta-pc-corp/`) | Команда | Результат |
|---|---|---|
| Privacy walk (`portable-export`) | `python -B scripts/check_privacy.py --profile portable-export --audit-tree --root . --json` | `rc=0`, `CLEAN`, 92 файла, `BLOCK=0`, `REVIEW=0` |
| Privacy walk (`hive-push`) | `python -B scripts/check_privacy.py --profile hive-push --audit-tree --root . --json` | `rc=0`, `CLEAN`, 92 файла, `BLOCK=0`, `REVIEW=0` |
| Батарея тестов | `python -B tests/run_parallel.py` | `rc=0`, **12/12 модулей за 116.82s** |

*Обозначения доказательности:* `проверено` = воспроизведено командой/пробой во время аудита; `по коду` = подтверждено чтением указанных строк; `по документации` = сверено через веб-поиск по документации харнессов (без запуска живых CLI-клиентов).

---

## 1. CRITICAL (8 находок)

### C1. Inline-waiver подавляет `PRIVATE_PII` `BLOCK` до `INFO` (`проверено`)
- **Место:** [check_privacy.py](../scripts/check_privacy.py#L39-L43), [L185](../scripts/check_privacy.py#L185)
- **Дефект:** проверяется принадлежность категории к `SECRET_CATEGORIES`, а не к `REFUSE_CATEGORIES`. Строка с мобильным номером и inline-маркером waiver на `PRIVATE_PII` в `_scan_targets(..., profile="portable-export", ignore_waivers=False)` вернула `severity: "INFO", action: "WAIVED-INLINE", waived: True` (в `--export-verification` и `hive-push` блокируется за счёт `ignore_waivers=True`).
- **Фикс:** импортировать и использовать `REFUSE_CATEGORIES` вместо `SECRET_CATEGORIES` в `check_privacy.py`.

### C2. Инверсия приоритетов в `_privacy.py` глушит `PRIVATE_PII` и S1/S2 `CREDENTIAL` (`проверено`)
- **Место:** [_privacy.py](../scripts/_privacy.py#L123-L322), [L379-L387](../scripts/_privacy.py#L379-L387)
- **Дефект:** `PRIVATE_PII` и `.env`-семейства S1/S2 `CREDENTIAL` находятся в `_PATTERNS` *ниже* `INTERNAL_IP`, `INTERNAL_DNS`, `UNC_PATH`, `LOCAL_USER_PATH`, `DOMAIN_ACCOUNT`, `EMAIL`, `SESSION_ID`. Любое пересекающееся нерефузящее совпадение отбрасывает отказ.
- **Сценарии:** назначение secret-подобного имени на `<RFC1918-IP>` (проверено: в `corp-attic` возвращает `[]`, `redact()` выдаёт `<SERVER_01>` вместо `PrivacyRefusal`); аналогично перекрываются значения-UNC, значения-email, значения-session-id и строки `PRIVATE_PII`, пересекающиеся с user-home path, domain-account или internal DNS (`проверено` пробой).
- **Фикс:** сортировать кандидаты в `_resolve()` по `(category not in REFUSE_CATEGORIES, priority, -length, start)` либо поднять S1/S2 и `PRIVATE_PII` выше всех нерефузящих категорий.

### C3. Нарушена межпоточная взаимная блокировка в `attic_lock()` и опасный `release()` (`проверено`)
- **Место:** [_common.py](../scripts/_common.py#L242-L244), [L411-L463](../scripts/_common.py#L411-L463)
- **Дефект:** `_LOCK_DEPTH` индексируется только по нормализованному пути lock-файла (без `thread_id`). Второй поток в том же процессе входит в критическую секцию параллельно с первым без ожидания (`проверено`). Кроме того, `release()` не проверяет `self._held` и может уменьшить глубину / удалить чужой активный lock.
- **Фикс:** хранить `(owner_tid, depth)` + per-key `threading.Condition`/`Lock`; в `release()` выходить сразу при `not self._held`.

### C4. Произвольная перезапись Red-Zone файлов через неограниченный `tune_attic restore` (`проверено`)
- **Место:** [tune_attic.py](../scripts/tune_attic.py#L612-L719), [L798-L799](../scripts/tune_attic.py#L798-L799)
- **Дефект:** в отличие от `update_attic.py:637-642`, `restore_tune_plan` принимает manifest из любого каталога на диске (`snapshot_dir = Path(plan_path).resolve().parent`) и обходит `authorize_write`, `resolve_red_policy`, `sanitize_or_refuse`, `_validate_policy_content` и `--confirm-sha256`. Проба: поддельный manifest вне воркспейса перезаписал `AGENTS.md` при `Write Policy: deny`.
- **Фикс:** ограничить `snapshot_dir` строго под `.attic/reports/snapshots/`, проверять восстанавливаемые файлы (`_validate_policy_content`, privacy-гейт) и политику записи / целостность снепшота.

### C5. `[UNCOMMITTED B1/M1]` Path traversal, обход исключения `tasks/` и `TypeError` через `.attic/runtime/experience_ids.json` (`проверено`)
- **Место:** [recall.py](../scripts/recall.py#L470-L472), [L547-L550](../scripts/recall.py#L547-L550); [record_exp.py](../scripts/record_exp.py#L248-L255)
- **Дефект:** `.attic/runtime/` относится к Green Zone (свободная запись), а `_load_index` проверяет только `isinstance(entries, dict)`. `recall.py` передаёт значение прямо в `root_res / rel`. Пробы: запись с `../outside_secret.md` прочитала файл за пределами воркспейса (`проверено`); запись с `tasks/user.md` обошла исключение `tasks/` из `recall` (`проверено` пробой); не-строковое значение `123` даёт необработанный `TypeError` (`проверено` пробой).
- **Фикс:** фильтровать `str -> str` в `_load_index()`, нормализовать через `normalize_relpath()` и разрешать только `experience/{solutions,failures,observations}.md` и `archive/experience/{solutions,failures,observations}_*.md`.

### C6. Claude Code / ZCode `PreToolUse` возвращает `exit 2` с пустым `stderr` вместе со structured JSON (`по коду` / `по документации`)
- **Место:** [dispatch.py](../hooks/dispatch.py#L442-L452)
- **Дефект:** при `deny` возвращается `rc=2` + JSON `hookSpecificOutput.permissionDecision="deny"` и пустой `stderr`. По документации Claude Code (`code.claude.com`), `exit 2` берёт причину блокировки из `stderr` и игнорирует stdout JSON; structured `permissionDecision` требует `exit 0`.
- **Фикс:** возвращать `rc=0` для structured `hookSpecificOutput.permissionDecision` (либо дублировать `reason` в `stderr`).

### C7. `hooks.json` использует cwd-относительный `./hooks/dispatch.py` (`по коду`)
- **Место:** [hooks.json](../hooks.json#L6-L43)
- **Дефект:** при запуске хука с `cwd` целевого «Чердака» (где есть `.attic/scripts/`, но нет `./hooks/dispatch.py`) все хуки падают.
- **Фикс:** использовать переменную корня плагина (если поддерживается целевой версией Antigravity) либо явно задокументировать обязательность `hooks/install.py install` вместо статического `hooks.json`.

### C8. Примеры `tune_attic.py apply` пропускают обязательный `--confirm-sha256` и `--confirm-write` (`по коду`)
- **Место:** [skills/tune-attic/SKILL.md](../skills/tune-attic/SKILL.md#L21-L39), [templates/AGENTS.md](../templates/AGENTS.md#L18-L80), [README.md](../README.md#L82), [README.ru.md](../README.ru.md#L82) vs [tune_attic.py](../scripts/tune_attic.py#L744-L753)
- **Дефект:** `--confirm-sha256` объявлен `required=True`, но во всех 4 документах опущен; дословное выполнение примеров всегда падает с `rc=2`.

---

## 2. HIGH (28 находок)

### Приватность, доступ и экспорт
- **H1. Систематические пропуски `CREDENTIAL` / `PRIVATE_KEY`** (`проверено` для JSON; остальное пробами аудитора) — [_privacy.py](../scripts/_privacy.py#L124-L168), [L297-L321](../scripts/_privacy.py#L297-L321), [L369-L374](../scripts/_privacy.py#L369-L374):
  - JSON/dict-ключи в кавычках (требуется `[=:]` сразу без закрывающей кавычки перед `:`);
  - некавычечные чисто буквенные пароли;
  - значения с символами `@#%!?*$` до цифры/спецсимвола (класс захвата обрывается на них);
  - значения в кавычках, начинающиеся с пробела или содержащие пробел до 6-го символа;
  - значения в кавычках, заканчивающиеся на `__` (`dunder`-фильтр срабатывает и в кавычках);
  - lowercase S2-имена (отсутствует `re.IGNORECASE`);
  - 16-символьные `Basic`/`Bearer` с завершающим `=` (`\b` после `=` не совпадает);
  - URL userinfo с пустым именем пользователя;
  - PGP private-key block (не допускается суффикс `BLOCK`).
- **H2. Пропуски `PRIVATE_PII`** (`проверено` для номера со скобками; остальное пробами аудитора) — [_privacy.py](../scripts/_privacy.py#L259-L286):
  - мобильные номера со скобками вокруг кода оператора и с точками-разделителями (расходится с `templates/policies/privacy.md:30` «any separator style»);
  - адреса с заглавной буквой сокращения улицы, с многословным названием улицы или с корпусом/строением перед квартирой;
  - контекстные фразы проживания с заглавной буквы (нет `re.IGNORECASE`).
- **H3. Обход `allowed_endpoints` через userinfo в URL** (`проверено`) — [check_access.py](../scripts/check_access.py#L351-L356): URL с userinfo, где loopback-хост и порт стоят до `@` перед внешним хостом, даёт `decision: "allow"` на `corp-strict` (`fnmatchcase` вместо `urlsplit` с отклонением userinfo и сопоставлением `(scheme, hostname, port)`).
- **H4. Обходы shell-guard в `check_access.py`** (`проверено` пробами аудитора / `по коду`) — [check_access.py](../scripts/check_access.py#L113-L119), [L372-L482](../scripts/check_access.py#L372-L482), [L580-L683](../scripts/check_access.py#L580-L683), [L755-L817](../scripts/check_access.py#L755-L817):
  - обёртки и флаги: `command -p`, `command --`, `exec`, `sudo`, `env -S` с хвостовым аргументом, `bash -c`, `powershell -c`, `cmd /c`;
  - `git -c core.hooksPath=...`, `git -c alias.p=push`, `git config remote.origin.url ...`, уникальное сокращение `--no-ver`;
  - вложенные кавычки в `$(...)`, группировки `(git push)`, `{ git push; }`, `if true; then git push; fi`;
  - PowerShell-экранирование `\"` в пути с завершающим `\` перед `;`/`&&`, backtick-разрыв имени команды;
  - в режиме `allowlist`: push по имени remote без проверки URL и `-c url.*.insteadOf` / `remote.*.pushurl`;
  - дампы окружения через `builtin set`, `command env` (и по коду: `command printenv`, `env -i printenv`, `Get-Item/Get-Content env:*`, `os.getenv`, `/proc/self/environ`).
- **H5. `export_sanitized.py --out` не проверяет Write Policy и Boundaries** (`по коду`) — [export_sanitized.py](../scripts/export_sanitized.py#L280-L285), [L514-L523](../scripts/export_sanitized.py#L514-L523): запись внутрь `policies/` или поверх `AGENTS.md` с `--allow-overwrite` обходит `policies/work.md` и `boundaries.md`.
- **H6. Регистрозависимость `hive-push` исключений на Windows** (`проверено`) — [check_privacy.py](../scripts/check_privacy.py#L54-L69): `_is_push_excluded("Tasks/user.md") == False` (аналогично `INBOX/`, `Tools/Drafts/`, `Archive/Inbox/`, `Personalization/`).
- **H7. Молчаливый пропуск CP1251/UTF-16/stray-NUL файлов как `CLEAN` (`rc=0`)** (`проверено` пробами аудитора) — [check_privacy.py](../scripts/check_privacy.py#L72-L79), [L167-L169](../scripts/check_privacy.py#L167-L169): не-UTF-8 текст и файлы с одним NUL-байтом в первых 8192 байтах попадают в `skipped` даже под `--export-verification` и `hive-push`.
- **H8. Обходы `classify_bash_mutation()` под `Write Policy: deny`** (`проверено` для агрегации; остальное пробами аудитора) — [_workpolicy.py](../scripts/_workpolicy.py#L262-L350): агрегация целей между сегментами позволяет `echo hi > inbox/ok.md; git reset --hard` вернуть `(True, ['inbox/ok.md'])` (хук видит только Green-цель и разрешает). Также пропускаются `git -C ... commit`, `sudo -u root rm`, `rm.exe`, `>|`, PowerShell/Python мутаторы.

### Блокировки, состояние и жизненный цикл
- **H9. Гонки и deadlock в `AtticLock`** (`по коду`) — [_common.py](../scripts/_common.py#L343-L354), [L421-L437](../scripts/_common.py#L421-L437), [L464-L470](../scripts/_common.py#L464-L470): необработанный `UnicodeDecodeError` в `_inspect_lock_file` (клинит все CLI), ABA-гонка при удалении stale lock, окно corrupt-grace `0.12s`, проверка только `pid` без `host`/`token`.
- **H10. Потеря данных при сбое в `task_ledger.py:compact_book`** (`по коду`) — [task_ledger.py](../scripts/task_ledger.py#L455-L457): live-книга обрезается *до* создания/записи архива.
- **H11. `UnboundLocalError` в `task_ledger.py:_load_blocks` на нечитаемой/не-UTF-8 книге** (`по коду`) — [task_ledger.py](../scripts/task_ledger.py#L264-L267): `return text, ...` до присваивания `text`.
- **H12. Инъекция строк в `task_ledger.py`** (`по коду`) — [task_ledger.py](../scripts/task_ledger.py#L229-L231), [L324-L332](../scripts/task_ledger.py#L324-L332), [L357-L361](../scripts/task_ledger.py#L357-L361), [L394-L396](../scripts/task_ledger.py#L394-L396): не режется `\r` в `title`, `\r`/`\n`/`]` в `actor`, `\r`/`\n` в checkpoint/resolution, не валидируется `status`.
- **H13. `init_attic.py` без `attic_lock` и обход `Write Policy: deny` на `PARTIAL_CORRUPTED`/`FOREIGN_WORKSPACE`** (`по коду`) — [init_attic.py](../scripts/init_attic.py#L269-L592), [L646-L663](../scripts/init_attic.py#L646-L663).
- **H14. TOCTOU в `update_attic.py:apply_update`** (`по коду`) — [update_attic.py](../scripts/update_attic.py#L493-L532): `_plan_managed_diff` и `_verify_check_report` выполняются *до* захвата `attic_lock` и не перепроверяются внутри.
- **H15. Маскировка ошибок отката и неполная машина состояний журнала в `tune_attic.py` / `update_attic.py`** (`по коду`) — [tune_attic.py](../scripts/tune_attic.py#L550-L566), [L676-L710](../scripts/tune_attic.py#L676-L710); [update_attic.py](../scripts/update_attic.py#L567-L600), [L675-L690](../scripts/update_attic.py#L675-L690).
- **H16. Неатомарный `promote_draft` / `archive_item` в `curate_inbox.py`** (`по коду`) — [curate_inbox.py](../scripts/curate_inbox.py#L472-L477), [L538-L545](../scripts/curate_inbox.py#L538-L545) (нет отката при сбое на `catalog.md`/`card_path`/`unlink`).

### Незакоммиченная волна `B1/M1` (`record_exp.py`, `recall.py`, `compact_memory.py`)
- **H17. `[UNCOMMITTED]` `_migrate_main` всегда возвращает `rc=0` и JSON `"rc": 0` при `REFUSED_VALIDATION` / `REFUSED_READ`** (`проверено`) — [record_exp.py](../scripts/record_exp.py#L761-L768).
- **H18. `[UNCOMMITTED]` TOCTOU / потеря записей в `migrate_ids()` и разблокированный `_index_rebuild()`** (`по коду`) — [record_exp.py](../scripts/record_exp.py#L512-L676): чтение и планирование выполняются вне `attic_lock`, затем записывается устаревший снимок.
- **H19. `[UNCOMMITTED]` `migrate_ids(dry_run=True)` пишет `.attic/reports/migrate_ids_*.json` (Yellow Zone) под `Write Policy: deny` и перезаписывает отчёт в ту же секунду** (`проверено` пробой аудитора) — [record_exp.py](../scripts/record_exp.py#L693-L704).
- **H20. `[UNCOMMITTED]` `recall_workspace()` мутирует `experience_ids.json` без `attic_lock`** (`проверено` пробой аудитора) — [recall.py](../scripts/recall.py#L534), [L571-L577](../scripts/recall.py#L571-L577).
- **H21. `[UNCOMMITTED]` `record_exp.py` и `compact_memory.py` не игнорируют fenced code blocks** (`проверено` пробой аудитора) — [record_exp.py](../scripts/record_exp.py#L160-L204), [compact_memory.py](../scripts/compact_memory.py#L83-L108): fenced-пример с `SOL-9999` сдвигает серийник на `SOL-10000`, fenced 5-col пример мигрируется вместо реальной таблицы.
- **H22. `[UNCOMMITTED]` Разрежённые ID ложно помечаются `unresolved` (`1 <= serial <= total_rows`) и `legacy-mention` в live-книге глушит поиск архивного ID** (`проверено` пробой аудитора) — [record_exp.py](../scripts/record_exp.py#L465), [recall.py](../scripts/recall.py#L526-L528), [L695-L699](../scripts/recall.py#L695-L699).
- **H23. `[UNCOMMITTED]` Недостаточное тестовое покрытие `B1/M1`** (`по коду`): нет CLI-тестов на `record_exp.py migrate-ids`, `Write Policy: deny`, `REFUSED_READ`, многомесячный архив и конкурентный `record+compact` на 6-col книгах.

### Хуки, скиллы и документация
- **H24. Расхождения схем Cursor и Codex** (`по коду` / `по документации`):
  - Cursor ([dispatch.py](../hooks/dispatch.py#L476-L479), [L536-L537](../hooks/dispatch.py#L536-L537)): выдаёт `decision`/`additionalContext` вместо `permission`/`additional_context`.
  - Codex ([dispatch.py](../hooks/dispatch.py#L471-L474), [install.py](../hooks/install.py#L251)): `decision: "block"` + `rc=2` (пустой `stderr`; на Windows PowerShell 5.1 `exit 2` может переводиться в `exit 1`), а matcher `"Bash"` пропускает `shell`/`shell_command`/`exec_command`.
- **H25. `_extract_shell_command` игнорирует `list[str]` команды** (`по коду`) — [dispatch.py](../hooks/dispatch.py#L328-L333): `["bash", "-lc", "..."]` обходит shell-guard и Write-Policy классификатор.
- **H26. `push-to-hive-attic/SKILL.md` смешивает команды разных каталогов** (`по коду`) — [SKILL.md](../skills/push-to-hive-attic/SKILL.md#L22-L33): дословное исполнение падает и из `meta-pc-corp/`, и из развёрнутого чердака.
- **H27. 5 `SKILL.md` опускают `--confirm-write` под дефолтным `Write Policy: deny`** (`по коду`): `record-experience`, `curate-attic`, `harvest-artifact`, `triage-attic`, `update-attic`.
- **H28. `hooks/install.py verify` не проверяет реальный путь в конфиге и зашивает абсолютный путь** (`по коду`; также в [review-backlog-v1.3.md](review-backlog-v1.3.md) D4/O2) — [install.py](../hooks/install.py#L154), [L428-L438](../hooks/install.py#L428-L438), [L514-L519](../hooks/install.py#L514-L519).

---

## 3. MEDIUM (сгруппировано по областям)

1. **`export_sanitized.py` утечки путей в ошибках** (`по коду`/проба аудитора): `REFUSED_PATH` не вызывает `_scrub_root` (`L218, 424`); `_scrub_root` регистрозависим на Windows (`L548-565`); raw `rel` вместо `_response_alias(rel)` в error/binary ветках (`L240, 254, 443, 447, 453`); `main():653` не чистит чужой `--out` путь.
2. **`_privacy.py` пробелы регистра, `DOMAIN_ACCOUNT` (`n/r/t/u/x/_`) и `\b` после `_`** (`проверено` пробой аудитора): lowercase user-home paths, uppercase `.corp`/`.local` DNS, lowercase domain-account, аккаунты на `n/r/t/u/x/_`, IP/hostname/session-id после `_` (также протекает через `export_sanitized._response_alias`).
3. **`check_privacy.py` краевые случаи**: `splitlines()` vs `_line_column()` (`\x0c` переносит `PRIVACY-WAIVE` на следующую строку, `L172`); `--root <attic>/tasks` или внешний `--path` обходят `hive-push` exclusion (`L145-149, 326-360`); тихий пропуск `workspace/` на любой глубине в walk-mode (`L47, 135-142`).
4. **`check_boundaries.py`**: регистрозависимые glob'ы; inline triple-backtick оставляет `fence` открытым и молча откатывает `Red-Zone Policy: deny` к `ask` (`L24, 164-175`); `--diff` не режет ref на `-` (флаг-инъекция `git diff`, `L278-285, 403`).
5. **`record_exp.py` / `compact_memory.py` / `recall.py` (`[UNCOMMITTED]`)**: `_max_serial` молча глотает нечитаемые архивы (риск дублей ID, `record_exp.py:226-233`); `compact_memory._sync_index_after_rotation` без standalone-импорта и оставляет stale индекс при частичном сбое (`L46-63, 238-242`); битая 6-col строка откатывается к 5-col со сдвигом (`recall.py:363-383`); substring boost короткого ID внутри более длинного (`recall.py:593`); смешение 6-col и 5-col при дописывании в старый архив (`compact_memory.py:199-211`); stale индексный путь загрязняет `skipped_files` (`recall.py:474, 539-541`); межкнижный префикс в чужой книге не отклоняется (`recall.py:364-370`); `_iter_reference_files` пропускает `experience/tasks.md` и ссылки внутри своей книги (`record_exp.py:400-426`).
6. **Хрупкие операции ФС и валидации**:
   - необработанные исключения в `task_ledger.py:main()` / `pref_ledger.py:main()` (traceback вместо JSON `rc=2`);
   - 4 копии atomic write без `fsync`, без retry на Windows sharing violation и со сбросом прав в `0o600` (`_common.py`, `curate_inbox.py`, `tune_attic.py`, `update_attic.py`);
   - коллизия имён карточек инструментов (`.py`/`.sh` → один `<stem>.meta.json`), разрешены `--name *.meta.json` и reserved Windows names (`_toolcards.py:83-86`, `curate_inbox.py:305-319`);
   - path traversal из `tools/catalog.md` в `_toolcards.py:166-178` и `recall.py:189, 270` (нет `normalize_relpath`);
   - `init_attic.py`: битый `templates/` → `OK` / `rc=0` при `PARTIAL_CORRUPTED`; битый `attic.json` молча сбрасывается в `{}`; `--probe-host` добавляет `"generic"` к `harnesses` (также в D3/O1);
   - `update_attic.py`: `--check-report` с JSON `null` молча отключает проверку (`L505, 775-792`); двойное чтение исходников; lone-`\r` не нормализуется;
   - Windows case-sensitivity: `pref_ledger.py:147, 162, 246`, `tune_attic.py:413-420`;
   - безусловный `result.update(write_log)` на отказах в 5 скриптах (`curate_inbox`, `tune_attic`, `update_attic`, `triage_incident`, `record_exp migrate-ids`);
   - CLI-only Write Policy (прямые вызовы библиотек и `curate_inbox archive` / `triage_incident probe|record-evidence|close-probe` не проверяют `authorize_write`).
7. **Хуки, шаблоны и документация продукта**:
   - hardcoded `python` вместо `python3` на POSIX в `install.py:152` и статических `hooks.json`;
   - `DEDUP_ALL_HARNESSES` и `hooks/hooks.json` хардкодят `claude-code`, маскируя `zcode` (`install.py:47-54, 714`, в D4/O2);
   - matchers пропускают `NotebookEdit` (Claude/ZCode) и read-инструменты (все кроме Gemini/Copilot); `SessionStart` фактически advisory-only на всех 7 харнессах;
   - `_workpolicy.py:312-332` ложно блокирует `>` внутри кавычек и `cp` с чтением из Red Zone в Green Zone;
   - `templates/AGENTS.md:28-29, 75, 79`: пропущен префикс `.attic/`, неверная позиция `--personalization` в `pref_ledger.py`, забыт `hive-push`, неверное описание `curate_inbox promote`;
   - `templates/reports/*.json` разошлись с реально генерируемыми отчётами (`curate`, `tune`, `update`, `init`);
   - устаревший текст: `AGENTS.md:29-31` (нет v1.2/v1.3 бэклогов в карте), `templates/policies/access.md:32` (`lands in s6`), `templates/policies/privacy.md:7, 15-25` (нет `hive-push`), `templates/policies/work.md:20-33`, `hooks/README.md` (`Schema: PASS` при C6/H24), счётчик lock-покрытия (с `B1/M1` стало 3 низкоуровневых `attic_lock` / 20 точек входа вместо 19).
8. **Качество тестов**:
   - `EXPECTED_TEMPLATES` устарел (19 вместо 25 файлов) в `test_build_index.py:15-48` и `test_integrity.py:41-61`; `EXPECTED_ATTIC_SKILLS` в `test_build_index.py` содержит 10 вместо 11 (нет `push-to-hive-attic`);
   - `tests/run_parallel.py`: нет `timeout`, не передаёт `-B`, молча пропускает модуль с 0 тестами;
   - глобальная мутация `os.environ["ATTIC_ALLOW_WRITE"] = "1"` на импорте в 4 тестовых модулях (`unittest discover` в одном процессе потечёт);
   - слабые `assertIn` (маскируют переход 5→6 колонок) в `test_experience_and_triage.py:143-144, 342, 388`; нет теста O(1) «архив не читается при попадании в индекс» (`test_recall.py:863-911`); нет проверки `score < 10` (`test_recall.py:221-239`); слабые `mtime_ns ^ size` снепшоты в 3 тестах; тихий пропуск symlink-теста в `test_curate_tune_export_update.py:1187-1194`; `TestWritePolicyHooks` шлёт Claude-подобный payload в `antigravity`/`copilot`.

---

## 4. LOW (краткий реестр)

- **Скрипты:** 1-сек коллизии имён отчётов (`init_attic.py:558`, `record_exp.py:696`); indented строки обходят `_ID_LINE_RE` (`record_exp.py:58`); `pref_ledger.py` валидация дат и отсутствие byte-cap; `task_ledger.py:416` отрицательный/bool `keep`; единичный нечитаемый файл валит весь `build_index`/`recall` или обнуляет метрики `inspect_attic` при `rc=0`; `tune_attic.py` пропускает валидацию `policies/work.md`; `update_attic.py:688` `unlink()` на каталоге; `AtticLock` wall-clock NTP и утечка `fd` при ошибке до `os.fdopen`; ложный комментарий `"escape-aware"` у `_split_row_cells` в `record_exp.py`/`compact_memory.py` (реально обычный `split("|")`); `record_exp.py` plain-text вывод не печатает `id`; `compact_memory.py` `[pin]` матчится во всей строке.
- **Хуки и доки:** Gemini `BeforeTool` без `hookEventName`/`systemMessage` при `ask`; Copilot `preToolUse` `rc=2` + JSON; расхождение `--red-policy ask` в статических `hooks.json`; предсказуемый общий каталог `/tmp/meta-pc-corp-cb`; опечатка `адъюйдцирован` в `README.ru.md:29`; версии манифестов `1.0.0` vs волны `v1.2`/`v1.3`; устаревшие заголовки `review-backlog-v1.2.md:5` / `review-backlog.md:5` / `review-backlog-v1.3.md:85`; `review-backlog-v1.3.md:28` пишет `6×50 = 300/300`, а в `test_attic_lock.py:347-348` реально `6×4 = 24`.

---

## 5. Пересечения с уже открытым `review-backlog-v1.3.md`

- `check_privacy.py:326-328` (git tracked mode читает с диска, не из git-объектов) — C1/H1.
- `check_access.py:328-337` (`allowed_models: ["*"]` глушит `unknown_model_policy`) — B2/U2.
- `inspect_attic.py` (`HEALTHY_ACTIVE` без `.attic/scripts/` и `open_tasks` из `experience/tasks.md`) и `init_attic.py` (`--probe-host` добавляет `generic` / теряет заметки) — D3/O1.
- `hooks/install.py verify` (перемещённый конфиг, `claude-code` vs `zcode`) — D4/O2.
- Живые клиенты (`Live: PENDING` для всех 7 харнессов) — E2/D2.

---

## 6. Что проверено и держится крепко

- `normalize_relpath()` (`_common.py:21-30`): защита от `\x00`, `\`, symlink-выходов за `root`.
- `export_sanitized.py`: коллизия `out == in` (resolve + `samefile`), отказ на бинарниках, `SANITIZED_PENDING_REVIEW`, `sanitize_or_refuse` до `_truncate_text`, `_verify_post_redaction` с `BLOCK+REVIEW` без waivers.
- `update_attic.py`: точное совпадение `EXPECTED_MANAGED_SCRIPTS` (21) и `EXPECTED_MANAGED_SKILLS` (11) с диском, ограничение `snapshot_dir` в `restore_update` под `.attic/reports/update-snapshots/`.
- `hooks/dispatch.py`: дисциплина `redirect_stdout` (все `_emit_json` снаружи), `ATTIC_ALLOW_RED_ZONE=1` не обходит ни `Write Policy: deny`, ни shell-guards (`git push`/`--no-verify`).
- `push-to-hive-attic/SKILL.md`: не использует сырой `classify()`, нет захардкоженных URL, `push_policy` выключен по умолчанию.
- Упаковка продукта: 38/38 относительных markdown-ссылок живые; манифесты корректно неймспейсированы (`meta-pc-corp`); 11 навыков.
- Чистота тестов: ноль `skipTest`/`TODO`/`FIXME`, ноль записей в дерево репозитория (только в `TemporaryDirectory`).

---

## 7. Слепые зоны аудита

- Нет живых запусков ни одного из 7 агентных CLI-харнессов (`Live: PENDING`).
- Не тестировалось выполнение на Linux/macOS (проверялось только на Windows; POSIX-особенности выведены статически).
- Не запускались динамические race-репродукции (кроме одноразового теста межпоточного `_LOCK_DEPTH`), fault injection `os.replace` / Windows sharing violation и `git diff` с флаг-инъекцией в temp-репо.
- Токен-дамп пробы (`printenv`, `/proc/self/environ` и т.п.) не запускались в shell (проверены по коду `check_access.py:113-119, 580-633`).
- Исторические спеки `2026-12-17`/`2026-12-19` целиком не перепроверялись.
