# PROJECT_OVERVIEW.md — KPI Tree & What-If Simulator

> **Майстер-довідник проєкту та база для демонстрацій (CEO / бізнес / комісія + CTO / технічні архітектори)**
>
> Джерело істини: гілка `feat/product-ux-and-perf` (2026-12-26) поверх `main` (коміт `0111818`, після мерджу PR #9 `phase/8-experiments`). Усі метрики, шляхи, команди, ADR та таблиці звірені безпосередньо з кодом і збереженими артефактами репозиторію.

---

## Зміст

1. [Суть проєкту (Executive Summary / TL;DR)](#1-суть-проєкту-executive-summary--tldr)
2. [Що вміє система і як це виглядає в UI (Для бізнесу та демо)](#2-що-вміє-система-і-як-це-виглядає-в-ui-для-бізнесу-та-демо)
3. [Доменна універсальність (Zero-Hardcode)](#3-доменна-універсальність-zero-hardcode)
4. [Архітектура та інженерний дизайн (Для CTO і технічних питань)](#4-архітектура-та-інженерний-дизайн-для-cto-і-технічних-питань)
5. [Доказова база та бенчмарки (`E1–E6`)](#5-доказова-база-та-бенчмарки-e1e6)
6. [Як запустити та перевірити локально](#6-як-запустити-та-перевірити-локально)
7. [Мапа репозиторію та навігація по документації](#7-мапа-репозиторію-та-навігація-по-документації)
8. [Чесні обмеження (Known Limitations)](#8-чесні-обмеження-known-limitations)

---

## 1. Суть проєкту (Executive Summary / TL;DR)

**KPI Tree & What-If Simulator** — це локальна метадано-керована аналітична платформа, яка поєднує точну факторну декомпозицію минулих фінансових змін (**LMDI-I** без залишку та історичний аудит **SCD2 Point-in-Time**) і стохастичний симулятор управлінських рішень (**What-If Monte Carlo**, аналітична точка беззбитковості, 2D operating zone, **Backtest Replay**). Кожне число на екрані можна розкрити в **Explain Drawer** аж до формули, підставлених значень, згенерованого SQL, lineage та версії даних. Архітектура побудована без доменного хардкоду: одна й та сама платформа працює як на автопрокаті (`car_rental`), так і на реальних готельних бронюваннях (`hotel_bookings`) виключно через YAML-профілі.

> [!IMPORTANT]
> **Прозорість даних (Modelled vs Real):** пілотний профіль `car_rental` (запуски `S-*`, `M-*`, `L-*`) має мітку **`Synthetic (calibrated)`**, причому в поточному репозиторії всі групи параметрів мають `source: assumed` (`A-007`) — жоден параметр ще не підганявся під реальні файли, щоб не змінити контрольні відповіді та збережені артефакти. Другий профіль `hotel_bookings` (експеримент `E6`) працює на **реальних даних** (**119 390** бронювань, Португалія, 2015–2017). Детальніше: [docs/modelled_vs_real.md](docs/modelled_vs_real.md).

### Бізнес-проблеми та доведений ефект

| Бізнес-проблема | Як вирішує платформа | Доведений ефект (реальні цифри з `main`) |
|---|---|---|
| **Фантомна виручка від брудних даних** | DQ Gate (правила `R01–R10` для `car_rental`, `H01–H10` для `hotel_bookings`), карантин із сирим записом, матеріальність відхилених рядків, DQ Blast Radius | На `S-42-92bad0d5` (`Synthetic (calibrated)`): перехоплено **7 278** дефектних рядків із **249 849** (recall & precision **1.0000**; [e1_events_S-42-92bad0d5.md](experiments/results/e1_events_S-42-92bad0d5.md)). Сума на відхилених рядках — **43 383 014.29 ₴** у 6 275 оцінених рядках (+728 у чужій валюті, +275 без придатної суми; [docs/PROGRESS.md](docs/PROGRESS.md#L128)). При вимкненні всіх правил-помилок (Blast Radius) у KPI просочується **21 287 239.95 ₴** фантомної виручки (**1.5 %** виручки за 36 міс.; [docs/PROGRESS.md](docs/PROGRESS.md#L95)). На реальних готельних даних (`E6`): карантин **717** рядків із **119 390** (**0.601 %**; [e6_hotel_bookings.md](experiments/results/e6_hotel_bookings.md)). |
| **Спотворення минулого через наївні join-и замість SCD2 PIT** | SCD2-версіонування тарифів (`dim_tariffs`), правил витрат (`dim_cost_rules`) та автопарку (`dim_fleet`) із point-in-time приєднанням (`valid_from <= date < valid_to`) | На `S-42-92bad0d5` за 36 міс. (2023–2025, `E2`; [e2_pit_S-42-92bad0d5.md](experiments/results/e2_pit_S-42-92bad0d5.md)): поточні тарифи завищують виручку «за тарифом» на **+96 306 091.24 ₴ (+6.80 %)** (пік 2023-01: **+13.78 %**); поточні правила витрат занижують прибуток на **−88 102 331.85 ₴ (−48.73 %)** (92.69M проти 180.79M ₴; клас `ECON` хибно падає у збиток −1.38M проти +14.80M ₴, **−109.36 %**; пік 2023-01: **−347.16 %**); поточна приналежність автопарку переносить **32 465 200.46 ₴ (2.31 %)** у хибні сегменти по 5 235 бронюваннях 66 авто при незмінному тоталі. На `M-42`: тарифи **+7.15 %**, прибуток **−48.72 %**, флот **1 013 529 029.70 ₴ (2.87 %)** ([e2_pit_M-42-f1f021f5.md](experiments/results/e2_pit_M-42-f1f021f5.md)). |
| **«Чорні скриньки» та нерозкладений залишок** | LMDI-I декомпозиція з двома режимами нулів (`entry_exit` та `delta = 1e-10`), Explain Drawer для кожного числа до SQL та lineage | `E3` (10 000 випадкових сценаріїв; [e3_methods.md](experiments/results/e3_methods.md)): **Laspeyres / Paasche** лишають медіанний залишок **3.04 % / 3.12 %** (макс. `1.19e+03` / `7.88e+03`), **Sequential** залежить від порядку факторів (розмах `7.88e+03`). **LMDI-I** дає макс. відносний залишок **1.51e-15** (`52 µs/виклик`), на `S-42`/`M-42` — **1.95e-16 / 3.67e-16**, на реальних готельних даних (`E6`) — **6.71e-16**. У QA-перевірці **21 508** чисел відповідей пояснюються до власного значення ([docs/PROGRESS.md](docs/PROGRESS.md#L103)). |
| **Неперевірені точкові What-If прогнози** | Векторизований Monte Carlo (**1 000** прогонів) на кластеризованій log-log еластичності, аналітичний break-even, 2D operating zone, прапорець екстраполяції, виявлення невиміряних реакцій, Backtest Replay | Замість одного числа користувач отримує діапазони `[P25; P75]` / `[P2.5; P97.5]`, `P(Δ > 0)` і вердикт стійкості рішення. На `S-42` при ціні `+10 %` система чесно відділяє `ECON` (*Does not pay off*, −2.96M ₴), `PREM` (*Pays off*, break-even −1.01 на межі ДІ) і `SUV` (*Reaction not measured*). **Backtest `E4`** (6 датасетів × 12 міс.; [e4_summary.md](experiments/results/e4_summary.md)): виручка WAPE **2.8–4.9 %** (ціль ≤ 15 % виконана), але прибуток WAPE **65.0–94.1 %** (ціль не виконана — заморожені ставки витрат + тонка маржа). |

---

## 2. Що вміє система і як це виглядає в UI (Для бізнесу та демо)

Інтерфейс побудований у React SPA з **10 маршрутами**, згрупованими у дві зони сайдбару ([web/src/shell/pages.ts](web/src/shell/pages.ts)):

- **Business:** Overview (`/`), KPI Tree & Decomposition (`/tree`), What-If Simulator (`/what-if`), Scenario Comparison (`/scenarios`).
- **Audit & Lab:** SCD2 PIT Audit (`/pit-audit`), Scenario Backtest (`/backtest`), Release Diff (`/releases`), Data Quality & Quarantine (`/quality`), Data Lineage & Schema (`/lineage`), Methods Lab (`/methods`).

У глобальній оболонці: перемикач профілю (`car_rental` / `hotel_bookings`), період `P0 / P1`, вибір метрики, фільтри вимірів (усі синхронізовані з URL для копіювання посилань) та кнопка **Download Executive Report**.

### 2.1 Executive Overview (`/`)
- **Скріншот:** [docs/screens/1-overview.png](docs/screens/1-overview.png)
- **Що бачить користувач:** 4 KPI-картки зі спарклайнами (`Revenue`, `Profit`, `Utilization`, `Margin` для `car_rental`; `Revenue`, `Room nights`, `ADR`, `Cancellation rate` для `hotel_bookings`), криву динаміки, бульбашкову 4-квадрантну матрицю (`Utilization × Margin`: *Stars*, *Volume Trap*, *Underused Potential*, *Laggards* — поділ за медіанами, `A-026`), стислий блок Change Drivers.
- **Яку задачу вирішує:** за 10 секунд показує стан бізнесу між двома періодами та підсвічує сегменти у «пастці завантаженості» (високий `Utilization`, але низька або від'ємна маржа).
- **Що казати на демо:** *«Почніть із матриці квадрантів — тут одразу видно, де високе завантаження не перетворюється на прибуток. Кожне число клікабельне й відкриває SQL-пояснення».*

### 2.2 Data Quality & Trust
- **Data Quality & Quarantine (`/quality`)** — [docs/screens/5-data-quality.png](docs/screens/5-data-quality.png)
  - **Що бачить користувач:** шкала Data Health проти лінії SLA **98 %** (`97.09 %` на `S-42`, бо 3 % дефектів закладені спеціально, `A-034`), баланс рядків (`Passed + Quarantined = Rows in`), Sankey-потік, каталог правил `R01–R10` (порядок `R07 → R10 → R02 → R05 → R04 → R06 → R01 → R03`, попередження `R08`, бізнес-алерт `R09`), панель **фінансової матеріальності відхилених рядків** (**43 383 014.29 ₴** у 6 275 оцінених рядках на `S-42`, 728 у чужій валюті, 275 без придатної суми) та інспектор карантину із сирим записом.
  - **Яку задачу вирішує:** відділяє технічний брак від бізнес-фактів (від'ємна маржа `R09` і знижки `R08` проходять у KPI) і показує «вагу» відкинутих даних у грошах — явно маркуючи, що це *не* втрачена виручка.
  - **Що казати на демо:** *«Жоден рядок не зникає мовчки: баланс сходиться, дефекти в карантині з оригінальним payload, а від'ємна маржа не ховається, щоб не прикрашати прибуток».*
- **DQ Blast Radius на графі Lineage (`/lineage`)** — [docs/screens/8-data-lineage.png](docs/screens/8-data-lineage.png), [docs/screens/8b-blast-radius.png](docs/screens/8b-blast-radius.png)
  - **Що бачить користувач:** інтерактивний граф React Flow (`Raw → Bronze → DQ Gate → Silver → Gold → Metric`), інспектор колонок (типи, `key`, `nullable`, опис), режим **Impact Mode** та перемикачі вимкнення правил-помилок (**Blast Radius**).
  - **Яку задачу вирішує:** показує, *які саме* вузли/метрики постраждають і скільки фантомних грошей потрапить у KPI, якщо вимкнути конкретне DQ-правило. На `S-42` вимкнення всіх правил-помилок пропускає **7 278** рядків і створює **21 287 239.95 ₴** фантомної виручки (**1.5 %** виручки за 36 міс.; правила `R02`, `R04–R07` показують `0 ₴`, бо на синтетиці це скасовані бронювання, `A-009`).
  - **Що казати на демо:** *«Це відповідь на питання CTO "навіщо нам карантин?": вимикаємо правила одним кліком і бачимо 21.3 млн ₴ фантомної виручки та точні зачеплені таблиці».*
- **Release Diff (`/releases`)**
  - **Що бачить користувач:** порівняння живого релізу `analytic.duckdb` з будь-якою з **12** заархівованих попередніх версій місячної вітрини (`GET /api/v1/audit/release-diff`) — вердикт щодо переглянутих закритих місяців, водоспад змін за факторами й розріз по вимірах та сегментах.
  - **Яку задачу вирішує:** контролює «тихі перегляди» вже закритих періодів після повторного завантаження даних.
  - **Що казати на демо:** *«Архів зберігає до 12 попередніх релізів поруч із живим файлом. На свіжій одній публікації демо показує один реліз; пару релізів можна створити на копії через `tests/make_release_pair.py`».*

### 2.3 Historical Accuracy — SCD2 Point-in-Time Audits (`/pit-audit`)
- **Скріншоти:** [docs/screens/4-pit-audit.png](docs/screens/4-pit-audit.png) (тарифи), [docs/screens/4b-pit-audit-costs.png](docs/screens/4b-pit-audit-costs.png) (правила витрат), [docs/screens/4c-pit-audit-fleet.png](docs/screens/4c-pit-audit-fleet.png) (автопарк)
- **Що бачить користувач:** три типи аудитів, оголошені прямо в YAML-профілі (`tariffs`, `costs`, `fleet`), помісячний графік спотворення `Naive − PIT`, таймлайн SCD2-версій та пошук по топ-100 розбіжностях (`A-036`).
- **Яку задачу вирішує:** вимірює ціну «переписування історії», коли аналітика джойнить минулі операції на сьогоднішні довідники:
  - **Tariffs (`S-42`, 36 міс.):** **+96.31M ₴ (+6.80 %)** завищення виручки «за тарифом».
  - **Cost rules (`S-42`, 36 міс.):** **−88.10M ₴ (−48.73 %)** заниження прибутку (змінні витрати **+30.68 %**, постійні **+4.22 %**).
  - **Fleet (`S-42`, 36 міс.):** сумарна виручка бронювань незмінна (**0.00 %**), але **32.47M ₴ (2.31 %)** перетікають між класами та філіями.
- **Що казати на демо:** *«Навіть однаково вірна сума по компанії може бути кривою по сегментах — аудит автопарку це доводить. А для прибутку наївний джойн витрат узагалі робить клас ECON хибно збитковим».*

### 2.4 Zero-Residual Factor Analysis
- **KPI Tree & LMDI-I (`/tree`)** — [docs/screens/2-kpi-tree.png](docs/screens/2-kpi-tree.png)
  - **Що бачить користувач:** бухгалтерський рядок балансу (`P0 + Sum of the effects = P1`) із бейджем `Residual: 0.00`, інтерактивне дерево KPI (2 рівні для простих метрик, 3 рівні для адитивного прибутку `Revenue − Variable − Fixed`), синхронізований LMDI Waterfall, перемикач обробки нульових сегментів (`entry_exit` vs `delta = 1e-10`) та таблиця внесків по сегментах.
  - **Яку задачу вирішує:** розкладає зміну виручки, витрат і прибутку на фактори (`Capacity`, `Utilization`, `Demand mix`, `Price`, `Variable cost rate`, `Fleet mix`, `Overhead rate`) без нерозкладеного залишку.
  - **Що казати на демо:** *«Зверніть увагу на підкреслений баланс і бейдж залишку: сума факторів збігається з фактичною зміною до машинної точності. Наведення на фактор підсвічує відповідний стовпчик на водоспаді».*
- **Change Drivers («What changed» на `/tree` і стисло на `/`)**: рейтинг факторів і топ-3 значень вимірів із чесним застереженням *«accounting split, not a proof of cause»*, швидкий фільтр, перехід у YoY / What-If / Excel. **Спільні фактори (`Capacity`, `Utilization`) не отримують хибного рейтингу локалізації** (`A-053`); що саме змінилося за ними, показує таблиця на Concentration.
- **Factor Bridge (`/tree?view=bridge`)** — [docs/screens/2b-factor-bridge.png](docs/screens/2b-factor-bridge.png): до 36 місяців у режимі MoM (із ланцюговими сумами) або YoY (без підсумовування); кожен крок точно дорівнює `/decomposition` для тієї ж пари.
- **Concentration Treemap (`/tree?view=concentration`)** — [docs/screens/2c-concentration.png](docs/screens/2c-concentration.png): теплокарта концентрації зміни (`total → factor → dimensions`), індекс **HHI**, частка верхньої п'ятої сегментів (`ceil(n/5)`), вердикт **Localized / Systemic** (конвенція `A-050`) та статус **Not located** для спільних факторів. Поруч із `Not located` кнопка *«What changed?»* відкриває компактну таблицю (`shared_factor_breakdown`): як змінилися міри за фактором по кожній філії (для `car_rental` це доступні та орендовані дні). Це зміна самої міри, а не розподіл ефекту.
- **Methods Lab (`/methods`)** — [docs/screens/6-methods-lab.png](docs/screens/6-methods-lab.png): пряме порівняння LMDI-I, Laspeyres, Paasche, Exact Shapley і Sequential за залишком та чутливістю до 24 перестановок (лог-шкала з порогом `1e-12` і міткою `0 (exact)`, `A-038`), плюс зведена таблиця експериментів `E1–E6`.

### 2.5 Decision Support & Risk
- **What-If Simulator (`/what-if`)** — [docs/screens/3-what-if.png](docs/screens/3-what-if.png)
  - **Що бачить користувач:** 4 типи важелів (`Price Δ` по класах, `Fleet Size Δ` по філіях, `Demand Shift Δ` по класах, `Operating Costs Δ` глобальний), картки медіани зміни, віяло невизначеності **Monte Carlo (1 000 прогонів)** (`[P25; P75]` та `[P2.5; P97.5]`), `P(Δ > 0)`, Tornado (`±10 %`, важелі з невиміряною реакцією показані блідо й зі штрихуванням, `†`), таблиця оцінених еластичностей із 95 % ДІ, банер **Extrapolation Risk** (залишковий діапазон `ln P`, `A-022`), попередження про **невиміряні цінові реакції** (`SUV` на `S-42`) та обмеження жорсткої стелі `u_cap = 0.92`.
  - **Яку задачу вирішує:** показує діапазон ризиків замість ілюзорного «одного числа», а seed від хешу важелів не дає віялу «мерехтіти» при русі слайдерів.
- **Decision Robustness (`/what-if`)** — [docs/screens/3b-decision-robustness.png](docs/screens/3b-decision-robustness.png)
  - **Що бачить користувач:** панель *«Does the rate change hold up?»* — точний аналітичний розв'язок **break-even еластичності** (без сітки) на осі поруч із 95 % ДІ.
  - **Конкретний приклад (`S-42`, ціна `+10 %` по всіх класах; [docs/PROGRESS.md](docs/PROGRESS.md#L145)):** `ECON` — *Does not pay off* (break-even `−1.05`, оцінка `−1.51`, `−2.96M ₴`); `COMP` і `VAN` — *Undecided*; `PREM` — *Pays off* (break-even `−1.01` на межі ДІ); `SUV` — *Reaction not measured* (ДІ `−0.40 .. +0.28`, break-even `−1.02`).
  - **Що казати на демо:** *«Система не просто каже "підніміть ціну" — вона показує, за якої еластичності рішення перестає окупатися, і чесно попереджає, де дані не дозволяють зробити висновок».*
- **Goal Seek (`/what-if`, `POST /api/v1/whatif/goal-seek`, `ADR-0024`)**
  - **Що бачить користувач:** «на скільки змінити один важіль, щоб виручка зросла на X % або X ₴». Відповідь містить точне значення, найближчий крок слайдера, попередження про екстраполяцію та стелю завантаженості; кнопка *«Apply to sliders»* переносить її в симулятор.
  - **Чесні відмови:** ціль для прибутку не приймається (прогноз прибутку завеликої похибки, `E4`), ціна з невиміряною реакцією (`SUV` на `S-42`) теж. Якщо ціль недосяжна в межах слайдера, показано досяжний діапазон.
  - **Математика:** точний пошук по опуклих шматках кривої та бісекція, без сітки й випадковості ([src/kpitree/engine/goal_seek.py](src/kpitree/engine/goal_seek.py)).
- **2D Safe Operating Zone (`/what-if`, `POST /api/v1/whatif/surface`)**
  - **Що бачить користувач:** сітка 15×15 точкових оцінок по парі важелів із лінією беззбитковості (`Δ = 0`) та 4 класами надійності (штрихування екстрапольованих/неідентифікованих клітин). Після аудиту клітини чесно називаються *«no loss at the point estimate»*, а не гарантовано «безпечними».
  - **Приклад на `S-42` (`Price ECON × Fleet Kyiv`):** **22 із 225** клітин без втрат за точковою оцінкою, **165** екстрапольовані; при виборі `Price SUV` кожна клітина зі зміною ціни позначається як неідентифікована. Клік по клітині виставляє обидва слайдери та запускає Monte Carlo.
- **Scenario Comparison (`/scenarios`)** — [docs/screens/7-scenario-comparison.png](docs/screens/7-scenario-comparison.png): порівняння до 3 збережених сценаріїв проти бази (90 % dumbbell `[P5; P95]`), мітка `stale` при новій `data_version`, кнопка *«Run again on current data»* (створює `<name> (run N)`, старий сценарій залишається незмінним). Сценарій можна перейменувати й видалити; збережений результат при цьому не змінюється (`A-030`).
- **Scenario Backtest Replay (`/backtest`)** — [docs/screens/9-scenario-backtest.png](docs/screens/9-scenario-backtest.png): ретроспективний прогноз минулого горизонту (на `S-42` — 2025 рік на основі 2023–2024): Actual vs Forecast із 90 % смугою, очікуваним покриттям (**10.8 із 12** поруч із фактичними **3/12** виручки та **4/12** прибутку), WAPE (виручка **4.86 %**, прибуток **71.94 %**), bias і водоспад атрибуції похибки (помилка прибутку **−13.78M ₴** = обсяг **+21.69M** + ціна **−2.67M** + заморожені ставки витрат **−32.80M ₴**).
- **Executive Report (`.xlsx`)** ([web/src/features/report/sheets.ts](web/src/features/report/sheets.ts)): кнопка в шапці формує форматовану книгу з **5 аркушів** (*Summary & Provenance*, *KPIs*, *Change Drivers*, *Decomposition*, *Scenarios* — якщо What-If увімкнений) **суворо з однієї `data_version`**. Сценарії зі старих версій виносяться в окремий блок *«Named without figures»*.

### 2.6 100 % Explainability — Explain Drawer
- **Скріншот:** [docs/screens/hotel_bookings/06_explain_drawer.png](docs/screens/hotel_bookings/06_explain_drawer.png)
- **Реалізація:** [web/src/explain/ExplainDrawer.tsx](web/src/explain/ExplainDrawer.tsx)
- **Що бачить користувач:** кожна цифра через компонент `<Num>` має власний `explain_key`. Клік викликає `GET /api/v1/lineage/explain/{key}`, наживо перераховує значення та показує: **Formula**, **Substituted values**, **How far to trust it**, **Generated SQL** (із прив'язаними `$param` і кнопкою Copy), шари **Lineage**, повний **Key** та **Data version** (із попередженням, якщо дані оновилися після відкриття сторінки).
- **Що казати на демо:** *«У цій системі немає жодної цифри, яку не можна перевірити: клацніть будь-яку суму — отримаєте точну формулу, підставлені значення і SQL, який її порахував».*

---

## 3. Доменна універсальність (Zero-Hardcode)

Будь-який показник форми «добуток факторів, просумований по сегментах» описується універсальною моделлю:

$$V = \sum_{i} \prod_{k} x_{i,k}$$

Фактори, одиниці виміру та міри декларуються в [metrics/registry.yaml](metrics/registry.yaml) — під час завантаження профілю система перевіряє, що ланцюг факторів кожної мультиплікативної метрики коректно телескопується до її міри.

### Порівняння двох активних профілів

| Параметр | `car_rental` ([profiles/car_rental.yaml](profiles/car_rental.yaml)) | `hotel_bookings` ([profiles/hotel_bookings.yaml](profiles/hotel_bookings.yaml)) |
|---|---|---|
| **Дані й мітка** | `Synthetic (calibrated)` (параметри `source: assumed`, `A-007`) | `Real data` (Antonio, de Almeida, Nunes, *Data in Brief*, 2019; 119 390 рядків) |
| **ETL-адаптер** | Повний Medallion (`kpitree-etl run`): снапшоти → SCD2 → proration → batches | Універсальний плоский CSV-адаптер (`kpitree-etl flat`, `ADR-0019`) |
| **Валюта** | `UAH` (`₴`) | `EUR` (`€`, припущення `A-042` — колонки валюти у файлі немає) |
| **Виміри / сегмент** | `class` × `branch` (`BR01..BR09` з містами у `value_labels`, `A-039`) | `hotel` (2) × `room_type` (10) |
| **Метрики й фактори** | `revenue` (`A·U·S_i·P_i`), `variable_costs` (`A·U·S_i·c_i`), `fixed_costs` (`A·a_i·f_i`), адитивний `profit` | `revenue` (`N·S_i·P_i`: Room nights × Room mix × ADR) |
| **DQ-правила** | `R01–R07`, `R10` (error), `R08` (warning), `R09` (alert — від'ємна маржа) | `H01–H05`, `H10` (error), `H06–H09` (warning; 31 930 ідентичних рядків, `A-044`) |
| **`capabilities`** | `scd2_audit: true`, `whatif: true`, `capacity_cap: true` | `scd2_audit: false`, `whatif: false`, `capacity_cap: false` |
| **Аудити / What-If** | 3 SCD2-аудити (`tariffs`, `costs`, `fleet`), 4 важелі What-If, `u_cap: 0.92` | Вимкнено (немає історії тарифів, кількості номерів; ADR ендогенна) |

### Capability Gates (`422 capability_disabled`)
- **Бекенд:** маршрути `audit_pit`, `whatif_simulate`, `whatif_surface`, `whatif_goal_seek`, `whatif_backtest` (і `overview`, якщо блок відсутній у профілі) перевіряють прапорці `capabilities` і повертають **HTTP 422** з машинним кодом `capability_disabled` (підтверджено в [e6_hotel_bookings.md](experiments/results/e6_hotel_bookings.md#L59-L66)).
- **Фронтенд:** `AppShell` читає `/api/v1/meta/schema`; сторінки з вимкненими можливостями показують пояснення з YAML-профілю (`notes.whatif`, `notes.scd2_audit` — див. [docs/screens/hotel_bookings/03_whatif.png](docs/screens/hotel_bookings/03_whatif.png)).

### Докази «0 доменних слів у ядрі»
- **Пошук по коду (`E6`):** запит `hotel|room_type|is_canceled|stays_in|arrival_date` у **190 файлах** `src/kpitree/` і `web/src/` (без тестів, згенерованих типів і генератора синтетики) дав **0 рядків** ([e6_hotel_bookings.md](experiments/results/e6_hotel_bookings.md#L68-L70)).
- **Аналітичне ядро:** для запуску другого домену в `src/kpitree/engine/` змінено **0 рядків** ([docs/audits/phase7_universality_summary.md](docs/audits/phase7_universality_summary.md#L25-L28)).
- **Автоматичний тест у CI:** [web/src/test/domainStrings.test.ts](web/src/test/domainStrings.test.ts) парсить AST усіх `.ts/.tsx` файлів `web/src/` і валить збірку при будь-якому витоку назв міток, ID, міст, DQ-правил або квадрантів із профілю.
- **Чесна оцінка ціни генералізації:** перехід до другого домену одноразово вимагав узагальнення платформи (`+1 295 / −63` рядків Python для плоского адаптера й метаданих, `+125 / −42` рядків Web — [docs/audits/phase7_universality_summary.md](docs/audits/phase7_universality_summary.md#L30-L40)). Наступні плоскі CSV такої ж форми працюють лише через YAML-профіль із будь-якими заголовками: імена нормалізуються до `snake_case`, решту зіставляє `column_mapping` у профілі, а колізії з внутрішніми іменами завантажувача неможливі (`ADR-0019`, колишнє обмеження `M20`).

---

## 4. Архітектура та інженерний дизайн (Для CTO і технічних питань)

### 4.1 Потік даних і шарів системи

```mermaid
flowchart LR
  subgraph SRC["Sources"]
    GEN["Generator (synthetic + ground truth)"]
    CSV["Real CSV (flat_bookings)"]
  end

  GEN --> BR["Bronze (Parquet append-only + lineage)"]
  CSV --> BR
  BR --> DQ{"DQ Gate (R01-R10 / H01-H10)"}
  DQ -- "error" --> Q["Quarantine (payload + rule_code)"]
  DQ -- "valid / warning" --> SV["Silver (UTC, dedup, proration, SCD2)"]
  SV --> GD["Gold Builder (DuckDB batches by vehicle_id, 4 GB limit)"]
  GD --> DB[("analytic.duckdb (gold_kpi_agg, gold_kpi_daily, dims, fact_bookings)")]
  GD --> ARC["Release Archive (up to 12 older monthly tables)"]

  REG["YAML Metadata (profiles/*.yaml + metrics/registry.yaml)"] --> ML["Metrics Layer (SQL generator + allow-list + lineage)"]
  DB -. "read-only" .-> ML
  ARC -. "read-only" .-> ML
  Q -. "read-only" .-> ML

  ML --> ENG["Pure Engine (LMDI-I, baselines, elasticity, Monte Carlo, break-even, goal seek, backtest, concentration)"]
  ENG --> API["FastAPI (/api/v1/*, 23 endpoints, ErrorResponse)"]
  ML --> API
  API <--> ST[("app_state.sqlite (scenarios, batches)")]
  API --> WEB["React 19 SPA (OpenAPI TS types, ECharts, React Flow, Explain Drawer)"]
```

### 4.2 Clean Architecture та контракти шарів
Жорстка ієрархія шарів перевіряється автоматично інструментом **`import-linter`** у `make check-fast` і CI (6 контрактів у [pyproject.toml](pyproject.toml#L82-L132), `ADR-0003`, `ADR-0010`):

1. `kpitree.api`
2. `kpitree.metrics` | `kpitree.etl` *(незалежні сусіди — не імпортують один одного)*
3. `kpitree.quality` | `kpitree.generator` *(незалежні сусіди)*
4. `kpitree.engine` *(чиста математика — заборонені `duckdb`, `polars`, `pyarrow`, `pandas`, `pandera`, `sqlite3`, `fastapi`, `uvicorn`, `httpx`)*
5. `kpitree.contracts` *(чисті декларації схем Arrow/Pandera — заборонені рушії БД, веб-стек, `polars`, `pandas`, `sqlite3`)*
6. `kpitree.common` *(спільні утиліти: підключення DuckDB, хешування, SQL-завантажувач, помилки, налаштування)*

Додаткові заборони: `api` не має доступу до `etl` / `quality` / `generator`; `metrics` і `engine` не залежать від продюсерів даних; продюсери даних (`generator`, `etl`, `quality`) не залежать від `engine`, `metrics` та `api`.

### 4.3 Інженерні гарантії
- **Точність грошей і часу:** `decimal128(12,2)` у Parquet і DuckDB, proration у цілих копійках (`Europe/Kyiv`, метод найбільших залишків), переведення в `float64` відбувається виключно всередині `engine/`. Мітки часу зберігаються в UTC, бізнес-дати (`booking_date`, межі діб 23/24/25 год) — у `Europe/Kyiv`.
- **Детермінізм і `content_hash`:** канонічний потоковий хеш за байтовими потоками колонок у [src/kpitree/common/hashing.py](src/kpitree/common/hashing.py) (`ADR-0012`) не залежить від row groups, чанкінгу чи компресії. ГВЧ — `PCG64` + `SeedSequence` (`ADR-0006`); seed Monte Carlo виводиться з хешу значень важелів і `content_hash`, щоб графік не «мерехтів» при русі слайдерів.
- **Масштабування пам'яті (`ADR-0023`):** побудова Gold виконується батчами по нероздільних діапазонах `vehicle_id` (~5M рядків за замовчуванням) у `TEMP TABLE`, що дало змогу обробити Tier L (61.55M сирих бронювань) із `memory_limit = 4GB` (на Tier L `vehicle_days` не матеріалізується на диск, `ADR-0009`).
- **Конкурентність та атомарність публікації:** API відкриває `analytic.duckdb` виключно в режимі **read-only**, а сценарії й історія батчів живуть у `app_state.sqlite` (`ADR-0008`). ETL пише в `analytic.next.duckdb`, перевіряє цілісність, архівує попередню місячну таблицю (до 12 версій) і виконує `os.replace` із retry (40 × 0.25 с = 10 с для Windows, `ADR-0014`).
- **Кеш обчислень (`ADR-0024`):** кожна модель еластичності оцінюється один раз на `data_version` ([src/kpitree/metrics/cache.py](src/kpitree/metrics/cache.py), до 32 моделей, LRU, потокобезпечно). Відповіді ідентичні до останньої цифри: 550 збережених запитів на `S-42` і на `M-42` порівняно до і після. Перший запит після публікації даних і далі рахує модель.
- **Безпека SQL і єдиний контракт API:** ідентифікатори проходять allow-list YAML-профілю (`ADR-0007`), значення параметрів передаються лише як `$param`. FastAPI публікує **23 маршрути** під `/api/v1/*` ([docs/openapi.json](docs/openapi.json)), типи фронтенду генеруються через `openapi-typescript` у `web/src/api/generated/schema.d.ts` (`ADR-0005`, перевірка дрейфу в CI). Усі помилки мають єдину схему `{code, message, trace_id, details}` без SQL, шляхів ФС і стектрейсів у відповіді ([src/kpitree/api/errors.py](src/kpitree/api/errors.py), `ADR-0017`).

<details>
<summary><strong>Повний список 23 API-ендпоїнтів (<code>/api/v1/*</code>)</strong></summary>

| Method | Path | `operationId` |
|---|---|---|
| `GET` | `/api/v1/health` | `health` |
| `GET` | `/api/v1/meta/schema` | `meta_schema` |
| `GET` | `/api/v1/benchmarks` | `benchmarks` |
| `GET` | `/api/v1/overview` | `overview` |
| `GET` | `/api/v1/decomposition` | `decomposition` |
| `GET` | `/api/v1/decomposition/compare` | `decomposition_compare` |
| `GET` | `/api/v1/decomposition/bridge` | `decomposition_bridge` |
| `GET` | `/api/v1/decomposition/concentration` | `decomposition_concentration` |
| `POST` | `/api/v1/whatif/simulate` | `whatif_simulate` |
| `POST` | `/api/v1/whatif/surface` | `whatif_surface` |
| `POST` | `/api/v1/whatif/goal-seek` | `whatif_goal_seek` |
| `GET` | `/api/v1/whatif/backtest` | `whatif_backtest` |
| `GET` | `/api/v1/whatif/scenarios` | `scenarios_list` |
| `POST` | `/api/v1/whatif/scenarios` | `scenarios_save` |
| `DELETE` | `/api/v1/whatif/scenarios/{scenario_id}` | `scenarios_delete` |
| `PATCH` | `/api/v1/whatif/scenarios/{scenario_id}` | `scenarios_rename` |
| `GET` | `/api/v1/audit/pit` | `audit_pit` |
| `GET` | `/api/v1/audit/release-diff` | `release_diff` |
| `GET` | `/api/v1/quality/summary` | `quality_summary` |
| `GET` | `/api/v1/quality/quarantine` | `quality_quarantine` |
| `GET` | `/api/v1/lineage` | `lineage` |
| `GET` | `/api/v1/lineage/blast-radius` | `lineage_blast_radius` |
| `GET` | `/api/v1/lineage/explain/{key}` | `explain` |

</details>

### 4.4 Tech Stack

| Шар | Технології та версії (`pyproject.toml`, `web/package.json`, `.github/workflows/ci.yml`) |
|---|---|
| **Backend & CLI** | Python `3.12`, FastAPI `>=0.115`, Uvicorn `>=0.30`, Pydantic `>=2.8`, pydantic-settings `>=2.4`, Typer `>=0.29.5`, PyYAML `>=6.0`, `uv` |
| **Storage & ETL** | DuckDB `>=1.1`, Polars `>=1.0`, PyArrow `>=17.0` (Parquet zstd level 3), Pandera `>=0.20`, SQLite (`app_state.sqlite`) |
| **Math & Analytics** | NumPy `>=2.0`, statsmodels `>=0.14` (log-log FE з кластеризованими SE), чистий `kpitree.engine` (LMDI-I, Shapley, Laspeyres, Paasche, Monte Carlo, break-even, goal seek, concentration), Matplotlib `>=3.9` (графіки експериментів) |
| **Frontend** | React `^19.3.1`, TypeScript `5.9.3`, Vite `^8.4.5`, Tailwind CSS `^4.3.5`, Radix UI `1.9.1`, React Router `^7.18.8`, TanStack Query `^5.108.9`, ECharts `6.1.0`, `@xyflow/react` `13.1.0`, ExcelJS `4.4.0`, Lucide React, `@fontsource/ibm-plex-*`, `openapi-typescript` `^7.13.0` |
| **Testing & QA** | `pytest` `>=8.3`, `pytest-cov`, `hypothesis` `>=6.110`, `httpx` `>=0.27`, Vitest `^5.1.2`, Testing Library, Playwright `^1.66.1`, `@axe-core/playwright` `4.14.1` |
| **Static Analysis & CI** | `ruff`, `mypy --strict`, `import-linter` (6 контрактів), `actionlint`, `pre-commit`, ESLint `^10.17.0`, Prettier `^3.10.3`, GitHub Actions (3 джоби: `python`, `web`, `e2e`) |

### 4.5 Індекс ключових архітектурних рішень (`docs/adr/`)

Усі **24 ADR** мають статус `accepted` (`ADR-0009` частково замінений `ADR-0023`):

| ADR | Короткий зміст рішення |
|---|---|
| [ADR-0001](docs/adr/0001-storage.md) | Формати зберігання: Parquet (zstd) для raw/bronze/silver, DuckDB для gold, SQLite для стану, `decimal128(12,2)` для грошей |
| [ADR-0002](docs/adr/0002-package-layout.md) | Єдиний інстальований пакет `src/kpitree/` із 8 підпакетами |
| [ADR-0003](docs/adr/0003-layering.md) | Ієрархія шарів і чистота `engine/`, контроль через `import-linter` |
| [ADR-0004](docs/adr/0004-scd2-from-snapshots.md) | Виведення SCD2 із денних снапшотів і логів подій із перевіркою проти ground truth |
| [ADR-0005](docs/adr/0005-generated-api-contract.md) | Згенерований OpenAPI-контракт (`docs/openapi.json` → `web/src/api/generated/`) із перевіркою дрейфу |
| [ADR-0006](docs/adr/0006-determinism.md) | Детермінізм: `PCG64`, `SeedSequence`, іменовані потоки ГВЧ, відтворюваність |
| [ADR-0007](docs/adr/0007-metrics-layer.md) | Метадано-керований шар метрик (`registry.yaml` + allow-list у SQL) |
| [ADR-0008](docs/adr/0008-state-and-concurrency.md) | Read-only DuckDB для API, окремий `app_state.sqlite` для сценаріїв |
| [ADR-0009](docs/adr/0009-no-vehicle-days-at-tier-l.md) | Не матеріалізувати `vehicle_days` на Tier L *(спосіб обчислення замінено `ADR-0023`, відмова від зберігання чинна)* |
| [ADR-0010](docs/adr/0010-contracts-purity.md) | Чистота `kpitree.contracts` (дозволені PyArrow/Pandera лише як словник типів) |
| [ADR-0011](docs/adr/0011-erlang-b-fluid-model.md) | Блокування Erlang-B у флюїдній моделі генератора |
| [ADR-0012](docs/adr/0012-content-hash.md) | Потоковий layout-незалежний `content_hash` для Arrow/Parquet |
| [ADR-0013](docs/adr/0013-incremental-bronze-global-dq.md) | Інкрементальний append-only bronze та глобальна перебудова DQ/silver із усього bronze |
| [ADR-0014](docs/adr/0014-publish-retry-on-windows.md) | Атомарний `os.replace` для `analytic.duckdb` із retry на Windows |
| [ADR-0015](docs/adr/0015-factor-ratios-and-additive-profit.md) | Фактори як відношення мір, адитивний прибуток, маршрутизація по місячному/денному шарах |
| [ADR-0016](docs/adr/0016-whatif-model.md) | Модель What-If (FE log-log, жорсткий `u_cap`, структура Monte Carlo) |
| [ADR-0017](docs/adr/0017-api-conventions.md) | Конвенції API: `Num`, `explain_key`, `ErrorResponse`, контентна `data_version` |
| [ADR-0018](docs/adr/0018-frontend-architecture.md) | Архітектура фронтенду: профільний UI, стан у URL, обгортка графіків, дизайн-токени |
| [ADR-0019](docs/adr/0019-second-domain-flat-ingest.md) | Другий домен: плоский CSV-адаптер та винесення локалізації/валюти у профіль |
| [ADR-0020](docs/adr/0020-post-phase7-scope-and-pit-audit-kinds.md) | Три типи PIT-аудитів (тарифи, правила витрат, автопарк), Change Drivers, Bridge, Decision Robustness |
| [ADR-0021](docs/adr/0021-data-trust-report-release-diff.md) | Матеріальність DQ у грошах, Executive Report `.xlsx`, архів 12 релізів і Release Diff, прапорець `unmeasured` |
| [ADR-0022](docs/adr/0022-visual-analytics-suite.md) | Visual analytics suite: DQ Blast Radius, 2D Operating Zone, Concentration Treemap, Scenario Backtest |
| [ADR-0023](docs/adr/0023-gold-in-batches-of-vehicles.md) | Побудова Gold батчами по `vehicle_id` на всіх tier у межах 4 GB DuckDB |
| [ADR-0024](docs/adr/0024-goal-seek-and-model-cache.md) | Goal Seek лише для виручки та один обмежений кеш моделей на `data_version` |

---

## 5. Доказова база та бенчмарки (`E1–E6`)

Усі результати збережені в JSON + Markdown із командою, комітом та датованими копіями в `experiments/results/history/`. Згенеровано **7 графіків** (`.png` і `.svg`) у [experiments/results/figures/](experiments/results/figures/).

### 5.1 Зведена таблиця експериментів `E1–E6`

| Експ. | Питання | Дані | Ключовий результат | Ціль KB | Статус | Артефакти |
|---|---|---|---|---|---|---|
| **E1** | Відновлення закладених подій `G1–G7` і дефектів `R01–R07` | Synthetic (`S-42`, `M-42`) | **DQ:** recall і precision **1.0000** (`7 278/7 278` на S, `179 391/179 391` на M). **Події:** знак правильний **6/6**; похибка `<= 2 %` від `\|ΔV\|` для **2/6** на S (`G1` 1.20 %, `G4` 1.73 %) і **1/6** на M (`G1` 0.39 %); відносно `\|effect\|` — **1/6** на S (`G7` 1.78 %) і **2/6** на M (`G1` 1.05 %, `G7` 1.06 %). `G2`/`G3` позначені *not located* (`A-053`). | DQ ≥ 99 % (**PASS**); події ≤ 1–2 % (**FAIL**) | `PARTIAL` | [S-42](experiments/results/e1_events_S-42-92bad0d5.md), [M-42](experiments/results/e1_events_M-42-f1f021f5.md) |
| **E2** | Спотворення історії при наївному join замість SCD2 PIT | Synthetic (`S-42`, `M-42`, 36 міс.) | **`S-42`:** тарифи **+6.80 %** (`+96 306 091.24 ₴`), правила витрат (прибуток) **−48.73 %** (`−88 102 331.85 ₴`), флот **32 465 200.46 ₴ (2.31 %)** перенесено між сегментами. **`M-42`:** тарифи **+7.15 %**, прибуток **−48.72 %**, флот **1 013 529 029.70 ₴ (2.87 %)**. Перехресна перевірка з ground truth — до копійки. | Ціль KB не задана (аудит) | `PASS` | [S-42](experiments/results/e2_pit_S-42-92bad0d5.md), [M-42](experiments/results/e2_pit_M-42-f1f021f5.md) |
| **E3** | Залишок і незалежність від порядку факторів: LMDI vs альтернативи | 10 000 випадкових сценаріїв + `S-42` / `M-42` | **LMDI-I:** max відн. залишок **`1.51e-15`** (обидва режими), max розмах по 24 перестановках **`2.49e-15`**, медіана **`52 µs`/виклик** (`72 µs` у `delta`), телескопування **`2.19e-16`**. **Laspeyres / Paasche:** медіанний залишок **3.04 % / 3.12 %** (макс. `1.19e+03` / `7.88e+03`). **Shapley:** max залишок `2.96e-13`, `106 µs`. **Sequential:** розмах `7.88e+03`. На `S-42` / `M-42` (472 розклади): **`1.95e-16`** / **`3.67e-16`**. | LMDI ≤ `1e-9` | `PASS` | [e3_methods.md](experiments/results/e3_methods.md) |
| **E4** | Якість What-If прогнозу (24 міс. навчання → 12 міс. тест) | Synthetic (6 датасетів: `S-42`, `M-42`, `S-1..S-4`) | **Виручка WAPE:** **2.8–4.9 %** (`S-42`: **4.86 %**; повтор минулого року без моделі: **3.8–5.3 %**). **Прибуток WAPE:** **65.0–94.1 %** (`S-42`: **71.94 %**; повтор минулого року: **89.8–120.9 %**). **Покриття 90 % ДІ:** **32/72** виручка і **22/72** прибуток (очікувано **64.8**). Оцінка еластичностей (`S-42`; [whatif_S-42-92bad0d5.md](experiments/results/whatif_S-42-92bad0d5.md)): **4/5** класів у 95 % ДІ (поза межами `SUV`). | WAPE ≤ 15 %: виручка **PASS**, прибуток **FAIL** | `PARTIAL` | [e4_summary.md](experiments/results/e4_summary.md), [S-42](experiments/results/e4_backtest_S-42-92bad0d5.md) |
| **E5** | Масштабування ETL та HTTP API latency (Tier S / M / L) | Synthetic (`S-42`, `M-42`, `L-42`, 1 машина) | **Tier L (61 554 738 сирих бронювань):** ETL **1 795.6 s (~30 хв)**, пік RAM **4 690 MiB**, spill **32 150 MiB (~31.4 GiB)**, усі ground-truth перевірки `pass`, `decomposition` p95 **87 ms**, `whatif_simulate` p95 **272 ms**, **3/8** цільових ендпоїнтів > 500 ms (`bridge` **742**, `backtest` **1 100**, `blast_radius` **530 ms**). **S і M:** усі цілі виконано. | Робота на L (так), 500/300 ms: S/M **PASS**, L **3 промахи** | `PARTIAL` | [e5_table.md](experiments/results/e5_table.md), [L-42](experiments/results/e5_scale_L-42-a4634ac0.md) |
| **E6** | Універсальність ядра на реальних даних іншого домену | **Real data** (`hotel_bookings`, 119 390 рядків) | 222 розклади виручки: max відн. залишок **`6.71e-16`** (макс. абс. `6.98e-10 €`), 24-міс. ланцюг **`3.70e-17`**, HTTP p95 **`20.6 ms`**, карантин **717** рядків (**0.601 %**, Health Score **99.40 %**), **4/4** вимкнені ендпоїнти повертають HTTP **422 `capability_disabled`**, **0** доменних слів у 190 файлах `src/kpitree` і `web/src`. | Залишок 0 (**PASS**), 0 хардкоду (**PASS**) | `PASS` | [e6_hotel_bookings.md](experiments/results/e6_hotel_bookings.md) |

### 5.2 Деталізація масштабування `E5` (S / M / L)

Дані з [e5_table.md](experiments/results/e5_table.md), [e5_scale_S-42-92bad0d5.md](experiments/results/e5_scale_S-42-92bad0d5.md), [e5_scale_M-42-f1f021f5.md](experiments/results/e5_scale_M-42-f1f021f5.md), [e5_scale_L-42-a4634ac0.md](experiments/results/e5_scale_L-42-a4634ac0.md) (Windows 11, 16 CPU, 31 904 MiB RAM, DuckDB `memory_limit=4GB`, 4 threads):

| Tier | Сирі бронювання | Gold клітин | ETL, s | Батчів Gold | ETL пік RAM, MiB | Spill, MiB | `decomposition` p50/p95, ms | `whatif_simulate` p50/p95, ms | `bridge` p50/p95, ms | `backtest` p50/p95, ms | `blast_radius` p95, ms | API пік RAM, MiB | Промахи цілей |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **S** | 249 849 | 1 620 | **3.6** | 1 | 714 | 0 | 24 / 28 | 56 / 60 | 127 / 136 | 113 / 121 | 35.5 | 339 | немає |
| **M** | 6 159 103 | 4 500 | **110.4** | 11 | 4 192 | 3 245 | 34 / 42 | 111 / 115 | 303 / 322 | 358 / 386 | 137.4 | 454 | немає |
| **L** | 61 554 738 | 10 800 | **1 795.6** | 105 | 4 690 | 32 150 | 53 / 87 | 245 / 272 | 717 / 742 | 1 053 / 1 100 | 530.4 | 849 | `bridge`, `backtest`, `blast_radius` |

Таблиця описує код до гілки `feat/product-ux-and-perf`. Після оптимізації (100 теплих запитів, p50/p95, ms; `experiments/results/history/`, `*_20261226T15*` до і `*_20261226T16*` після):

| Ендпоїнт | `S-42` до | `S-42` після | `M-42` до | `M-42` після |
|---|---|---|---|---|
| `backtest` | 124.9 / 132.8 | **65.3 / 68.8** | 355.1 / 363.8 | **130.5 / 136.5** |
| `bridge` | 129.6 / 137.2 | **52.7 / 54.8** | 300.5 / 314.4 | **85.8 / 89.5** |
| `blast_radius` | 33.2 / 35.5 | **21.5 / 22.8** | 123.6 / 135.6 | **22.7 / 24.2** |
| `goal_seek` (новий) | — | 30.3 / 32.3 | — | 43.7 / 46.7 |

Tier L після оптимізації не перемірювався: `data/bench` видалено.

*Окремий замір Release Diff із 12 архівами на Tier S:* медіана **285.1 ms**, p95 **295.3 ms** < 500 ms ([api_latency_S-42-92bad0d5_releases12.md](experiments/results/api_latency_S-42-92bad0d5_releases12.md)). *Динаміка пам'яті API за 10 раундів по 200 запитів:* відсутність витоку (`+1.04`, `−1.23`, `−1.64 MiB/раунд` на S / M / L відповідно).

### 5.3 Статус якості, тестів та останнього аудиту
- **`make check` (2026-12-26, [docs/PROGRESS.md](docs/PROGRESS.md#L26)):** **1 399** тестів `pytest` passed, **622** тести `Vitest` passed (32 файли), `ruff`, `mypy --strict`, `import-linter` (6 контрактів), `actionlint`, `tsc`, ESLint, Prettier — чисто.
- **Збірка фронтенду:** `pnpm --dir web build` — успішно (основний бандл ~2 015 kB raw, ~652 kB gzip; [docs/PROGRESS.md](docs/PROGRESS.md#L26)).
- **E2E + WCAG AA (`Playwright + @axe-core/playwright`, [docs/PROGRESS.md](docs/PROGRESS.md#L27)):** на копії `S-42` — **108 passed, 4 skipped**; на Tier T — **111 passed, 1 skipped**; **0 порушень axe** (перевірки заголовків і фокусу маршрутів, 320 / 375 px без горизонтального скролу, контраст штрихування, один tab-stop для графу lineage у `web/e2e/a11y.spec.ts`).
- **Останній повний системний аудит** ([docs/audits/full_system_audit_post_expansion.md](docs/audits/full_system_audit_post_expansion.md), 8 незалежних агентів, 2026-12-24): знайдено `0 CRITICAL, 2 HIGH, 11 MEDIUM, 54 LOW`; після фіксів PR #8 (`946b381`) залишилося **`0 CRITICAL, 0 HIGH, 1 MEDIUM` (Docker, Phase 9)**.
- **CI (GitHub Actions, [.github/workflows/ci.yml](.github/workflows/ci.yml)):** 3 джоби (`python`, `web` із перевіркою дрейфу `web/src/api/generated`, `e2e` на Tier T + фікстура `hotel_bookings`).

---

## 6. Як запустити та перевірити локально

### Передумови
`uv` (автоматично ставить Python `3.12`), Node `>= 22.12`, `pnpm 12`, GNU Make (на Windows — запускати з Git Bash) та Git. Усі змінні середовища за замовчуванням описані в [.env.example](.env.example). Застосунок не має автентифікації і призначений лише для `localhost`. Цілі `Makefile` тримають кеші та тимчасові файли всередині `.claude-tmp/` (на диску проєкту, не на `C:`).

### Основні команди ([Makefile](Makefile), [web/package.json](web/package.json))

```bash
# 1. Встановлення залежностей, генерація даних, ETL та запуск
make setup                                         # uv sync --all-groups, pnpm install, pre-commit
make data TIER=S                                   # raw + ground truth (seed 42; доступні T|S|M|L)
make etl TIER=S                                    # raw -> bronze -> silver -> gold + verify (STEP=quarter)
make run                                           # API (:8000) + Web (:5173); або make run-api / make run-web

# 2. Другий профіль на реальних даних (CSV не входить у репозиторій)
make e6 HOTEL_CSV=path/to/hotel_bookings.csv       # плоский ETL + експеримент E6, потім перемкніть профіль у шапці

# 3. Перевірка якості коду, типів, шарів і тестів
make check-fast                                    # ruff, actionlint, mypy, import-linter, pytest -m "not slow"
make check                                         # повний набір CI: Python + web-check (tsc, eslint, prettier, vitest)
pnpm --dir web build                               # production-збірка Vite + перевірка TS
pnpm --dir web exec playwright install chromium    # одноразово перед першим make e2e
make e2e                                           # Playwright + axe (усі сторінки)

# 4. Відтворення експериментів та контрактів API
make bench                                         # latency усіх ендпоїнтів на опублікованій БД
make experiments TIER=S                            # E1-E4 + whatif_check на опублікованому S-42
make experiment-data                               # додаткові 5 датасетів: M-42 та S-1..S-4
make experiments-all                               # повний набір E1-E4 (як у таблиці розділу 5) + figures
make e5 TIER=S REPEATS=5                           # бенчмарк E5 у data/bench (також M та L)
make e5-table                                      # зведена таблиця E5 (S / M / L)
make figures                                       # перемалювати 7 графіків у experiments/results/figures/
make openapi                                       # перегенерувати docs/openapi.json
make api-types                                     # перегенерувати web/src/api/generated/schema.d.ts
```

> [!WARNING]
> **Поточний стан Docker:** файли [Dockerfile](Dockerfile) та [docker-compose.yml](docker-compose.yml) — це **скелети Phase 0**, і команда `docker compose up` зараз **не працює** (в образ не копіюються `profiles/`, `metrics/` та `experiments/results/`, не збирається `web/`, немає healthcheck і `.dockerignore`; аудит `A7-03`, `A8-05`). Повноцінна контейнеризація запланована на **Phase 9 (Hardening)**.

---

## 7. Мапа репозиторію та навігація по документації

### Структура папок

```text
.
├── src/kpitree/
│   ├── common/          # Налаштування, DuckDB-пул, hashing.py (ADR-0012), releases.py, помилки
│   ├── contracts/       # Чисті Arrow-схеми та каталог DQ-правил R01-R10 (ADR-0010)
│   ├── generator/       # Синтетичний генератор T/S/M/L (Erlang-B, події G1-G7, дефекти R01-R07)
│   ├── quality/         # DQ Gate (SQL rules.sql), Pandera-контракти для Polars
│   ├── etl/             # Medallion ETL (bronze, scd2, silver, gold batches, flat.py, publish)
│   ├── engine/          # Чиста математика: LMDI, baselines, elasticity, whatif, goal_seek, backtest, concentration
│   ├── metrics/         # YAML->SQL генератор, Explain, drivers, bridge, blast, surface, goal_seek, cache, release_diff
│   └── api/             # FastAPI (/api/v1/*, 23 маршрути), сценарії SQLite, ErrorResponse
├── web/
│   ├── src/
│   │   ├── api/         # Клієнт, React Query хуки, generated/schema.d.ts (не редагувати вручну)
│   │   ├── explain/     # ExplainDrawer (формула, значення, SQL, lineage)
│   │   ├── features/    # Модулі 10 сторінок + executive report (.xlsx)
│   │   ├── shell/       # AppShell, Sidebar, FilterBar, CapabilityGate, URL state
│   │   └── test/        # Setup і AST-тест domainStrings.test.ts
│   └── e2e/             # 15 Playwright-специфікацій (включно з a11y.spec.ts)
├── profiles/            # YAML-профілі доменів (car_rental.yaml, hotel_bookings.yaml)
├── metrics/             # Універсальний реєстр мір, факторів і метрик (registry.yaml)
├── experiments/         # Скрипти E1-E6, api_latency.py, whatif_check.py, figures.py + results/
├── tests/               # pytest (api, engine, etl, generator, metrics, contracts, hooks, fixtures)
├── docs/                # База знань, ADR (0001-0024), аудити, openapi.json, скріншоти
├── .github/workflows/   # GitHub Actions CI (ci.yml)
├── data/                # Runtime-дані (git-ignored): raw/, bronze/, silver/, gold/analytic.duckdb
├── app_state/           # Runtime-стан (git-ignored): app_state.sqlite
├── Makefile             # Єдиний інтерфейс команд розробки, ETL, експериментів і тестів
├── pyproject.toml       # Python-залежності, ruff, mypy strict, pytest, import-linter
├── Dockerfile           # Скелет Phase 0 (фіналізація у Phase 9)
├── docker-compose.yml   # Скелет Phase 0 (фіналізація у Phase 9)
└── README.md            # Стислий публічний вступ (не змінювався)
```

### Швидка навігація по документації

| Документ | Для чого відкривати |
|---|---|
| [docs/KNOWLEDGE_BASE.md](docs/KNOWLEDGE_BASE.md) | Що саме будувати (українською): обсяг, математика, сторінки, експерименти `E1–E6`, Definition of Done |
| [docs/PROGRESS.md](docs/PROGRESS.md) | Повний журнал фаз, комітів, тестів, рішень гейтів і відкритих пунктів |
| [docs/modelled_vs_real.md](docs/modelled_vs_real.md) | Чесна таблиця, що в системі модельоване (`assumed`), а що реальне, + ліцензії джерел |
| [docs/known_limitations.md](docs/known_limitations.md) | Офіційний реєстр відомих і прийнятих обмежень (включно з результатами аудитів і Phase 8) |
| [docs/assumptions.md](docs/assumptions.md) | Припущення `A-001` .. `A-053` із обґрунтуванням і статусами рішень |
| [docs/data_dictionary.md](docs/data_dictionary.md) | Словник усіх таблиць і колонок, автоматично згенерований із контрактів |
| [docs/openapi.json](docs/openapi.json) | Зафіксований OpenAPI-контракт API |
| [docs/adr/](docs/adr/) | Повні тексти рішень `ADR-0001` .. `ADR-0024` |
| [docs/audits/full_system_audit_post_expansion.md](docs/audits/full_system_audit_post_expansion.md) | Останній повний системний аудит (8 агентів) і статус усіх фіксів |
| [docs/audits/phase7_full_system_audit.md](docs/audits/phase7_full_system_audit.md) | Первинний аудит Phase 7 |
| [docs/audits/phase7_universality_summary.md](docs/audits/phase7_universality_summary.md) | Підсумок перевірки універсальності на `hotel_bookings` (`E6`) |
| [docs/screens/](docs/screens/) | Актуальні скріншоти UI для `car_rental` і `hotel_bookings/` |
| [experiments/results/](experiments/results/) | Усі збережені JSON/Markdown-звіти, датований `history/` і 7 графіків у `figures/` |

---

## 8. Чесні обмеження (Known Limitations)

Повний перелік — у [docs/known_limitations.md](docs/known_limitations.md). Нижче — ключові моменти, щоб упевнено відповідати на складні запитання на захисті або техрев'ю:

1. **Синтетичний пілот без реального калібрування (`A-007`):** параметри `car_rental` мають `source: assumed`. Висновки `E1`, `E2` і `E4` доводять коректність методів *усередині моделі*, а не описують реальну компанію чи ринок України. Алгебра LMDI (`E3`, `E6`) тримається загально.
2. **Неточність прогнозу прибутку What-If (`E4`, `A1-03`, `A1-05`, `A-025`):**
   - **WAPE прибутку 65.0–94.1 %** (проти цілі 15 %): модель тримає ставки витрат базового року, а прибуток є малою різницею великих сум (абсолютна похибка прибутку на `S-42` = 5.0 % від виручки). Використовувати прибуткові числа What-If варто для *порівняння сценаріїв на одній базі*, а не як точний річний прогноз.
   - **Завузькі 90 % інтервали:** фактичне покриття **32/72** (виручка) і **22/72** (прибуток) замість очікуваних **64.8**, бо ДІ охоплює лише невизначеність еластичності та місячний шум, але не структурні зсуви.
   - **Жорстка стеля завантаженості `u_cap = 0.92`:** нижче неї зменшення флоту не втрачає попит (`Fleet −30 %` на `S-42` виглядає як `+82.86M ₴` чистого прибутку — верхня межа, не реальний оптимум).
   - **Зміщена еластичність `SUV`:** закладений зсув попиту `G4` після `G1` зміщує оцінку `SUV` до `−0.061` (справжня `−0.90`), тож Tornado ранжує цей важіль за точковою оцінкою, але позначає його як невиміряний (`unmeasured`, `A1-08`), а Goal Seek для нього відмовляє.
3. **E1 не досягає цілі 1–2 % від `|ΔV|` (`A-018`, `A-053`):** знак правильний для 6/6 подій, але при компенсації факторів знаменник `|ΔV|` малий, що роздуває відносну похибку (наприклад, `G2` на Tier M: 4.9 % від `|effect|`, але 152.2 % від `|ΔV|`). Частина відхилення — систематична (реалізоване проти очікуваного техобслуговування). Спільні фактори (`Capacity`, `Utilization`) не локалізуються по сегментах без фільтра.
4. **Tier L і тестове середовище:** на 61.55M сирих бронювань **3/8** цільових ендпоїнтів перевищують 500 ms p95 (`bridge` 742 ms, `backtest` 1 100 ms, `blast_radius` 530 ms). Це цифри до оптимізації `ADR-0024`; на Tier L її не перевіряли, бо `data/bench` видалено. `E5` на великому реальному файлі **Evo** не проводився (непідтверджена ліцензія). На машині замірів помічено ознаки нестабільності RAM (6 000 MT/s при базі 4 800 MT/s: поодиноке бітове розходження запиту та збої `0xC0000005`), тому після тесту пам'яті таймінги `E5` варто перезапустити (самі збережені числа захищені ground-truth перевірками та повторними `content_hash`).
5. **Локальність, стан і конкурентність:** немає автентифікації (`localhost` only); видалення збереженого сценарію незворотне (`A-030`); `Release Diff` бачить історію лише з першої публікації нових даних після 2026-12-24 (місячна таблиця, до 12 архівів); заміна файлу на Windows потребує короткої паузи між запитами (retry 10 с, `ADR-0014`), а паралельний запуск двох `make etl` конфліктує за тимчасовий файл (`M10`).
6. **Плоскі CSV і `make data`:** новий читач CSV перевірено на тестовій фікстурі (той самий `content_hash`), але `E6` на повному реальному файлі з ним не повторено: файлу немає на цьому комп'ютері. `make data` ігнорує `KPITREE_DATA_DIR` (треба передавати `--out` безпосередньо в `kpitree-gen generate`).
7. **Docker (Phase 9):** контейнеризація не завершена; `docker compose up` на поточному `main` не запуститься (`A7-03`, `A8-05`).
