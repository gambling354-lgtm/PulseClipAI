## v0.36.4 — устойчивость к пропускам OCR (разработка)

- Три подтверждённых одинаковых показания могут содержать один непрочитанный кадр между ними; локализация сохраняется только с неопределённостью до 4 секунд. Это не меняет подтверждение личных убийств. Новая версия вспомогательных OCR-данных (schema 2) автоматически заменяет старые данные при гибридном анализе.
- В условных 100 записях по 65 минут (19 ассистов на запись, 5% пропусков, 1% крупных ложных цифр) совпало 1882/1900 таймкодов ассистов с допуском 4 с против 1637/1900 в v0.36.3, ложных ассист-таймкодов в этой модели шума 0. Это только синтетический стресс-тест, не точность реального распознавания Dota.
- 23 сценария `test_v36_participation.py`, включая стресс-тест, реальное синтетическое видео и проверки миграции.

## v0.36.3 — участие в драках и голосовая подводка (разработка)

- Гибридный и расширенный режимы разбирают не только личные убийства, но и локальные изменения D/A из OCR или синхронизированного GSI: 3 одинаковых подряд показания OCR, ограничение на скачки и длительность пропусков. Обычная смерть или один ассист без дополнительных признаков сами по себе не создают клип. Два ассиста в коротком эпизоде, ассист + смерть или ассист рядом с выраженной игровой активностью создают кандидата участия. Это не доказательство тимфайта, не новое убийство.
- Подтверждённые убийства сохраняются в полном количестве. Близкие по времени ассисты и реакции уточняют их контекст; самостоятельные кандидаты участия имеют приоритет в бюджете дополнительных моментов. Режим «Только мои убийства» не изменяет подборку. Старый кэш OCR автоматически обновляется один раз при гибридном анализе; если обновление не удаётся, прежние убийства сохраняются. Старые GSI-журналы не содержат D/A: для них нужен новый OCR.
- Голос: ограниченный бонус сортировки за разные согласованные во времени акустические/речевые/AST признаки (не вероятность эмоции). Если включено распознавание речи, короткая подводка перед реакцией с другой аудиодорожки удерживается в клипе; говорящий и смысл шутки не устанавливаются.
- Проверки: `test_v36_participation.py` (20 сценариев, включая реальное чтение синтетического MKV, два ассиста без убийств и мок GSI/OBS); `test_v36_corroboration.py` (8 сценариев). Реальные разговоры и матчи Dota не предоставлены, акустические/речевые метки требуют пользовательской проверки.

## v0.36.2 — отбор моментов и сохранение правок (разработка)

- После устранения дубликатов реакций/игровых кандидатов около 65% лимита получают самые сильные моменты; оставшиеся места могут достаться сопоставимым по баллам событиям из других пятиминутных участков длинной записи. Слабые события не повышаются только из-за времени. Личные убийства не ограничиваются этим бюджетом.
- При повторном анализе той же записи оценки, избранное, заголовки, субтитры, кадрирование и границы переносятся только при однозначном совпадении события. Если изменился состав серии убийств, совпадение неоднозначно или новые данные не помещаются в ручные границы, старая правка сохраняется отдельно и не считается новым обнаружением. Оценки без правок остаются доступными локальной персонализации.
- Статус показывает число перенесённых оценок/правок и отдельных сохранённых клипов. Неудачный анализ не перезаписывает историю.
- Проверка: `python -m unittest discover -s tests -p "test_v36_review_reconcile.py" -v` (20 синтетических сценариев); это не подтверждает качество распознавания в реальном матче.

## v0.36.1 — голосовой поиск на длинных записях (разработка)

