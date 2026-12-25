# Review Backlog v1.4 — «Чердак» по итогам внешнего аудита (база main `0be1896` / dev `5518ba5`)

**Источник:** внешний аудиторский отчёт (HANDOFF.ru.md + harness `review_checks.py`), доставленный оператором извне репозитория; база аудита — продуктовые коммиты `0be1896` (main) / `5518ba5` (dev).
**Дата отчёта:** 2026-12-23. **Операторское слово:** «делаем всё по отчету. пушим и я погнал тестить» + «так сделаем» (запуск Волны A24). **Диспетчер:** `meta-pc-corp::zcode::zc-main::agent-intake-dispatcher`.
**Статус волны:** ✅ LANDED (2026-12-24) — продуктовый коммит `b9ddcfd` (15 файлов, +1249/−97), вердикт guardian PASS (`h-7e574369fd96`), CI run #6 (`rid 51535290425`, SUCCESS 34s — первый живой прогон pin-one-revision), digest `ca509bc2…15e0` (main `fcd68af`).

## Порядок приёмки аудитора — все 3 шага закрыты

| # | Шаг приёмки (по отчёту) | Статус | Верификация |
|---|---|---|---|
| 1 | Внешние проверки — в штатные модули + воспроизведение на origin-базе | ✅ DONE | `review_checks.py` (7 тестов / 14 проверок) свёрнут в 4 класса / 12 методов по 4 каноническим модулям; RED на базе `eae8bd2` подтвердил карту аудитора 1:1 (`Ran 12 — failures=17`); после правок GREEN, tally 710 → 722 |
| 2 | Окно check→write, композиция состава, откат — исправлены; чистая установка + обновление из прошлого публичного среза | ✅ DONE | #4 REFUSED_STALE_CHECK (пересчёт плана + ревалидация закреплённого отчёта ВНУТРИ блокировки до первой записи, ноль записей при отказе); #6a/b/c композиция/floor/restore landed; волна верифицирована guardian в режиме strict_independent (PASS `h-7e574369fd96`) |
| 3 | CI на одном SHA + повторный прогон батареи/аудита/сравнения дерева | ✅ DONE | pin-one-revision: один неизменяемый SHA на старте job, все ветки потребляют `${PINNED_SHA}`; pre-publish byte-exact сравнение дерева (fail-closed); run #6 SUCCESS; батарея 12/12; privacy CLEAN |

## Таблица находок

| # | Находка | Приоритет | Статус | Ланддинг (коммит `b9ddcfd`) |
|---|---|---|---|---|
| 1 | Устаревшее разрешение push: повторная проверка не сверяет пункт назначения | HIGH | ✅ DONE | резолвер `_verdict_destination` (push-URL-aware) гейтит plan+recheck; `PUSH_VERDICT_RULES_VERSION` 1.3 → 1.4; новые статусы REFUSED_DESTINATION / REFUSED_DESTINATION_CHANGED / REFUSED_STALE_RULES; старые печати → отказ |
| 2 | Парсинг страниц идентичности: пустая идентичность после канонической миграции | HIGH | ✅ DONE | построчный `resolve_identity` (`record_exp.py`); дубликаты → fail-closed UNRESOLVED |
| 3 | Полный ID не гарантирует выбор автора | HIGH | ✅ DONE | `recall.py`: `_QUERY_TRIPLE_RE` сохраняет install-code после разбора запроса; suppression архива по тройке ключей; exact-canonical scan; маркер конфликта полных ID; position-aware pack keys |
| 4 | Параллельное обновление может откатить старый код | HIGH (мультиагент) | ✅ DONE | `_apply_update_locked` пересчитывает план и ревалидирует закреплённый отчёт внутри блокировки до первой записи → REFUSED_STALE_CHECK (ноль записей) |
| 5 | Разхождение тестируемой и публикуемой ревизий в CI | риск (доставка не ломалась) | ✅ DONE | pin-one-revision workflow: единый SHA `origin/dev` на старте (GITHUB_SHA — только лог), все ветки на `${PINNED_SHA}`, sync-коммит记录的 tested SHA, pre-publish byte-exact compare (fail-closed). Санкция: операторское слово + §5 отчёта |
| 6a | Dev-инструменты не переживают обновление | medium | ✅ DONE | единая доставка-композиция (`ATTIC_DELIVERY_EXCLUDED_SCRIPTS` + `is_attic_delivery_excluded` в `_common`, фид init/update/inspect); `legacy_components` — report-only |
| 6b | Неполный источник проходит как UP_TO_DATE | medium | ✅ DONE | пол `EXPECTED_MANAGED_SCRIPTS` 21 → 23 (+`_realstate.py`, +`repair_attic.py`) + per-skill проверка payload SKILL.md → REFUSED_SOURCE_COMPOSITION |
| 6c |Restore из другой папки ломает журнал | medium | ✅ DONE | относительный журнал резолвится против `--target` (двойной источник: наблюдение A23 + тест аудитора) |
| 7 | Документация первого запуска: rc=1 ≠ нарушение приватности | low | ✅ DONE | ветвление статусов в SKILL.md (OK / PRIVACY_REFUSAL / REFUSED_WRITE_POLICY) + короткий путь в README (Quickstart шаг 4) |

