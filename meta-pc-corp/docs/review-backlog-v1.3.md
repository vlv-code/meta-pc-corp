# Review Backlog v1.3 — «Чердак» по итогам внешнего аудита (база `778121d`)

**Источник:** внешний аудиторский handoff-комплект `meta-pc-corp-handoff-778121d/` (HANDOFF.ru.md + review_checks.py + check_update_source.py + evidence/), база — коммит `778121d` (продукт `24f44cb`).
**Дата:** 2026-12-19. **Операторское слово:** «делай» (запуск Волны A). **Диспетчер:** `meta-pc-corp::zcode::zc-main::agent-intake-dispatcher`.
**Статус верификации диспетчером:** оба скрипта аудитора запущены на нашем дереве — результаты совпали с отчётом дословно (`check_update_source.py`: product PASS / checkout FAIL added=41 changed=6 / foreign FAIL added=1 changed=1, rc=1; `review_checks.py`: 4 PASS / 13 FAIL, включая подтесты = 15 неуспешных проверок). Находки не противоречат действующим гейтам — это дыры покрытия их классами поведения.

## Статус Волны A — ЗАВЕРШЕНА (2026-12-20)

| Предмет | Статус | Верификация | Коммит |
|---|---|---|---|
| A1 · U1 (идентичность источника обновления) | ✅ DONE | dev GREEN + cross-check + guardian PASS (h-3e5f4c25d9a1; BASE-контроль воспроизвёл 41/6; harness аудитора 3/3) | C19a `6c3b438` (+ C19b `6e98a23`, `e77ebd0`) |
| A2 · E1 (защита экспорта) | ✅ DONE | dev GREEN + cross-check (CLI-проб 4/4) + guardian PASS (h-a046ff4be1cc; BASE-контроль: оба сценария) | C20a `8253baf` (+ C20b `ca1b70d`, `f07673b`) |
| A3 · D2 (docs sync) | ✅ DONE | dev GREEN + cross-check (ENTRY 480==480, residue 0) + guardian PASS (h-34e33d866d77; JC5 premises true) | C21a `2a71289` + C21b `329552c` (+ C21c `52172f6`, `51aa4e0`) |
| A4 · close-строки v1.2 | ✅ DONE | по Riding-паттерну | поедут C19b/C20b |

Финальные гейты волны: tracked CLEAN **216** / product CLEAN **92** (EXACT); батарея 12/12 тройным прогоном (154–165s); HEAD волны `51aa4e0`. Первый кандидат Волны B (из INFO-1 вердикта D2): пересчёт lock-coverage — «13 mutating entry points / 7 scripts» (v1.1 текст) → **9 lock-engaging mutator scripts** (добавились `task_ledger`, `pref_ledger`; `compact_memory`/`build_index` лосят через низкий `attic_lock`) — синхронизировать weak_spots L11 + README-фразы в окне knowledge-sync.

## Сквозные правила (для всех пунктов)

- TDD-first: тест RED до кода; аудиторские сценарии переносятся в штатные тесты (батарея остаётся 12 модулей — новые модули не создавать, счётчик закреплён в доках).
- Цикл на предмет: dev → кросс-чек диспетчера → guardian (strict_independent) → steward (коммит-хоп по слову оператора). Коммиты — только явным словом; push — никогда без отдельного слова.
- Гейты после каждого предмета: product gate (walk) + tracked sweep; счётчики зафиксированы в пакетах.
- Red-Zone касания (пины `*integrity*`/`*contract*` тестов, манифесты дистрибуции, `templates/policies/**`) — только отдельной санкцией оператора.
- Fixture-литералы приватных тестов — split-concatenation (дисциплина гейта).

## Список «не сломать» (регрессионный базис, подтверждён аудитором)

Батарея 648 теста / 12 модулей (финальный tally 2026-12-22 — post-Phase-2 battery 12/12 @162.86s + loader re-tally); конкурентная запись 6×4 = 24/24; e2e-переиспользование (`test_acceptance_e2e.py`); `tune --confirm-sha256` + Red-policy gate; privacy CLEAN (96 walk / 221 tracked на базе 2026-12-22).

---

## Волна A — «Безопасность и источник» (P0, решений не требует)

### A1 · U1 — обновлятор принимает обвязку и посторонний пакет

**Факт (воспроизведён).** `_collect_managed_sources` (`scripts/update_attic.py:96+`) фильтрует только форму ЦЕЛЕВЫХ путей; идентичность источника не проверяется: корень репозитория → UPDATE_AVAILABLE added=41 changed=6 (обвязка замещает `_common.py`, `_privacy.py`, `check_boundaries.py`, `check_privacy.py`, `compact_memory.py`, `triage_incident.py`; навыки 11→23; сломанная копия может не запустить собственный откат); синтетический чужой проект → added=1 changed=1 (принимается).

**Лечение (паттерн meta-project `scripts/update_meta_project.py`, docstring L12–73 — «там это реально работает»):**
1. Единая функция разрешения источника для `check` и `apply`: доказательство пакетной идентичности (`plugin.json` с `"name": "meta-pc-corp"` в корне источника); в чистом клоне — единственный валидный вложенный пакет `meta-pc-corp/` с явным показом пути; неоднозначность/чужой пакет → отказ с объяснением, НОЛЬ изменений в WS включая журнал. Старые корневые манифесты того же имени — недостаточно (приёмка аудитора).
2. Ожидаемый состав управляемых файлов фиксируется до создания журнала и первой записи.
3. `apply` перепроверяет `expected_before`-хэши целей: подмена версии/состава между check и apply → отказ с нулём записей.
4. `skills/update-attic/SKILL.md`: корень установленного продукта + явные пути команд.
5. Сохранить: write-policy соответствие (`authorize_write` не меняется; разрешение источника — до журнала), journaled restore, read-only семантику `check`.