- Локальная базовая громкость активной речи (контекст 30 секунд), ограниченная относительно глобального уровня, снижает пропуски тихих реплик при смене говорящего или усиления OBS. Строгий режим сохраняет глобальный порог. Стационарные тоны и чистый шум не являются эмоциями.
- AST распределяет часть бюджета по временным секциям матча, не добавляя окна без акустических кандидатов. В настройках «Глубина поиска AST»: быстрый (до 40 окон на дорожку), баланс (до 80), глубокий (до 160). Для 65 минут лимиты 40/78/156. Глубокий режим может существенно увеличить время CPU/GPU-инференса; AST по-прежнему необязателен.
- При наличии кэша 100-мс голосовых признаков AST использует их уровни вместо повторного полного декодирования. Подготовка PCM-окон — один синхронизированный проход по аудиодорожке, ограниченный последним недостающим окном; сохраняются только выбранные отрывки, включая перекрытия и тишину при задержке аудио. Промежуточный кэш AST обновлён до v3 из-за уточнения временной сетки; старые окна пересчитываются один раз, завершённые новые окна возобновляются как раньше.
- `python -m unittest discover -s tests -p "test_v36_voice_coverage.py" -v`: 14 тестов. `python benchmark_ast_windows.py`: синтетический 65-минутный MKV, 78 PCM-окон, 78 запусков FFmpeg → 1, 23,62 с → 5,59 с на тестовом Linux; PCM-окна совпали. Это только подготовка звука, не оценка распознавания реальных эмоций, скорости модели или RTX 5060 Ti. На большом файле с редкими окнами сплошное чтение может быть медленнее точечных seek.

## v0.36.0 — согласование границ хайлайтов (development)
- Гибридный режим по умолчанию для нового профиля; прежние настройки сохраняются. Подтверждённые K/D/A/GSI-события расширяются по реальным временным интервалам игровой активности, а не только по пикам рейтинга. Ограничение расширения 120 с (исходный заданный контекст не сокращается). Объединение кластеров только по одной наблюдаемой сцене с проверкой лимита.
- Независимая реакция не удаляется из-за перекрытия запасов; смежная реакция может дополнить клип убийства. Фильтр копии игры в микрофоне требует подтверждённой корреляции и тихого остаточного сигнала, не удаляет фразы/AST.
- Сильные пропущенные эпизоды из временной шкалы возвращаются в пул кандидатов, шумовые и дублирующие кандидаты фильтруются. Низкое общее покрытие OCR не скрывает все локализованные события при соблюдении минимальных условий; предупреждение сохраняется.
- 24 синтетических сценария и проверка реального синтетического MKV с FFmpeg, двумя дорожками и искусственным GSI. Реальные Dota, эмоции, Windows/RTX пользователя пока не проверены.

## v0.36.0 — восстановление AST (development)
- Необязательная локальная AudioSet AST: отдельные результаты окон (включая отсутствие целевого класса) кэшируются по записи, дорожке, времени, модели, runner и выбранному устройству; повторный анализ другой чувствительности использует пересечение окон.
- Runner записывает малый JSON атомарно после каждого окна; родитель обновляет прогресс и сохраняет завершённые окна во время работы и после отмены. Неполный ответ не считается успешно завершённым. Установленный модельный venv может использовать обновлённый runner из пакета без повторной установки весов.
- 8 проверок с реальными FFmpeg-аудиоотрезками и отдельным имитатором AST-процесса; фактическая pretrained AST и RTX не проверены. Изменение модели/устройства инвалидирует соответствующие результаты. Первая версия старого AST-кэша пересчитывается один раз.

## v0.36.0 — восстановление прерванного K/D/A (development)
- Локальный промежуточный кэш завершённых OCR-наблюдений каждые 30 кадров или 15 с, а также при штатной отмене/ошибке декодирования. Запись атомарная и привязана к отпечатку видео, области HUD, шагу и декодеру.
- Возобновление декодирует с начала (сохраняет сетку таймкодов VFR) и пропускает OCR только при совпадении хэша конкретного кадра; после первого различия остаток перечитывается. Прерванная перепроверка не уничтожает более длинный сохранённый префикс.
- Подтверждённая автоматическая область K/D/A для текущего видео также кэшируется, поэтому не требуется повторять дорогое обнаружение HUD. Полностью завершённый результат удаляет промежуточные записи только после сохранения полного кэша.
- K/D/A → «Пересчитать OCR с нуля» и сброс области позволяют явно начать новый поиск без прежнего OCR-кэша; голосовой кэш не удаляется. Уточнены сообщения при отмене.
- 18 новых тестов; реально отменён и возобновлён отдельный worker на синтетической 1440p H.264 (12/24 кадров восстановлены, все 3 события сохранены, промежуточный кэш удалён). Реальная VFR-декодировка проверена. Не тестировалось на физической Windows/RTX.