## Свёртывание (шаг 1 приёмки)

Harness аудитора `review_checks.py` — файл остался с отчётом (внешний, read-only, в репозиторий не копировался); 7 зондов перенесены как штатные тесты:

| Свёрнутый класс | Модуль (прирост) | Зонды аудитора |
|---|---|---|
| `TestIdentityPageParsing` | `tests/test_experience_and_triage.py` (+177 строк) | пустая идентичность; явный ID между инстансами (сторона записи) |
| `TestExplicitIdAcrossInstances` | `tests/test_recall.py` (+138 строк) | полный ID между инстансами (сторона recall) |
| `TestAuditorDestinationLane` | `tests/test_common_and_privacy.py` (+146 строк) | ре-чек пункта назначения push-verdict |
| `TestAuditorUpdateFindings` + adversarial | `tests/test_curate_tune_export_update.py` (+196 строк) | #4 окно check→write; #6a/b/c композиция/floor/restore |

Дисциплина harness сохранена: tempdir, `GIT_ALLOW_PROTOCOL=file`, изоляция `GIT_CONFIG_NOSYSTEM`/`GIT_CONFIG_GLOBAL`, пустые hooks, RFC2606-фикстуры (`example.invalid`), CLI развёрнутой книги.

## Верификация волны

- **Критерий оператора (harness аудитора 7/7):** `review_checks.py` против исправленного дерева — диспетчер 7/7 (51.978s) + guardian 7/7 (47.905s), first-hand ×2.
- **Батарея:** 12/12 модулей, tally 722 (статическая сумма `def test_`; loader-счёт сходится).
- **Приватность (базис на момент волны):** walk CLEAN **97** EXACT / tracked CLEAN **228** EXACT; единственный INFO `af19fb81` DOMAIN_ACCOUNT WAIVED-INLINE (архивное наблюдение). Последующая документарная волна (этот файл + источник лендинг-сайта) сдвигает базис — declared re-pin в knowledge-слое.
- **CI:** run #6 SUCCESS 34s (pin-one-revision live), sync-коммит `fcd68af` пишет тестируемый SHA, digest `ca509bc27eca379eb471a8181c4f71e46c39715d2fae921f64d130ddb5c515e0` (цепочка от `dceff3a7…30a3`; формула ре-валидирована).

## Остаток (не дефекты — зафиксировано)

- **INFO-2:** расширенная матрица из §3(b) отчёта (OBS/FAIL × порядки строк × двойные архивы × post-rebuild) отдельно не пинится — механизм не зависит от типа записи по конструкции; harness аудитора (критерий оператора) матрицу не тестирует.
- **INFO-3:** adversarial-тест с именем `two_process` — секвенциальный state-based вариант (настоящая гонка — thread-barrier fold); переименование — тривиальная полировка на будущее.
- **§6a отчёта, легаси-остаток:** `scripts/sync_dist_branch.py` (dev-only, исключён из доставочной композиции) — удаление только явным решением оператора, никогда автоматически.