**Приёмка (адаптировано из отчёта):**
- [ ] Четыре источника проверены: самостоятельный пакет; корень чистого клона; корень со старым одноимённым пакетом; чужой проект. Безопасный отказ — ноль изменений в WS, включая журнал.
- [ ] Проверка и применение выбирают один источник; модули/навыки Meta-Project не появляются в WS; смена содержимого после проверки замечается.
- [ ] После обновления работают `inspect`, `recall`, следующий `update check`; в отдельной копии проверен откат из заведомо исправного внешнего пакета, включая удаление добавленных чужих файлов без потери пользовательских страниц.
- [ ] Сценарии `check_update_source.py` перенесены в штатные тесты (RED на checkout/foreign до фикса).

### A2 · E1 — экспорт затирает оригинал и течёт в метаданных

**Факт (воспроизведён).** `export_artifact` (L121–196): при `out_path` == исходная страница — `EXPORTED` и перезапись оригинала очищенным текстом (сравнения выхода со входом нет, L185–186). Синтетический адрес в ИМЕНИ файла сохраняется в полях `source`/`sources` обоих JSON-ответов при очищенном теле (тест «Marker retained in metadata» ×2). `REFUSED_BINARY` для NUL подтверждён (прежнее замечание закрыто).

**Лечение (направление согласовано оператором — «думаю, да, норм будет»):**
1. Перед записью сравнение выхода со ВСЕМИ входами `artifact` и `context-pack` (эквивалентные пути, симлинки) → при совпадении отказ без изменения исходников; перезапись уже существующего стороннего файла — только явным решением.
2. Санитизация итогового содержимого: имена источников, выходной путь, метаданные, сообщения об ошибках; вне рабочей папки — безопасные псевдонимы с единым соответствием внутри пакета.
3. Сохранить: финальную проверку остаточных BLOCK/REVIEW, отказ при секретах и PRIVATE_PII, игнорирование локальных исключений при внешней проверке, обязательную проверку человеком; при отказе — никаких промежуточных результатов.

**Приёмка:** `test_export_preserves_original_page` + `test_exports_remove_personal_identifiers_from_reports` (artifact/context) зелёные как штатные тесты; сценарий перезаписи стороннего файла — явное решение.

### A3 · D2 (документационная часть) — расхождение доков и пакета

**Факт (подтверждён).** `README.ru.md`: L25 «Двухпрофильная модель приватности» (профилей три), L95 «10 тестовых модулей» (их 12); EN README актуален. Манифесты `1.0.0` vs внутренняя волна v1.2; `meta-pc-corp/AGENTS.md` продолжает планировать реализованное (строгие профили, карточки, подтверждение плана Tune, synthetic-сценарий передачи); корневой README первым делом предлагает `init-meta-project` (обслуживание обвязки) вместо установки «Чердака».

**Лечение:** синхронизация формулировок (count-sync дисциплина s6); из продукта убрать планирование реализованного; корневой README — primero установка «Чердака», обслуживание обвязки в dev-инструкции. Матрица совместимости и Live-ячейки — в E-волне (E2).

### A4 · хоз — close-строки v1.2

Close-строки ledger (tasks.md) + профиль dispatcher'а после Assignment 2 — первым же team-state-хопом Волны A.

**Выход волны:** предметные коммит-хопы C19+ по словам оператора; 13 аудиторских RED-сценариев перенесены в штатные тесты (чинится — greenятся, остальное — RED-пины с пометкой пункта backlog).

---

## Волна B — «Идентичность памяти» (P0 до ротации/экспорта и до Hive)

### B0 · micro-hop — пересчёт lock-coverage + knowledge-sync (ПЕРВЫЙ, GO 2026-12-20)

**Основание:** вердикт D2 INFO-1 (guardian): текст v1.1 «13 mutating entry points / 7 mutator scripts» (weak_spots L11 + README-секции) устарел — сегодня **9 lock-engaging mutator-скриптов** (`task_ledger` s3 + `pref_ledger` s5 присоединились; `compact_memory`/`build_index` по-прежнему лосят через низкий `attic_lock` L120/L423).
**Лечение:** evidence-based пересчёт (самостоятельная инвентаризация mutator-входов + механизмов блокировки), синхронизация weak_spots L11 + фразы покрытия в README/README.ru v1.1-секций (с сохранением исторической рам «на момент v1.1 — N; актуально v1.3 — M»). Docs/knowledge only — ноль правок кода/тестов/манифестов.

### B1 · M1 — позиционные ID меняют смысл после ротации (размер L) — ✅ SHIPPED (adjudicated P1, packet h-c39697782b00: постоянные per-book серийники, выдаваемые при создании под блокировкой; композитные ID `CODE-TYPE-NNNN`; evidence: комментарий B1/M1 в `record_exp.py` + stable-ID пины)

**Факт (воспроизведён).** Записи `experience/*.md` пишутся БЕЗ поля ID (`record_exp.py`); `recall.py:338–350` берёт первую ID-подобную строку из ЛЮБОЙ ячейки (упоминание «SOL-001» в тексте ошибки делает её SOL-001) или вычисляет номер по позиции (`f"{prefix}-{position:03d}"`). После `compact_memory --apply` (31 запись, пороги 30/15): case001/SOL-001 → архив; case017 (SOL-017) → становится SOL-001; case031 → SOL-015. Ссылки молча меняют смысл; в Hive — минное поле.