## v0.36.0 — ускорение и диагностика K/D/A (development)
- Запасные варианты HUD: один FFmpeg-декод на контрольную отметку вместо повторных seek; пакет из 11 кропов на синтетическом 1440p видео побайтово совпал с отдельными кропами (4,26 → 0,51 с для стадии извлечения). Основные два пресета и резервный путь сохранены.
- Автопоиск не отбрасывает область только из-за первых трёх кадров около playhead в лобби; учитываются удалённые кадры.
- Подтверждение небольшого прироста K/D/A переносит единичный нечитаемый кадр и монотонное изменение D/A. Большие скачки и сбросы остаются строгими; кэш OCR повышен до v9.
- Неуточнённые приросты после длинных пробелов видны в журнале и K/D/A → Интервалы на проверку. Переход к началу/концу, ручной черновик до 90 с без маркировки подтверждённых убийств.
- Защита от невероятных скачков D/A за короткий интервал (например, OCR 0→90): не блокирует следующие приросты K; логирует отброшенные значения. Реальное OCR синтетического 1440p H.264 до исправления: 1/3 событий; после — 3/3 в 6, 12, 18 с, сбросов 0. Кэш OCR v10.
- Локальный ограниченный кэш точных OCR-кропов в автопоиске, включая нечитаемые результаты; не меняет распознанные значения.
- 19 новых регрессий, включая реальное декодирование синтетической записи 1440p; физический Windows и реальные матчи не проверены.

## v0.36.0 — развитие голосового анализа (ветка разработки)
- Чувствительность голосовых кандидатов: strict / balanced / sensitive. Дополнительный микрофонный путь для шумноподобных ритмических реакций; не переносится на смешанный игровой звук. Нейросеть AST остаётся опциональной.
- Границы клипа учитывают соседние голосовые признаки и доступные реплики Whisper. Совпадающие акустические, AST и речевые признаки объединяются по времени события; подтверждённые убийства не укорачиваются. Источники звука сохраняются в данных клипа.
- Установщик AST и runner включаются в пакет EXE; запуск из настроек по явному подтверждению. Модель и зависимости скачиваются только по запросу; режим CPU остаётся доступен.
- Кэш голосовых признаков независимо от чувствительности: повторное изменение порогов не декодирует звук заново (до 2 часов записи). Синтетическая запись 10 минут: 0,434 с холодный проход, 0,014 с повторный с другой чувствительностью, 15 кандидатов; только аудиостадия, не время анализа реального матча.
- Отдельный бюджет голосовых клипов 5–60 (по умолчанию 20 вместо прежнего минимума 8); он не ограничивает подтверждённые убийства. Русские названия чувствительности, прокрутка колёсиком и закреплённая кнопка сохранения.
- Настройки прокручиваются при недостатке высоты экрана. Синтетические проверки, включая часовой массив признаков; реальные эмоции и физическая RTX 5060 Ti пока не проверены.

## K/D/A autolocate hotfix (0.35.1 and development)
- Scaled top-left HUD presets, use current playhead plus distant samples, majority monotonic OCR chain, automatic profile reuse after reliable scan, no stale automatic ROI on failure. New K/D/A menu action. Verified previous user screenshot locally at 1080p and 1440p and simulated H.264 recordings at HUD scales 80%, 120%, 135%. No real match validation yet.

## v0.36.0 (development)
- Local Dota GSI receiver; read-only OBS WebSocket 5 synchronization, exact completed recording fingerprint, full-vs-partial match gating, optional GSI-only mode, OCR fallback, setup/status dialog, 16 synthetic tests including loopback WebSocket and HTTP journal creation, low-HP GSI recovery candidates (no respawn), OCR label corrected. No physical Windows or live Dota/OBS validation yet.

## 0.35.0 — Windows release infrastructure
- CI с проверкой Windows x64, сборкой PyInstaller, упаковкой ZIP и Inno Setup.
- Готовый бинарный путь установки без локальной компиляции, регистрация удаления и сценарий отката версии.
- GitHub Releases feed, проверка CDN, потоковая проверка архивов, выключаемая автопроверка.
- Инфраструктура и исходники подготовлены; GitHub-репозиторий и реальная Windows-сборка пока не подтверждены.

## 0.34.0 — Queue, Mix & Focus
- Studio: SQLite-очередь завершённых OBS-записей, отдельные статусы, отмена и повтор.
- Двухдорожечный кэшируемый прокси предпросмотра, уровни 0–200%, speech/duck, плавные края при экспорте.
- Опциональная локальная AST-модель и отдельный Windows-установщик CPU/CUDA, эвристический резерв.
- Экспериментальный визуальный трекер выбранного участка, масштаб 1–2×, кроп до масштабирования.
- PNG-обложки и подсказки заголовков, локальная регуляризованная модель пользовательских оценок, generic-профиль без Dota OCR.
- Локальная страница релиза, интеграция с прежним механизмом обновлений (без развёрнутого сервера).
- Проверки синтетического видео и аудио, GUI, обратная совместимость. Физический Windows/NVENC/AST не проверены.

## 0.33.0 — Studio Pro
- Расширенный режим, маркировка серий личных убийств, кандидаты тимфайтов, голосовых реакций и восстановления низкого HP. Падение дополнительных детекторов не удаляет K/D/A.
- Полноширинный таймлайн, реальные аудиоогибающие, разрез, объединение, монтаж из одной или нескольких записей в один MP4 с автоподбором бюджета, черновая и сохранённая отмена/повтор.
- Диалоги вертикального кадра и субтитров, локальный Whisper для выбранной дорожки/отрезка, текст, стиль, SRT, заголовок.
- Локальная подстройка ранжирования по оценкам, ограничена и отключаема.
- Проверка обновлений из папки и опционального доверенного HTTPS-канала, раздельная проверка манифеста/контрольных сумм; официальный endpoint не установлен.
- Переработана компоновка, сохранён мини-плеер 0.32 и OCR.

## 0.32.0 — Плеер и голосовые реакции
- Воспроизведение с текущей позиции, native VLC seek, прямой щелчок/drag шкалы, пауза, ±5 с, диапазон клипа/всей записи.
- Независимая двухдорожечная локальная эвристика голосовых реакций; сохранение подтверждённых клипов K/D/A, отдельные кандидаты, кэш.
- Опциональная обработка фраз Whisper на обеих дорожках, в том числе возможное раздражение. Не является классификатором эмоций.
- Тесты таймлайна, очереди native seek, синтетической акустики и FFmpeg двухдорожечного входа.

## 0.31.0 — Non-destructive trim editor
- Inline timeline with draggable trim handles, event markers, scrub positioning, local zoom and full-source scope.
- Five-second start/end nudges, saved-boundary revert, in-memory drafts retained when switching moments; instant list length updates.
- Save writes edited boundaries to history, preview and export use updated bounds, original recording unchanged. Graphic edits are saved on normal close.
- Linux actual GUI/test export 1080x1920/60, exactly 3 seconds. Windows verification pending.