**Лечение:** постоянный ID под блокировкой в момент создания, в отдельном поле строки; сохранение при переносе/редактировании/ротации/обмене; явный поиск по ID в активных данных И архиве (без чтения всего архива на запрос); миграция: архив, конфликтующие старые номера, ссылки в других документах; неоднозначность → варианты/предупреждение (авто-переприсваивание опасно). Связка с H2: `A7F3-SOL-0042` = код инстанции + тип + постоянный серийник.

**Приёмка:** ротация 31/30/15 + две повторные ротации + параллельная запись + архивирование + переупорядочивание + реимпорт; ID выживает после git-обмена; упоминание решения в описании ошибки не меняет её тип/идентичность; сбой миграции оставляет путь восстановления. Тест-затравки: `test_visible_ids_survive_default_compaction`, `test_reference_in_failure_is_not_its_identity`.

### B2 · U2 — обновление кода скрывает отставание структуры (размер M–L)

**Факт (аудитор, таблица U2).** После обновления старого WS через `update_attic`: нет `policies/work.md`/`privacy.md`, нет книг задач/предпочтений, `record_exp` вместо `REFUSED_WRITE_POLICY` → `OK`, неизвестная модель `deny` → `allow` при `allowed_models: ["*"]` + `unknown_model_policy: warn` (воспроизведено: «allow» != «warn» — wildcard глотает явную политику), нет git-исключений для `tasks/`/`personalization/`; повторный `init` добавил страницы, но сохранил старые AGENTS.md/.gitignore/политику доступа.

**Лечение:** check/inspect отдельно показывают состояние кода / схемы / обязательных файлов / отклонений политик; превью плана миграции + повторный запуск + откат; различение «старая установка без политик» vs «сознательное отключение» (неоднозначность → разница + решение владельцу); политика неизвестной модели — ДО сравнения с `*` (сочетания warn/deny/модель/клиент; какие клиенты реально передают endpoint — проверить); изменения пользовательского руководства/правил/git-исключений видны до применения; разграничения Write Policy сохранены. **Сюда же — INFO-1** (flag_name hygiene `_workpolicy` — первое касание).

**Точки входа:** `scripts/update_attic.py`, `inspect_attic.py:180–209`, `init_attic.py:394–417`, `_workpolicy.py:175–186`, `check_access.py:323–345`, `hooks/dispatch.py`. Тест-затравка: `test_explicit_unknown_policy_with_legacy_wildcard`.

---

## Решения владельца (блокируют C/E-волны, не A/B)

> **СТАТУС 2026-12-20 (операторские слова):** (1) **D1/H2/H1 — РЕШЕНЫ: зеркалить паттерны репозитория meta-project** («да, аналогично реплизации в репо meta-project») — D1: ветки dev/main + CI sync-dist-публикация PRODUCT из зафиксированной ревизии (паттерн `meta-project/.github/workflows/sync-dist.yml` + `scripts/sync_dist_branch.py`); H2: коды инстанций по образцу actor_id (`<project>::<harness>::<installation>::<role>` — принцип квалифицированной идентичности), схема полей — обсуждение в C2-волне с этой рамой; H1: привязка вердикта к ревизиям по паттерну движка meta-project (sealed hash + ref-pin + expected_before/STALE_INPUT гейты). Исполнение — в C/E-волнах. (2) **Волна B — GO** («го», 2026-12-20): B0 micro-hop → B1 M1 → B2 U2. (3) **Library-enforcement — остаётся OPEN** (напоминание выдано 2026-12-20; решение не принято — не трогать).