## 0.30.0 — Aspect-fitted preview & embedded player
- Aspect-fitted surface with no oversized black canvas; decoded image matches surface up to 1600x900, larger bounded cache, debounced resizes.
- Optional native LibVLC 3 player, selected clip start/stop, pause/resume, volume, async orchestration; explicit external FFplay fallback instead of surprise window.
- Installer checks and attempts to install VLC via WinGet, nonfatal if unavailable.
- Linux GUI actual still preview geometry/resize/unavailable VLC graceful recovery; native player lifecycle tested using fake backend only. Windows VLC rendering/audio remain unverified.

## 0.29.0 — Calibration guard
- Quick K/D/A OCR preview at selected frame after calibration; optional profile saved only on successful read.
- Bounded preflight before full OCR / match autosync; broad stats panels rejected and no full video scan when sample reads fail.
- CPU vs GPU OCR check before expensive NVDEC scan; CPU fallback on mismatch.
- Live readable-frame count and kills; local diagnostic 30-second source-resolution video without audio.
- Real supplied single demo HUD screenshot and clean left-HUD synthetic worker / Tk GUI tests. Real expanded HUD and full Windows match pending.

## 0.28.0 — HUD and Studio
- Current Dota left K/D/A region, resolution-normalized, wider fallback on both left and right; local-contrast OCR based on provided HUD screenshot.
- Current results cleared on scan start; old recordings remain in history when no new result found. Cache version incremented.
- Cached nine-slice rounded buttons/cards, dark headings, larger metrics, zebra rows, progress percentage and elapsed time.
- Remove rejected experimental setup launcher EXE; provide Install_or_Update.bat using existing graphical setup wizard.
- User-provided screenshot recognized as 2/0/0 at supplied and rescaled 1080p/1440p. Clean temporal synthetic clip and GUI smoke passed. Complex bright synthetic HUD remains a limitation. See V28_TEST_RESULTS.txt.

## 0.27.0 — Studio / Windows installer
- Native Windows x64 GUI bootstrap and progress installer; Windows-side paired PyInstaller GUI/worker executables with dependency detection, self-test and shortcut creation.
- New black-purple Studio, adaptive cached preview, HUD calibration dialog, K/D/A profile, review sorting/ratings/favorites/rejections, configurable analysis/export and OBS readiness.
- Automatic glyph-assisted HUD discovery, temporal multikill detection, split-digit OCR retry, strict default and separately labelled hybrid evidence.
- Optional GPU decode and real hardware capability probes; CPU fallback, independent worker, persistent settings, improved resizing and analysis cancellation.
- OpenDota match alignment from sufficiently unique independent kill observations, manual fallback.
- Synthetic and Linux UI tests; Windows physical machine / real Dota match not tested. See V27_TEST_RESULTS.txt.

## 0.24.0
- Windows UI recovery: request per-monitor-v2 DPI awareness before creating Tk, with safe fallbacks for older Windows/Tk combinations.
- Debounce top-level window resize/maximize events; defer timeline redraw and preview generation until the window settles. After resize, request a native Win32 full-window redraw to clear stale/black repaint regions.
- Move history, export-catalog and OBS-queue reads (including file-stat checks) off the Tk event thread. Results carry sequence numbers so stale background refreshes cannot overwrite newer filters.
- Add a UI heartbeat watchdog and timing logs for long resize/refresh operations in `pulseclip.log`.
- GUI smoke under Xvfb: repeated maximize-like geometry changes, resize gate, asynchronous history refresh, demo load, rapid seeks, analysis, editing, export and catalog persistence passed. Targeted v0.22/v0.23 regressions: 21/21 passed.
- Important: Xvfb/Linux cannot verify native Windows DWM/Tk rendering or Win32 `RedrawWindow`; the user's Windows machine remains the final validation target. A 300-second full historical test run did not finish in the available execution window; no claim that the entire historical suite passed.

## 0.23.0
- Tk responsiveness: coalesced progress updates, bounded UI event drain, debounced timeline redraw on resize/seek, single serial preview worker, non-blocking FFplay shutdown, bounded in-window log history.
- Fixed adaptive clip floor: 90% of requested duration instead of 65%; expansion cap raised to 160% unless explicit max_clip is set. Default upgraded from 30 to 45 seconds and candidate count from 8 to 20 when prior values were factory defaults.
- Preserve full detected joint-activity episode with 8 s lead-in and 12 s aftermath when no explicit maximum is set.
- Added top-right Dota HUD/kill-feed visual-change candidates, independent of audio peaks; explicitly marked as uncertain and not player-attributed. CLI defaults to 20 candidates, 45-second target and score floor 10; `--no-killfeed` disables the visual scan.
- Added opt-in OpenDota Match ID import for parsed per-player kills_log with slot and recording-time offset. Standard-library HTTP client only; no Steam credentials or API key.
- 13 new v0.23 tests passed; actual Tk GUI smoke passed under Xvfb; existing FFmpeg, settings migration, clip-boundary and sound-reference regressions passed. Full historical suite did not complete within the available run window; Windows 11, physical RTX 5060 Ti, Whisper and real-match precision still require user's machine/real data.

# PulseClip AI — журнал релизов

## 0.22.0
- Optional NumPy global camera translation and uniform exposure correction with residual baseline; GUI enabled by default, CLI opt-in.
- Export pack recovery with private recipe, full output SHA-256 receipts and source fingerprint verification. Refuse unreceipted existing output or legacy packs.
- Full 236 tests passed. Synthetic long-camera-motion regression and real MKV test; interrupted CPU-rendered vertical pack recovery smoke, both 1080×1920/60 files pass QC, first unchanged by SHA-256 and mtime.
- No physical Windows/NVENC or real match verification.

## 0.21.0
- Optional post-mix LUFS measurement and peak-aware bounded gain; QC loudness metrics.
- Zoomable timeline, clip split, redo and source-time caption slicing.
- Portable validated edit project snapshots, safe merge after file relocation, CLI support.
- Multi-reel pack planning and rendering with interruption manifest and catalog entries.
- RAM preview LRU, manual review queue protection, stale history guard, disk-space monitoring.
- Speech confidence gating and nearby setup context; synthetic speech tests only.
- Full 228 tests passed. Real 2-project relocation and 2-reel 1080×1920/60 CPU CLI smoke with measured −15.97/−16.05 LUFS. Windows GUI, physical GPU and real matches pending.

## 0.20.0
- Full joint-activity spans, gap tolerance, target-sized sustained-energy focus and coverage-weighted bonus; no artificial 24-second segmentation.
- Nearby microphone reaction context with in-clip gating and non-duplicated acoustic scoring; explicit heuristic labels.
- Timeline episode/focus spans, review filter, diagnostic coverage, local signals JSON in GUI and CLI.
- Full 198 tests passed; all 8 new tests also passed after the filter update, including real synthetic MKV analysis. Real 17-second 1080×1920/60 H.264/AAC CPU CLI export and QC passed. Artificial 2-hour feature benchmark: 28/28 planted spans and foci. GUI/Windows/actual GPU/real matches pending.

## 0.19.0
- Searchable source archive with status and approved-count filters; preserve selection on refresh.
- Explicit per-source OBS role persistence, including disabled tracks, reset to automatic roles, cross-recording compilation and CLI reuse.
- OCR temporal event grouping across both passes, deduplicated samples, persistent-banner suppression and onset anchoring with logged ignored spans.
- Full 190 tests passed; final updated 6-test suite passed. Synthetic real OCR and 1080×1920/60 CPU CLI compilation/QC passed, including measured saved audio track. GUI/Windows/actual GPU/real matches pending.

## 0.18.0
- Multi-recording compilation directly from original archived matches, exact budget and per-source non-overlap selection, manual ordering and inclusion.
- Independent source roles, consistent stereo AAC including silent inputs, GPU fallback rebuild, source signature checks, separate cross-recording manifest and correctly offset SRT.
- Multi-source catalog migration and search; CLI compilation from saved history.
- Full 184 tests passed, including 7 new tests; real multi-source 1080x1920/60 CPU CLI export and QC passed. NVENC failure simulated; GUI/Windows/real GPU/actual match validation pending.