> **СТАТУС 2026-12-23 (операторские слова):** (3)/4. **Library-enforcement — РЕШЕНО: «делай» по опции (a)** — расширение library-side enforcement (JC-5-shape директивные гейты per mutator, probe-first); предупреждение «не трогать» SUPERSEDED, пункт перешёл OPEN → IN EXECUTION. Исполнение — волна A16 (кикофф `h-6c7833a566d6`, inventory-вердикт `h-9b1d38ee27f6`, санкция `h-7304c7f1c362`): probe-first инвентарь 10 поверхностей (bare-библиотечные вызовы под deny-деплоем на реальных шаблонных фикстурах) → **5 фиксов LAND** (triage-трио open/record/close; curate archive_item; update_attic restore_update + migrate_restore; export_sanitized in-ws out_path класс — условный гейт, внешние пути остаются конвенцией; tune_attic apply_tune_plan — санкционированный pin edit #4, s2 confirm-hash привязка не тронута) + **9 COVERED подтверждены** (record-not-fixed с доказательствами — C3(b)-прецедент) + **конвенционные/by-design записи** (build_index = производный артефакт — 12 внутренних вызывающих, locality; init re-init = документированный write_confirm=None контракт v1.3 U2 JC3; export внешние out_path = sound-конвенция; task_ledger agent-book = pre-sanctioned by design). Класс директивных гейтов записан как IN-EXECUTION-complete по этой волне; гейт-базайн (walk 96/0 · tracked 222 sole af19fb81) держался EXACT на всех 5 пунктах.

1. **D1 — канал публикации.** Рекомендация (зеркало meta-project: ветки dev+main + CI `sync-dist.yml`/`sync_dist_branch.py`): разработка в текущем репо (история закрыта — профили/промпты/задачи/наблюдения/отчёты в корневом `.agents/`, 50 файлов), публикация PRODUCT в корень дистрибутива из зафиксированной ревизии: отдельный чистый публичный репо ИЛИ dist-ветка. НЕ ветка/тег из dev-истории (dev-ветка в публичном репо видна всем; тег на dev-коммите утаскивает историю). Подвопрос: планы/бэклоги/тесты в пользовательском пакете — вкл/выкл (при выключении — тесты в CI на том же составе). Факты аудитора: установка Antigravity 1.6.0/Codex 0.179.0 из чистого корня работает (продукт, 11 навыков, 91 файл побайтово); `git archive <rev>:meta-pc-corp` даёт ровно продукт; архив всего дерева с общей папкой — отклонён валидатором как один плагин. — **ЗАКРЫТО де-факто (СТАТУС 2026-12-23, A17):** публичный репозиторий + dist-механика операционны; три релиза (A14/A15/A16); последний `91959a2` @ pin `1f340c0`, digest `64df2a32…3dfd6` re-match EXACT first-try.
2. **H2 — схема кодов инстанций.** Формат/длина кода (образец actor_id), имена полей, локальное хранение активной идентичности (предложение: personalization/, исключено из обмена), клон никогда не выпускает чужие ID, реестр ≠ идентичность ≠ полномочия, миграция реестра при локально настроенном AGENTS.md, старые записи → «происхождение неизвестно». Набросок аудитора (id/created_by/created_at/updated_by/updated_at/last_verified/ttl_days/subject/derived_from) — отправная точка. — **RULED 2026-12-23 (A18/T2; дизайн-пакет `h-aacbd93a3493`; оператор «делай» по рекомендации)**: identity-поверхность ЧАСТИЧНО ЛАНДНУТА (A7-эра: `personalization/identity.md` LOCAL-ONLY страница + 4-hex bounded деривация + traveling-штампы `CODE-TYPE-NNNN` с collision-alarms при issuance; клоны никогда не выпускают чужие ID by construction — `personalization/` gitignored + push-excluded). Rulings: **(1a)** KEEP 4-hex traveling label + DOCUMENT конвенцию actor_id-shaped identity-литерала (ruling-рама удовлетворена конвенцией — литерал МОЖЕТ быть квалифицированной строкой `<project>::<harness>::<installation>::<role>`-класса; zero code change); **(2b)** ЛОКАЛЬНЫЙ опциональный registry в `personalization/` — условно, при реальной потребности cross-instance merge (F3-уважающий; никогда не обменивается); **(3c)** DEFER полного merge-reconciliation инструмента (M–L) до настоящего Hive-обмена — collision-alarms + weak_spots-запись делают границу честной meanwhile; **(4a)** legacy provenance = status quo (пустые ячейки + `migrate_recommended` advisory; sentinel-опции — на время migrate-ids). Coupling RAZREШЁН: freshness-словарь (`real_state`/`freshness`) уже существует (H4-B/H5-B волны; A17-верифицирован) — H2 field-решения КОНСУМИРУЮТ его, параллельного словаря нет.
3. **H1 — политика remote/вердиктов.** Вердикт привязан к паре (адресат, source-rev → target-rev), пересчёт при изменении; правила для сообщений коммитов/бинарных/ошибок чтения; «неизвестный состав → не разрешать». — **LANDED + RULED 2026-12-23 (A18/T1; дизайн-пакет `h-35cbafbf69aa`)**: push-verdict-лейн УЖЕ ЛАНДНУТ (коммит `25399ad` + hardening `5383134`/`3626e28`/`6056a06` + C26-сет `8a826ac`/`56744fb`/`2dcaed0`/`828075f`; sealed-verdict контракт G1–G5/R4–R8 @ `check_privacy.py` L240–278; `TestPushVerdictLane` L1552+; ВСЕ ЧЕТЫРЕ auditor-факта §C1 отвечены; ruling-рама 2026-12-20 исполнена через sealed hash + ref-pin + expected_before/STALE_INPUT класс). Residual rulings: **(1a)** KEEP merge-commit refusal (fail-closed; revisit только при реальном merge-bearing Hive flow); **(2b)** dirt-aware warning в tracked-режиме = EXECUTING (A19/T1.2(b) — worktree-vs-HEAD dirty count в JSON, zero verdict change); **(3a)** KEEP index-rebuild конвенцию (G5 + suppressed-count rendering уже покрывают security-часть); **(4)** stale-open текст C1/H1 был единственным долгом — закрыт СТАТУС-аннотацией у заголовка C1-секции.
4. *(опционально)* **library-enforcement** — старый open-вопрос rифмуется с U1; решение в сессии A1 или отдельным словом. — **РЕШЕНО 2026-12-23: отдельным словом («делай» по опции (a)); исполнено в волне A16 — см. СТАТУС 2026-12-23 выше.**

---

## Волна C — «Hive-ready» (P0 до включения Hive; после решений 2–3 и B1)

### C1 · H1 — две проверки для закрытого Hive (размер M–L)

> **СТАТУС 2026-12-23 (A18/T1): LANDED — CLOSED.** Push-verdict-лейн отгружен в C25/C26-волнах (коммит `25399ad` «feat(product): git-mode push-verdict lane — sealed verdicts (C1/H1)» + hardening `5383134`/`3626e28`/`6056a06` + C26-сет `8a826ac`/`56744fb`/`2dcaed0`/`828075f`; adjudication trail: `archive/tasks_archive.md` L324–347, пакеты `h-adb0d5607abe`/`h-60ba3973ea8c`/`h-13b42f7c52a7`/`h-07caf1612a02`). Все четыре auditor-факта ниже ОТВЕЧЕНЫ заленденным контрактом: (1) disk-read flip → мёртв (G2 читает git-object raw bytes, никогда worktree); (2) позднее удаление → покрыто (первый push судит FULL history); (3) index-name leak → покрыто (push-excluded элементы рендерятся suppressed-counts + `.attic/` unknown-path REFUSE); (4) vacuous-CLEAN → отвечен (REFUSED_UNKNOWN_COMPOSITION fail-closed default — «a verdict of nothing is never CLEAN»). M–L дизайн-фрейминг RETIRED — дизайн отгружен; residual-пункты ruled 2026-12-23 (merge-refusal KEEP / dirt-warning EXECUTING в A19 / index-конвенция KEEP / это закрытие) по пакету `h-35cbafbf69aa`. Строки auditor-фактов ниже остаются как ИСТОРИЯ (record-untouched доктрина).

**Факты (аудитор, локальные git-примеры без сети):** (1) `check_privacy.py:304–328` git-режим: пути через Git, содержимое с диска — неизменный коммит + правка рабочего файла = BLOCK→CLEAN flip; (2) запись, удалённая во втором коммите, оставалась в первом — при первой отправке обоих получатель видит первую версию; (3) шаблоны в индексе → `REFUSED_PUSH_SCOPE` из-за `inbox/README.md` (исключения работают), но `.attic/index.md` сохраняет имя заметки из `inbox/` и сам проходит фильтр; (4) `--audit-tree` при пустом индексе → CLEAN с 0 файлов (локальный режим, состав отправки не определяет).

**Лечение:** сканировать версии файлов из ВСЕХ коммитов, которые получит адресат (первая отправка, слияния, переименования, удалённые позднее) + имена путей + правила для сообщений коммитов/бинарных/ошибок чтения; чтение содержимого из git-объектов; вердикт привязан к ревизиям (пересчёт при изменении); Git-исключения не убирают отслеживаемые файлы — явный состав публикуемого; индекс пересобирается в каждом чердаке после pull/merge (либо общий индекс только из разрешённых страниц); `push-to-hive-attic/SKILL.md`: разграничить проверку дистрибутива и отправку знаний отдела (portable-export скрывает внутренние реквизиты, которые Hive должен сохранять; проверка пакета — на его исходниках; условия доступа к Git и проверки содержимого — одновременно).

**Hive до конца C-волны выключен** (push_policy disabled в шаблонах — верно; Hive-push — свойство установленных и инициализированных инстансов, не dev-репозитория).

### C2 · H2 — коды инстанций и метаданные авторства (размер M, после решения 2)

Реестр + метки на записях (ездят с данными); два инстанса с одинаковым локальным номером → слияние без коллизий и без размножения записей; повторный обмен не размножает; параллельные правки одного ID и противоречивые утверждения об одном объекте детектируются (subject/область применимости; «последняя правка ≠ истина» → сохранение источников + сверка); восстановление из копии, повторная инициализация, вывод инстанса из эксплуатации без потери авторства; перенос реестра при локально настроенном AGENTS.md (слияние не заменяет индивидуальные правила/политики/активную идентичность).

---

## Волна D — «Качество пилота» (P1; независима по коду)

> **СТАТУС 2026-12-23 (A17, packet h-a20a642ee90c):** D1/D2 ре-верифицированы probe-first на HEAD 0ac2682 (product == 1f340c0): **все факты аудитора FIXED на текущем HEAD** — лечение уже исполнено в аджудированных волнах (G2/G3/G4/G5 + H1/H3/H4-B/H5-B/H6-C2/H7-A, packet h-c21f0e2eb3b5), строки фактов бэклога при этом не обновлялись (эта документ-дрейф и есть deliverable волны). Лог ре-верификации: OS-temp (a17-probe-facts run1/run2 + a17-probe-v3) — **ноль воспроизведённых остатков → ноль изменений продуктового кода** (TDD-цепка вакантна; probe-first-вердикт есть deliverable). FINDING (записан, не тронут): header-only (comment-only) .py-черновик продвигается с каталожным `verified` — аджудированная семантика H3 (whitespace-only = empty; комментарии = текст) + честная лакуна (нет метки при отсутствии дивергенции); класс «code-empty» = материал операторского меню. Тест-затравки существуют и зелены (battery 12/12, tally 690): D1 `test_drafts_do_not_crowd_out_the_only_previous_solution` + accounting-identity + tiebreak; RU-семейство ×6; D2 `test_empty_python_draft_is_refused` + whitespace-вариант, `test_build_index` (labeled breakdown), `test_missing_catalog_tool_annotated`, `test_recipe_freshness_stale_and_fresh`. Трек A18 (guardian design-prep, read-only) идет параллельно. **FINDING ROUTED 2026-12-23 (оператор «делай» — A18 rulings по рекомендациям): (a) record-not-fix** — H3-семантика стоит (оценка guardian'а на VERIFY `h-5b9afd4b0e53` ALIGNED: и корректное следствие аджудированного контракта, и честная лакуна статус-словаря); **(b) code-empty informational-класс (M) = волна-кандидат**, если catalog-verified-поверхность когда-нибудь начнёт питать trust-решения (ast-parse → ноль не-комментарных statements → informational-метка, семантика promotion не тронута); **(c) re-adjudication strictness promotion (L) — никогда без явного слова.** A18 design-трек завершён параллельно (5 пакетов; rulings этим батчем; исполнение T3(c)+T1.2(b) — волна A19).

### D1 · R1 — черновики вытесняют готовое решение (размер M)

**Факт (воспроизведён).** `--budget` ограничивает только ЧИСЛО фрагментов, не размер: 25 черновиков при бюджете 4000 → решения 1→0, инструменты 0→18, длина 539→5416 символов; разделы обходятся последовательно, решения — последними (`recall.py:62–68,453–494`). RU-морфология: «структура подразделений» находит, «покажи структуру подразделения» — ноль, «подраздел» снова находит.

**СТАТУС 2026-12-23 (A17): FIXED + PINNED** — ре-верифицировано на HEAD: `--budget` теперь в СИМВОЛАХ (сумма длины сниппетов, не число фрагментов) + резерв G2 (exact-ID pre-seed → лучшее на раздел → остаток по релевантности): единственное решение выживает при 25 жирных черновиках (TOOLS занимает 98.8% бюджета — резерв всё равно обеспечивает место; идентичность `sum ≤ budget ∧ dropped = total − emitted` держится); seed-тест + accounting + tiebreak зелены в battery. RU-морфология: 10/10 пар разрешены (формы словоизменения и глагольная фраза аудитора — через логируемый re-query, G3; словарь синонимов + префикс-варианты pinned семейством тестов).

**Лечение:** сначала точный ID, затем резерв места под лучшее полезное совпадение каждого непустого раздела, остаток — по релевантности; актуальность/проверенность/повторяемость; сохранение ссылки на первоисточник, известной ошибки, ограничений применимости, альтернатив; полный текст по необходимости; необязательный лимит реального размера ответа или компактный формат (старый флаг — документированный смысл); измерение итоговых text+JSON с путями/заголовками; RU: 10–20 обезличенных пар запросов, словарь синонимов, повторный поиск при пустом ответе, оценка ложных совпадений и шума. Тест-затравка: `test_drafts_do_not_crowd_out_the_only_previous_solution`.

### D2 · R2 — статусы в индексе, каталоге и поиске (размер M)

**Факт (воспроизведён).** Пустой Python-файл после `promote --confirm-write` → `verified`; отсутствующий инструмент и `deprecated` включены в счётчик Verified Tools; поиск показал отсутствующий файл как verified; stale-TTL рецепт отмечен в индексе, в выдаче поиска пометки нет.

**СТАТУС 2026-12-23 (A17): FIXED + PINNED** — ре-верифицировано на HEAD: пустой черновик → `REFUSED_SYNTAX "draft script is empty"` (H3, pinned ×2 включая whitespace-only); счётчик индекса EXACT + маркированный breakdown (missing/empty/corrupt/changed/deprecated — H7-A); поиск: payload-вердикты `real_state`/`freshness` + декорации text-рендера `[MISSING]`/`[STALE]` (H1/H4-B/H5-B — обе поверхности pinned); каталожные строки-метки + `effective_status` даунгрейд (verified → unverified_modified при отсутствии/дивергенции). FINDING (аджудированная семантика, не тронута): comment-only черновик → каталожный `verified` (H3: комментарии = текст).

**Лечение:** общая проверка фактического состояния в индексаторе/поиске/отчётах; различать отсутствие/повреждение/изменение/снятие-с-использования/черновик/подтверждённую пригодность; пригодность = проверка конкретной версии (хеш сверяет с сохранённой версией; parse Python = синтаксис; неизвестный скрипт НЕ запускать автоматически); TTL/`last_verified`/`read_only`/проверенный способ обновления; при неизвестной безопасности обновления — подтверждение; отметка несогласованности файл↔каталог↔карточка. Тест-затравки: 4 сценария (empty_script, catalog_counts, expired_recipe, missing_tool). Точки входа: `curate_inbox.py:409–452`, `_toolcards.py`, `build_index.py:199–250,291–306,336–380`, `recall.py:162–188,270–300,453–465`, скиллы curate-attic/harvest-artifact.

### D3 · O1 — восстановление работы и диагностика (размер M)

**Факты (воспроизведены частично).** Удаление `.attic/scripts/` + `.attic/index.md` → установка осталась `HEALTHY_ACTIVE` (FAIL); host-refresh (`--probe-host` повторно) добавил `generic` к `codex` и удалил дописанную заметку (FAIL ×2; секция `## Custom Notes` сохраняется частично). Чужая папка: `inspect` → `NONE` (обсудить предупреждение при непустой цели, сохранив сознательное развёртывание). Задачи: `open_tasks` остался 0 после добавления задачи агента — счётчик построен по `experience/tasks.md`; **`task_ledger` (s3) в диагностику не подключён** (код: `inspect_attic.py:60,93` — ноль/чтение книги).

**СТАТУС 2026-12-24 (A22): STALE — лечение LANDED предыдущими аджудированными волнами (пакет `h-adea16f97d7b`: F1-C/F3/F4-A/F5-A/F6-A; пакет `h-453151f67faf`: Bug 5a «Смена дизайна: state»), ре-верифицировано live-probe'ом на HEAD `c667532` (лог `zz-a22-probe-d3.txt`; воспроизведение: 0 из 4 — продуктовый код этой волной НЕ менялся, прецедент A17):** (1) удаление `.attic/scripts/` (24 файла) + `index.md` → plain inspect: `HEALTHY_ACTIVE` + issues-lane «index.md missing (rebuildable via repair_attic)»; с `--source-repo`: `PARTIAL_CORRUPTED` rc=1 + список missing-модулей + degradation-note (Bug 5a: honest-unknown без proof никогда не деградирует — adjudicated design); `repair_attic`: status OK, redeployed + `index_rebuilt: True` → post-repair `HEALTHY_ACTIVE`, issues=[]; (2) host-refresh: `['codex'] → ['codex']` — `generic` НЕ прилипает (F4-A sentinel: `--probe-host` без явного harness ничего не регистрирует), free-text заметка сохранена дословно, HOST-MANAGED блок цел; adversarial явный `--harness zcode` — merge жив; (3) чужая непустая папка: `NONE` + issues-note «non-empty target without attic markers — deliberate deployment requires init consent» (F3); init без флага → `REFUSED_NONEMPTY_TARGET` rc=1 с честной причиной; с `--confirm-nonempty` → OK; (4) задача агента → `open_tasks=1` + agent-book breakdown/checkpoint-проекция (F5-A: счётчик по книге агента через санкционированный `task_ledger.read_entries`); задача user-book → `open_tasks` НЕ двигается (privacy R6); DIAG-книга отдельно (`open_probes`).

**Лечение:** разделить регистрацию и работоспособность (обязательный набор модулей, доступность индекса, локальный запуск) → конкретное действие восстановления без перезаписи пользовательских страниц; предупреждение при непустой цели; `open_tasks` — из книги задач агента, отдельно от диагностических PROBE/FIX, личные задачи в общий индекс не переносить; при восстановлении — актуальный чекпоинт и следующий шаг; host-refresh: обновление профиля отдельно от регистрации клиента (только управляемый блок; free-text и заметки сохраняются; `generic` не прилипает). Точки входа: `inspect_attic.py`, `init_attic.py:110–145,483–526`, `build_index.py:267–308`, `task_ledger.py`, `skills/ground-attic/SKILL.md`.

### D4 · O2 — хуки в реальной установке (размер M)

**Факт (воспроизведён).** Изменение пути к диспетчеру в конфиге Codex на несуществующий → `verify` всё равно успешен (проверяется маркер, пробы запускают собственный обработчик; `hooks/install.py:482–536`); установщик сохраняет абсолютный путь (устаревает при смене каталога кэша). Claude Code и ZCode — общий `.claude/settings.json`; в тесте `--harness all` в нём остался `claude-code`; в `hooks/hooks.json` продукта тоже указан `claude-code`.

**СТАТУС 2026-12-24 (A22): STALE — лечение LANDED аджудированной волной O2/D4 (пакет `h-ca29ae0db7af`: G1-C+B-lite shape-глубина + G2-B liveness + G3-A+D-lite identity-disclosure), ре-верифицировано live-probe'ом на HEAD `c667532` (лог `zz-a22-probe-d4.txt`; install.py ТОЛЬКО против zz-a22 sandbox-таргетов; воспроизведение: 0 из 3 — продуктовый код НЕ менялся):** (1) мёртвый путь диспетчера в конфиге Codex → verify **FAIL** (rc=1, `config: False`, 5× «dangling stored dispatch path '<путь>'» + re-install remediation; probe-слой сохранён как functional fallback — syntax/session/green-write probes зелёные); stored-аргументы сверяются с installer-грамматикой, текст из конфига НИКОГДА не исполняется (parse-only); (2) абсолютный путь диспетчера — TRUE BY DESIGN (installer-грамматика), но silent-staleness класс мёртв: post-move-state детектится честно (dangling FAIL с именем пути), идемпотентный re-install чинит (verify ok=True); seed-тест бэклога `test_hook_verification_detects_moved_installation` СУЩЕСТВУЕТ и pinned (`tests/test_hooks.py`); (3) общий `.claude/settings.json` (Claude Code + ZCode): `install --harness all` → ровно ОДИН stored identity `['claude-code']` (zcode deduped — двойного исполнения нет); verify zcode → identity-payload (shared_surface / carried / canonical); adversarial MIXED-инъекция → verify **FAIL** «MIXED stored harness identities — double-execution risk»; `claude-code` в продуктовом `hooks/hooks.json` = canonical shared identity BY DESIGN (`CANONICAL_SHARED_IDENTITY`), не residue.

**Лечение:** сверять путь И аргументы сохранённой команды с ожидаемыми; существование файла; не исполнять произвольный текст из конфигурации; проверка замены версии/переноса каталога/повторной установки/сохранности пользовательских хуков/удаления только своих записей; реальная идентификация при разных списках допущенных клиентов, приоритет нативных хуков, отсутствие двойного выполнения; вне WS — пустой ответ и нулевые изменения. Тест-затравка: `test_hook_verification_detects_moved_installation`.

---

## Волна E — «Публикация и поддержка» (P2; после решений и C/D)

### E1 · D1-исполнение (размер S–M, после решения 1)

Сборка из зафиксированной ревизии без локальных остатков; проверка списка файлов, отсутствия служебных ролей и чужих навыков, корректных путей плагинов; установка + `init` + `check` + обновление + откат из чистого корня; загрузка по реальному адресу релиза и сценарий обновления (ранее не выполнялась); dist-README ведёт к установке «Чердака».

### E2 · D2-остаток + живые клиенты (размер M)

Матрица совместимости: обнаружение пакета / установка / регистрация / фактическая работа хуков / запуск навыка / полная задача в клиенте / локальный режим без плагина — отдельные строки; проверенные версии и происхождение установки; ограничения строгой валидации Antigravity объяснены без удаления ресурсов для других сред; `hooks/README.md` Live PENDING → живые прогоны на хосте с CLI (сюда вливаются v1.1 tails Steps 6/10; environment-blocked часть остаётся честно PENDING).

### E3 · A1 — главная проверка полезности (размер M; финал, требует C-волну)

Админ А (клиент 1): инвентаризация на тестовых данных → сохраняет инструмент + способ проверки источника + замечание о пропущенной странице выборки. Ротация + обмен через локальный тестовый Hive: личные данные/задачи/черновики не переходят; подготовлены похожие черновики и устаревший рецепт. Админ Б (клиент 2, пустой чат): задача другими словами без путей/ID, данные заменены. Засчитать успех, если Б сам нашёл подходящий инструмент, проверил применимость и свежесть источника, учёл прежнюю ошибку, получил результат на новых данных и оставил запись с корректным происхождением; при изменении условий — обосновать другой способ. Метрики: подсказки человека, повторно созданные утилиты, пропущенные ограничения, размер выдачи, время до проверяемого результата; сравнение с тем же заданием без общей памяти. Честная рамка: экономия времени пользователя — пока гипотеза.

---

## Формат ответа владельцу (по каждому коду)

Принятое решение → затронутые файлы → тест до и после → влияние на старые установки → способ откатa → короткий список нерешённых вопросов с рекомендацией и последствиями каждого варианта. Обзор сам по себе не даёт разрешения на push, публикацию или изменение рабочих «Чердаков».

## Переносы и хвосты (вне волн)

- **library-enforcement** — CLOSED 2026-12-21 (Assignment 4 «всё разом»: s2+s3+s4 library enforcement; hop C34a)
- **INFO-1** flag_name hygiene `_workpolicy` — вшито в B2
- **v1.1 tails** Steps 6/10 — вливаются в E2 (environment-blocked часть — PENDING)
- **Split-brain** placement скиллов (root vs `.agents/skills/`) — движковая сторона
- **Плагин meta-project** (релиз с W1-фиксами/A21-echo) — не наша сторона; приёмка через штатный `update-meta-project`
- **Scratch-копия** `%TEMP%\mp-repro-20261219` — удалить по слову оператора
- **Transient-класс serial-collision** (третье occurrence — порог FIRED) — Phase-1a probes DONE (A13, verdicts `h-602e9dd28ead`): NOT REPRODUCED (43 итерации / 3 pressure-модели, включая battery-parallel); W1 TTL-steal excluded (census max_hold ≤0.824s ≪ 60s + 30s waiter-budget арифметика); W2 gap-окно excluded на Windows (unlink-during-gap → PermissionError 13); W7 fail-open passthrough (`workspace_lock` stat-swallow; py3.14 `ntpath.isdir` = C builtin) = HYPOTHESIS — hardening SANCTIONED (adjudication `h-893018268979` (a)–(e)) → LANDED this wave RED-first: fail-closed engagement check (`_engagement_is_dir` в `_common.py`), TDD-семейство 6 тестов (2 RED-драйвера «OSError not raised» pre-fix → GREEN 6/6), модуль 25/25; passthrough-контракт (FileNotFoundError/NotADirectoryError → unlocked passthrough) pinned; evidence status HYPOTHESIS per (e) — production transient never observed
- **C2 lookahead case-sensitivity gap** (A12 verdict §5/§11 recorded-not-fixed) — Phase-1a квантификация DONE (`h-602e9dd28ead`): S2-only surface; 48 сравнений → 10 асимметрий, все STRICTER-OK, 0 under-blocks; дыры: lowercase non-internal DNS-ish → ZERO findings (оба профиля); соседние формы (trailing-dot / port-suffix / single-label) держат pre-fix posture; option (iii) SELECTED (adjudication `h-893018268979` (a)–(g)) → реализован RED-first (matrix-семейство: 18 RED subTests → 5/5 GREEN) → pin-sweep КОНФЛИКТ: удалённый lookahead ALSO обеспечивал v1.2 §A s1 FP-класс (quoted identifier-shaped slugs) → CREDENTIAL BLOCK воскрес на tracked production-константе (`hooks/install.py` — AG_GROUP_KEY-форма) → гейты BLOCK (новый finding `908774ef`) → STOP-правило (f) сработало → PRE-APPROVED fallback (i) status-quo+documentation ВЗЯТ per (g), baseline восстановлен EXACT (git net-zero; walk 96/0, tracked 221/1 `af19fb81`); refined option (ii) (INTERNAL_DNS fullmatch + hyphen-only slug exclusion) записан в STOP+REPORT `h-f6b7095bb6be` §3; fallback (i) INDEPENDENTLY VERIFIED + APPROVED (`h-67180f95d6e4` — net-zero + gate re-runs EXACT; pin-sweep catch = condition-(c) WIN, fault-free для adjudication); routing: (α)/(β)/(γ) + refined (ii) → OPERATOR MENU на commit-word stage (dispatcher recommendation: (β)-эквивалент внутри A13 — status quo стоит, асимметрия benign; (ii) = A14+ candidate с disclosed dotted-slug tightening); final call = operator's; gap остаётся recorded-not-fixed (status-quo); operator provenance: A13 scope = operator bundle (выбор из меню + слово «Объединить с A13 kickoff»), данная запись = (i)-leg doc deliverable per `h-67180f95d6e4` §3
- **«323 теста» doc-sync** (operator-scheduled residual) — LANDED 2026-12-22: строка «не сломать» (выше) → 642 (dated snapshot) → **648 теста / 12 модулей** (финальный post-Phase-2 tally: battery 12/12 @162.86s + loader re-tally); record-untouched: ФАКТ-строки не тронуты
- **Re-publish (release leg)** — LANDED 2026-12-22: public `8bab870` == re-publish dev pin `f8663757`; provenance: выбор оператора из меню + слово «Объединить с A13 kickoff»; steward RESULT `h-1bdcd90ec884`; dispatcher egress all-legs PASS (digest MATCH / blob 3/3 / delta +84/−13 EXACT); GO `h-f11716e7301a`; release leg CLOSED

## Зависимости и порядок

```
A (U1+E1+D2)   → старт выдан («делай», 2026-12-19)
B (M1+U2)      → после A или параллельно (B1 — L, начинать рано)
Решения D1/H2/H1 → ход владельца; блокируют только C/E
C (H1+H2)      → после решений + B1
D (R1/R2/O1/O2)→ независима, после A
E (D1-exe+D2+A1)→ финал; A1 требует живой Hive-контур (C)
```