## 0.17.0
- Optional one-pass high-confidence waveform-copy detection in separate game/mic input; residual analysis, independent original audio unchanged, separate cache and diagnostic counts.
- Word-timed emotional phrase anchors, bounded context protection and no reaction bonus for phrases outside the clip; transcript view trims available words.
- Guard stale GUI source signatures before analysis or export. Audit/timeline feedback for corrected audio and speech anchors.
- Full 176-test run passed; final updated 9-test suite, 12 speech and 11 context regressions passed. Real 1080x1920/60 CPU CLI export and QC passed; GUI/Windows/GPU/real match pending.

## 0.16.0
- Native ttk rounded card/button skin with state-dependent borders and accessible text contrast; font and table refinements.
- Persistent export catalog for manual, queued, montage and CLI MP4 with file-stat status, search, folder/open/copy and explicit full quality inspection.
- Local source-bound bookmark manager, deduplicated CSV/JSON imports, manual hints and persistence across re-analysis and restart.
- Full 167-test suite and separate 7-test update suite passed (one additional test added during full run); real CLI two-MP4 catalog and QC passed. Native GUI smoke skipped without desktop; Windows, GPU and actual match validation pending.

## 0.15.0
- New smart dual composition: motion-compensated bounded horizontal pan above complete overview, manual override.
- Optional neutral titles and channel text, persisted in queued plans; fixed strict export option wiring in GUI.
- Optional embedded chapter marker import for automatic and manual analysis.
- Actual local synthetic 1080p60 NVENC-request/CPU end-to-end render benchmark.
- 161 automated tests passed; real encoded crop/overview/branding and MKV chapter tests, strict smart-dual CLI export with QC. Windows/GPU/real-match validation pending.

## 0.14.0
- Bounded event/speech-aware clip boundary refinement with explicit cut/coverage diagnostics; fixed-length mode unchanged.
- Word-timed partial captions and reuse of available automatic speech after manual clip edits.
- Exact budgeted non-overlapping montage selection, preview plan, optional strongest-first ordering.
- 153 automated tests passed; synthetic context benchmark and actual encoded montage order tests; strict CLI montage and technical inspection. Real-match, Windows and GPU validation pending.

## 0.13.0
- One-pass aligned game/microphone analysis, independent channels and combined envelope extraction; cached, falls back to sequential reads.
- Non-destructive batch exported-media technical inspection, actual complete decode, sampled black/static and silence warnings, JSON report.
- Optional strict pre-publication decoding and minimum free-space guard.
- 142 automated tests passed; real synthetic audio and corrupted-media tests, 10-minute reproducible audio-only benchmark (2.04x in this environment), strict CLI export and QC. Windows/GPU/real-match validation pending.

## 0.12.0
- Optional temporal joint-activity detector and model-free microphone burst candidates, with explicit confidence limitations.
- Explainable score components, review filters and timeline markers.
- Align delayed audio tracks during feature extraction, speech preparation, audio matching, inspection and final render/mix.
- Title-aware OBS track suggestions, corrected two-track fallback, mixed output default for fresh GUI configurations.
- 133 automated tests passed; synthetic hour-long feature benchmark, real MKV timeline and export regression tests, CLI validation. Windows/GPU/real-match validation pending.

## 0.11.0
- Persistent immutable queued export plans, stable output names, per-file SHA-256 receipts and crash recovery.
- Validate completed outputs, full decode for orphaned published results, recreate deleted results and never overwrite altered outputs.
- Persistent queue pause, per-job completion count, graceful close requeues active work.
- Local verified ZIP backup of SQLite history, queue and settings; CLI backup/check and optional full dependency setup.
- 124 automated tests; Windows/GPU/real-match validation pending.

## 0.10.0
- Smart scoring: local contrast, corroboration, persistence, isolated-burst penalty; context-sensitive boundaries.
- Exact cardinality-limited weighted interval selection, explicit marker priority, legacy comparison switch.
- Candidate audit, restore, local JSON and independent annotation evaluation (precision/recall/F1 and coverage).
- Optional NumPy feature calculation with equivalent standard-library path and bounded OCR coverage.
- 120 automatic tests passed; synthetic 1080p60 full video benchmark, CLI evaluation check, pure feature benchmark. Real-match and Windows validation pending.

## 0.9.0
- Per-clip layout and fixed 2-axis crop with actual still preview; persistent and montage-aware.
- Microphone high-pass/compression and optional sidechain ducking; pad short key tracks to clip duration.
- Local 10-second OBS audio track check, duplicate-signal indication, export presets and CLI options.
- 106 automated tests passed, including synthetic actual FFmpeg render/audio validation; Windows/GPU/real-match validation pending.

## 0.8.0
- Conservative OCR event classification, scan region and interval, repeated-overlay consolidation, event anchors and weighting.
- Dual-view vertical composition, per-clip title, caption position and review categories.
- FFprobe verification before export publication; uniform encoder fallback for montage, final timestamp offsets.
- 95 automated tests passed, including synthetic actual OCR and FFmpeg rendering; Windows/GPU/real-match validation pending.

## 0.7.0
- Complete transcript search, clip creation from speech, full-recording SRT, optional local history retention.
- More contextual phrase-based reaction evidence, language selection, progress/cancellation and validated segments.
- Optional hard automatic clip duration and optimal whole-clip montage budget.
- Chunked NumPy reference-sound matching with standard Python fallback; decoder exit timeout.
- 84 tests passed (including simulated Whisper worker); actual Windows, Dota and Whisper model validation pending.

## 0.6.0
- Optional offline reference-audio fingerprint matching; user-provided samples only.
- Activity timeline, review filters and sorting, undo, persistent manual edits.
- Opt-out rejected clips from automated/bulk exports; optional 720×1280 output.
- 72 automated tests passed; actual Dota recording and Windows GPU validation pending.

## 0.5.0
- Persistent manual multi-file batch queue, independent of automatic OBS monitoring.
- Minimum candidate score, local export manifests, source stability verification.
- 62 automated tests, including two-file batch export integration.

## 0.4.0
- Offline JSON event import, source-time alignment and player filtering.
- 2Hz motion features, robust visual-flash suppression, short audio bursts, optional NVDEC/CPU fallback.
- Preview render, window-adaptive still preview, manual caption editor, fade, caption persistence.
- Localized settings, queue pause/removal, malformed settings recovery, logging rotation and process inactivity timeouts.
- 55 automated non-GUI tests; 60s 1080p60 benchmark. GUI smoke test unavailable without a display.

## 0.3.0
- Persistent OBS queue, crash recovery, idempotent retry, local feature cache.
- Ratings, preferences, CSV markers, activity-directed pan, montage, SRT and styling.
- Local Windows EXE build script; no Windows executable built here.
- 40 automated tests.

## 0.2.0
- Ranking profiles, adaptive clip boundaries, favorites, timeline, vertical preview, demo recording.
- Audio mix and subtitle rendering, diagnostics, 26 tests.

## 0.1.0
- Basic desktop studio, FFmpeg import/probe/analyze/export, OBS folder monitoring, OCR/Whisper modules.
- 12 tests.

## 0.26.0 — Studio / personal K/D/A
- Основной запуск новой компактной оболочки с отдельным media worker; старая сохранена в start_legacy.bat.
- Автоматический поиск и ручная калибровка K/D/A, OCR по всей записи, подтверждение последовательных чтений, явная погрешность.
- Импорт выбранного игрока и hero-only kills_log; сохранение каждого обнаруженного убийства и объединение в эпизоды.
- Отмена, коалесцирование статуса, ограниченный предпросмотр, отдельный FFplay, журнал зависаний.
- Отдельный setup_ocr.bat. Подробные ограничения и сценарий теста в новом README.
