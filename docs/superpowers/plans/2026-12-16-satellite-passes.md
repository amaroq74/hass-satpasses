# Satellite Passes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Home Assistant integration that lists the next N amateur satellite passes above a chosen peak elevation and sends one alert before each good one.

**Architecture:** Pure Python modules parse orbital data, predict passes and decide alerts. A thin Home Assistant layer fetches and stores data, runs predictions in the executor through a coordinator, and exposes sensors, forms, repairs and notifications.

**Tech Stack:** Python 3.14, Home Assistant, Skyfield 1.55 (brings sgp4), `probatio` (HA's validation library; not voluptuous), pytest-homeassistant-custom-component 0.13.375, ruff.

**Spec:** `docs/superpowers/specs/2026-12-16-satellite-passes-design.md`

## Global Constraints

- Home Assistant 2026.10.4 or later; Python 3.14.2+.
- Domain `satpasses`; all integration code in `custom_components/satpasses/`.
- Runtime requirement: exactly `skyfield==1.55`.
- AOS and LOS are always at 0°, whatever the elevation settings.
- `elements.py`, `predictor.py` and `alerts.py` import nothing from `homeassistant` and do no network access.
- Skyfield work (including building the timescale) runs in the executor.
- No test uses the network. Never commit the owner's coordinates; tests use 40.0, -100.0, 500 m.
- All datetimes are timezone-aware UTC internally.
- Send no location or personal details to any service.
- License GPLv3. Commit at the end of each task; do not push.

## Review Focus

1. **Re-entered satellite:** Skyfield returns no events and no error. Expect a "no usable data" repair, not a silent absence. (Task 2, Task 4)
2. **AMSAT returns a web page or empty body with HTTP 200:** treat as a failed download and keep the saved data. (Task 1, Task 3)
3. **Notification target without title support:** HA drops the title, which holds the satellite name. Expect the name in the body instead. (Task 6)
4. **Home Assistant starts inside a lead window before the phone app has loaded:** wait until HA has started, then send. (Task 6)
5. **Satellite removed from tracking but still in the "notify for" subset:** it must be pruned, and an emptied subset means all tracked. (Task 5)

## File Structure

| File in `custom_components/satpasses/` | Responsibility |
|---|---|
| `manifest.json`, `const.py` | Metadata; domain, option keys, defaults, URLs |
| `elements.py` | `ElementSet`; parse and merge orbital data |
| `predictor.py` | `Station`, `Pass`; predict and list passes |
| `orbital_data.py` | Download from AMSAT/SatNOGS; save and load |
| `coordinator.py`, `__init__.py` | Refresh cycle, timers, repairs; entry lifecycle |
| `sensor.py`, `diagnostics.py` | Entities; redacted diagnostics |
| `config_flow.py`, `translations/en.json` | Setup and options forms; all user-facing text |
| `alerts.py` | Pure alert decisions and message text |
| `notifier.py` | Timing, sending and remembering alerts |

Tests mirror these as `tests/test_<module>.py`. Fixtures live in `tests/conftest.py` and `tests/fixtures/nasabare.txt`.

Development setup, once: `python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt`.

---

### Task 1: Project skeleton and orbital data parsing

**Files:**
- Create: `.gitignore`, `LICENSE` (GPLv3 text), `requirements_test.txt`, `pyproject.toml`, `custom_components/__init__.py`, `custom_components/satpasses/{__init__.py,manifest.json,const.py,elements.py}`, `tests/__init__.py`, `tests/conftest.py`, `tests/fixtures/nasabare.txt`
- Test: `tests/test_elements.py`

**Interfaces:**
- Produces, in `elements.py`:
  - `@dataclass(frozen=True, slots=True) class ElementSet`: `norad_id: int`, `name: str`, `line1: str`, `line2: str`, `epoch: datetime`; `as_dict() -> dict[str, Any]`; `classmethod from_dict(data: dict[str, Any]) -> ElementSet`
  - `class ElementParseError(ValueError)`
  - `make_element_set(name: str, line1: str, line2: str) -> ElementSet`
  - `parse_amsat(text: str) -> dict[int, ElementSet]`
  - `parse_satnogs(records: list[dict[str, Any]], norad_id: int) -> ElementSet | None`
  - `merge(saved: dict[int, ElementSet], incoming: dict[int, ElementSet], *, prefer_incoming_name: bool) -> dict[int, ElementSet]`
- Produces, in `const.py`: `DOMAIN = "satpasses"`; option keys `CONF_LOCATION="location"`, `CONF_ALTITUDE="altitude"`, `CONF_SATELLITES="satellites"`, `CONF_MIN_ELEVATION="min_elevation"`, `CONF_PASS_COUNT="pass_count"`, `CONF_NOTIFY_TARGETS="notify_targets"`, `CONF_LEAD_TIME="lead_time"`, `CONF_NOTIFY_MIN_ELEVATION="notify_min_elevation"`, `CONF_ACTIVE_START="active_start"`, `CONF_ACTIVE_END="active_end"`, `CONF_NOTIFY_SATELLITES="notify_satellites"`; defaults 10°, 10 passes, 10 min, 30°; `AMSAT_URL`, `SATNOGS_URL` (base `https://db.satnogs.org/api/tle/`); `LOOK_AHEAD = timedelta(days=7)`, `LOOK_BACK = timedelta(hours=12)`, `DOWNLOAD_INTERVAL = timedelta(days=1)`, `UPDATE_INTERVAL = timedelta(hours=1)`, `MAX_ELEMENT_AGE = timedelta(days=14)`

- [ ] **Step 1: Create the skeleton**

`manifest.json`: `domain` satpasses, `name` "Satellite Passes", `version` "0.1.0", `codeowners` ["@amaroq74"], `config_flow` true, `documentation` and `issue_tracker` under `https://github.com/amaroq74/hass-satpasses`, `integration_type` "service", `iot_class` "cloud_polling", `requirements` ["skyfield==1.55"].
`requirements_test.txt`: `pytest-homeassistant-custom-component==0.13.375`, `skyfield==1.55`, `ruff`.
`pyproject.toml`: pytest `asyncio_mode = "auto"`, `testpaths = ["tests"]`; ruff `target-version = "py314"`.
`.gitignore`: `.venv/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/`.
`conftest.py`: an autouse fixture that requests `enable_custom_integrations`, and `amsat_text` returning the fixture file. `tests/fixtures/nasabare.txt`, exactly:

```
ISS
1 25544U 98067A   26350.54701138  .00005842  00000-0  11063-3 0  9998
2 25544  51.6312 117.5429 0006924 134.8710 225.2842 15.49898308600022
RS-44
1 44909U 19096E   26350.16475411  .00000017  00000-0  14595-4 0  9992
2 44909  82.5208 218.7758 0218467  78.9258 283.6326 12.79750808325623
SO-50
1 27607U 02058C   26350.26900663  .00000499  00000-0  76886-4 0  9996
2 27607  64.5528 285.4845 0065221 228.6034 130.9455 14.83404776291464
QO-100
1 43700U 18090A   26350.84659992  .00000169  00000-0  00000 0 0  9995
2 43700   0.0188  10.3086 0002203 298.8091 106.9519  1.00271202 29507
```

- [ ] **Step 2: Write the failing tests**

```python
def test_parse_amsat(amsat_text):
    sets = parse_amsat(amsat_text)
    assert {n: s.name for n, s in sets.items()} == {25544: "ISS", 44909: "RS-44", 27607: "SO-50", 43700: "QO-100"}
    assert abs(sets[25544].epoch - datetime(2026, 12, 16, 13, 7, 41, 783000, UTC)) < timedelta(seconds=1)

def test_crlf_and_blank_lines_are_accepted(amsat_text):
    assert len(parse_amsat(amsat_text.replace("\n", "\r\n\r\n"))) == 4

def test_bad_record_is_skipped_and_good_ones_kept(amsat_text):
    sets = parse_amsat(amsat_text.replace("600022", "600029"))  # ISS checksum now wrong
    assert set(sets) == {44909, 27607, 43700}

def test_web_page_instead_of_data_gives_nothing():
    assert parse_amsat("<html><body>Maintenance</body></html>") == {}
    assert parse_amsat("") == {}

def test_parse_satnogs(amsat_text):
    iss = parse_amsat(amsat_text)[25544]
    record = {"tle0": "0 ISS (ZARYA)", "tle1": iss.line1, "tle2": iss.line2, "norad_cat_id": 25544}
    assert parse_satnogs([record], 25544).name == "ISS (ZARYA)"
    assert parse_satnogs([], 63492) is None
    assert parse_satnogs([record], 63492) is None          # wrong satellite returned
    assert parse_satnogs([{"tle0": "0 X"}], 25544) is None  # fields missing

def test_merge_keeps_newest_epoch_and_preferred_name(amsat_text):
    new = parse_amsat(amsat_text)[25544]
    old = replace(new, name="OLD", epoch=new.epoch - timedelta(days=1))
    assert merge({25544: old}, {25544: new}, prefer_incoming_name=True)[25544] == new
    assert merge({25544: new}, {25544: old}, prefer_incoming_name=False)[25544] == new
    assert merge({25544: old}, {25544: new}, prefer_incoming_name=False)[25544].name == "OLD"
    assert merge({25544: old}, {}, prefer_incoming_name=True) == {25544: old}

def test_dict_round_trip(amsat_text):
    iss = parse_amsat(amsat_text)[25544]
    assert ElementSet.from_dict(json.loads(json.dumps(iss.as_dict()))) == iss
```

- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_elements.py -v`. Expected: import error for `elements`.
- [ ] **Step 4: Implement `elements.py`.** Validate with `sgp4.io.verify_checksum`; take the ID from `Satrec.twoline2rv(...).satnum` so IDs above 99999 work; take the epoch from `jdsatepoch + jdsatepochF`. `parse_amsat` finds each `1 `/`2 ` pair and uses the preceding non-element line as the name. The name rule in `merge` applies even when the saved elements are newer.
- [ ] **Step 5: Run the tests again.** Expected: 7 passed. Also `.venv/bin/ruff check . && .venv/bin/ruff format --check .`.
- [ ] **Step 6: Commit** `feat: add project skeleton and orbital data parsing`

---

### Task 2: Pass prediction

**Files:**
- Create: `custom_components/satpasses/predictor.py`
- Test: `tests/test_predictor.py`

**Interfaces:**
- Consumes: `ElementSet`, `make_element_set`, `parse_amsat` (Task 1), `LOOK_BACK`
- Produces, in `predictor.py`:
  - `@dataclass(frozen=True, slots=True) class Station`: `latitude: float`, `longitude: float`, `altitude: float` (metres)
  - `@dataclass(frozen=True, slots=True) class Pass`: `norad_id: int`, `satellite: str`, `aos: datetime`, `los: datetime`, `max_elevation: float`, `max_elevation_time: datetime`, `aos_azimuth: float`, `los_azimuth: float`
  - `@dataclass(frozen=True, slots=True) class Prediction`: `passes: list[Pass]` (sorted by AOS), `unusable: frozenset[int]`
  - `predict(elements: Iterable[ElementSet], station: Station, start: datetime, end: datetime) -> Prediction`
  - `list_passes(passes: Iterable[Pass], now: datetime, min_elevation: float, count: int | None) -> list[Pass]`

- [ ] **Step 1: Write the failing tests.** The expected values come from `sgp4` plus separate coordinate maths, not Skyfield.

```python
STATION = Station(40.0, -100.0, 500)
START = datetime(2026, 12, 17, tzinfo=UTC)
END = START + timedelta(days=1)
REFERENCE = {  # (aos, aos_az, los, los_az, max_el, max_time)
    25544: [("09:21:21", 170.0, "09:28:52", 81.2, 6.59, "09:25:06"), ("10:55:50", 225.7, "11:06:40", 54.9, 68.69, "11:01:14"),
            ("12:33:13", 269.3, "12:43:19", 46.6, 20.58, "12:38:16"), ("14:11:30", 301.6, "14:20:31", 54.8, 11.32, "14:16:00"),
            ("15:48:55", 313.5, "15:58:44", 84.0, 17.30, "15:53:49"), ("17:25:35", 307.5, "17:36:24", 126.3, 81.10, "17:31:00"),
            ("19:02:59", 285.4, "19:11:34", 178.7, 10.35, "19:07:16")],
    44909: [("01:07:40", 6.5, "01:25:02", 124.3, 17.49, "01:16:10"), ("03:00:24", 350.8, "03:21:11", 177.6, 83.03, "03:10:25"),
            ("04:55:14", 331.2, "05:10:35", 232.4, 12.87, "05:02:43"), ("13:48:35", 128.3, "14:03:33", 28.4, 12.89, "13:56:11"),
            ("15:38:13", 184.0, "15:58:20", 8.8, 86.83, "15:48:29"), ("17:34:35", 239.1, "17:51:00", 352.6, 15.58, "17:42:51"),
            ("23:42:06", 35.9, "23:45:47", 58.0, 0.44, "23:43:56")],
}

@pytest.mark.parametrize("norad_id", REFERENCE)
def test_matches_independent_reference(amsat_text, norad_id):
    passes = predict([parse_amsat(amsat_text)[norad_id]], STATION, START, END).passes
    assert len(passes) == len(REFERENCE[norad_id])
    # For each pair: aos, los within 5 s; max_elevation within 0.5;
    # max_elevation_time within 15 s; azimuths within 1.0.

def test_pass_in_progress_keeps_true_aos(amsat_text):
    start = datetime(2026, 12, 17, 11, 0, tzinfo=UTC)
    first = predict([parse_amsat(amsat_text)[25544]], STATION, start, END).passes[0]
    assert abs(first.aos - datetime(2026, 12, 17, 10, 55, 50, tzinfo=UTC)) < timedelta(seconds=5)
    assert abs(first.max_elevation - 68.69) < 0.5

def test_satellites_that_never_rise_or_never_set(amsat_text):
    qo100 = parse_amsat(amsat_text)[43700]
    for longitude in (-100.0, 26.0):  # always below, always above
        assert predict([qo100], Station(0.0, longitude, 0), START, END) == Prediction([], frozenset())

def test_reentered_satellite_is_reported_and_others_survive(amsat_text):
    sets = parse_amsat(amsat_text)
    dead = make_element_set("DEAD", sets[25544].line1,
        "2 25544  51.6312 117.5429 0006924 134.8710 225.2842 16.60000000600020")
    result = predict([dead, sets[44909]], STATION, START, END)
    assert result.unusable == {25544}
    assert len(result.passes) == 7

def test_list_passes_filters_sorts_and_limits():
    # Build with helper make_pass(id, aos_min, los_min, max_el), minutes relative to START.
    ended, active = make_pass(1, -20, -5, 80), make_pass(2, -5, 5, 10.0)
    low, later = make_pass(3, 10, 20, 9.99), make_pass(4, 15, 25, 45)
    passes = [later, low, active, ended]
    assert list_passes(passes, START, 10, 10) == [active, later]
    assert list_passes(passes, START, 10, 1) == [active]
    assert list_passes(passes, START, 0, None) == [active, low, later]
    assert list_passes([active], active.los, 10, 10) == []   # gone at LOS
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_predictor.py -v`. Expected: import error.
- [ ] **Step 3: Implement.** Use `load.timescale(builtin=True)` cached in a module-level `functools.cache` function, and `find_events(..., altitude_degrees=0.0)` from `start - LOOK_BACK` to `end`. A pass is an event 0, one or more event 1s (take the highest), then an event 2. Drop incomplete sequences and passes with LOS at or before `start`. A satellite whose altitude at `start` is NaN is `unusable`.
- [ ] **Step 4: Run the tests.** Expected: all pass. Run ruff.
- [ ] **Step 5: Commit** `feat: predict passes at the horizon`

---

### Task 3: Download and save orbital data

**Files:**
- Create: `custom_components/satpasses/orbital_data.py`
- Test: `tests/test_orbital_data.py`

**Interfaces:**
- Consumes: Task 1 functions and constants
- Produces:
  - `class OrbitalDataError(Exception)`
  - `async fetch_amsat(session: ClientSession) -> dict[int, ElementSet]` (raises `OrbitalDataError` on timeout, client error, non-200, or zero valid records)
  - `async fetch_satnogs(session: ClientSession, norad_id: int) -> ElementSet | None` (same errors, also invalid JSON; `None` means no data)
  - `class OrbitalData(hass: HomeAssistant, entry_id: str)` with `elements: dict[int, ElementSet]`, `last_success: datetime | None`, `async async_load() -> None`, `async async_refresh(tracked: list[int], now: datetime) -> None`, `async async_remove() -> None`

- [ ] **Step 1: Write the failing tests** using the `aioclient_mock`, `hass` and `hass_storage` fixtures, each starting with `data = OrbitalData(hass, "e1"); await data.async_load()`. Required names and assertions:
  - `test_amsat_satellites_need_no_fallback`: refresh `[25544]`; 4 elements held, `last_success == now`, exactly 1 HTTP call.
  - `test_missing_satellite_comes_from_satnogs`: AMSAT text without RS-44, SatNOGS returns it as `"0 BREEZE-KM R/B"`; `elements[44909].name == "BREEZE-KM R/B"`; the request query is `format=json&norad_cat_id=44909`.
  - `test_known_amsat_name_survives_fallback`: RS-44 held from an earlier AMSAT refresh, then fallback a day later; name is still `"RS-44"`.
  - `test_refresh_is_skipped_within_a_day`: second refresh 23 h later makes no calls; at 24 h it does.
  - `test_newly_tracked_satellite_forces_refresh`: refresh `[25544]`, then `[25544, 63492]` an hour later makes calls; a third identical refresh makes none, although 63492 has no data.
  - `test_failure_keeps_saved_data_and_retries`: parametrize AMSAT as timeout, HTTP 500, and HTML with status 200; elements unchanged, `last_success` unchanged, next refresh an hour later calls again.
  - `test_fallback_still_runs_when_amsat_is_down`: no saved data, AMSAT 500, SatNOGS has RS-44; RS-44 is held, and `last_success is None`.
  - `test_saved_data_is_loaded_after_restart`: new `OrbitalData` with the same ID after `async_load()` has equal `elements` and `last_success`, with no HTTP call.
  - `test_corrupt_saved_record_is_ignored`: one stored record missing `line1`; the others load.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_orbital_data.py -v`. Expected: import error.
- [ ] **Step 3: Implement.** 30 s timeout per request. `async_refresh` never raises `OrbitalDataError`; it logs a warning. Download when `last_success` is `None`, is at least `DOWNLOAD_INTERVAL` old, or `set(tracked)` contains an ID not in the saved `checked` set. After AMSAT succeeds, query SatNOGS for tracked IDs absent from that download; if AMSAT failed, query only tracked IDs with no saved elements. Set `last_success` and `checked` only when AMSAT and every fallback query answered. Save with `Store(hass, 1, f"satpasses.{entry_id}.elements")` whenever anything changed.
- [ ] **Step 4: Run the tests.** Expected: all pass. Run ruff.
- [ ] **Step 5: Commit** `feat: download and save orbital data`

---

### Task 4: Coordinator, repairs, sensors and diagnostics

**Files:**
- Create: `custom_components/satpasses/{coordinator.py,sensor.py,diagnostics.py,translations/en.json}`
- Modify: `custom_components/satpasses/__init__.py`, `tests/conftest.py`
- Test: `tests/test_init.py`, `tests/test_sensor.py`, `tests/test_diagnostics.py`

**Interfaces:**
- Consumes: `OrbitalData`, `predict`, `list_passes`, `Station`, `Pass`
- Produces:
  - Entry shape: `title` is the name, `data == {}`, everything else in `options`: `location` as `{"latitude", "longitude"}`, `altitude` float, `satellites` and `notify_satellites` as `list[int]`, `notify_targets` as `list[str]`, `active_start`/`active_end` as `"HH:MM:SS"` or absent, `pass_count` and `lead_time` int, elevations float
  - `type SatPassesConfigEntry = ConfigEntry[SatPassesCoordinator]`
  - `class SatPassesCoordinator(DataUpdateCoordinator[Prediction])` with `orbital_data: OrbitalData`, `tracked: list[int]`, `listed(now: datetime) -> list[Pass]`, `oldest_epoch: datetime | None`, `has_data: bool` (at least one tracked satellite has usable elements)
  - `conftest.py`: `make_entry(**options) -> MockConfigEntry` (station 40/-100/500, satellites `[25544, 44909]`, defaults otherwise, no targets), and `mock_feeds` (AMSAT serves the fixture; SatNOGS returns `[]`)

- [ ] **Step 1: Write the failing tests.** Freeze time at `2026-12-17 00:00:00+00:00` with `freezer`; advance with `freezer.move_to` and `async_fire_time_changed`.
  - `test_next_pass_state`: `sensor.satellite_passes_next_pass` is within 5 s of `01:07:40`; `min_elevation` attribute is 10; `passes` has 10 rows, all with `max_elevation >= 10`; the first row's keys are exactly `satellite, norad_id, aos, los, max_elevation, max_elevation_time, duration, aos_azimuth, los_azimuth`; its `max_elevation == 17`, `aos_azimuth` is an int, and `aos` parses as UTC.
  - `test_list_changes_at_aos_and_los`: at 01:08:00 the state moves to the 03:00:24 pass while row 0 is still the first pass; at 01:25:30 row 0 is the 03:00:24 pass. Neither moment is on an hourly update, so this proves the timer.
  - `test_passes_attribute_is_not_recorded`: `"passes" in NextPassSensor._unrecorded_attributes`.
  - `test_no_passes_is_unknown_not_unavailable`: satellites `[43700]`; state `unknown`, `passes == []`.
  - `test_data_age_sensor`: `sensor.satellite_passes_orbital_data_age` shows RS-44's epoch (the older), category diagnostic.
  - `test_missing_satellite_raises_and_clears_repair`: add 63492; issue `no_data_<entry_id>_63492` exists and the state is still available; after SatNOGS serves valid elements for it in a later refresh, the issue is gone. (Build elements by replacing the ID in the RS-44 lines and recomputing checksums.)
  - `test_reentered_satellite_raises_no_data_repair`: feed holds the decayed ISS lines from Task 2; issue exists for 25544.
  - `test_old_elements_raise_repair_but_passes_continue`: time frozen 15 days after the epoch; `old_data_<entry_id>_25544` exists and `passes` is not empty.
  - `test_no_data_at_all_is_unavailable_then_recovers`: both feeds return 500, then recover an hour later.
  - `test_unload_clears_timers_and_issues` and `test_remove_deletes_saved_data`.
  - `test_diagnostics_hide_location`: output contains none of `40.0`, `-100.0`, the notify target names or any azimuth, and does include satellite epochs, `last_success` and the number of passes. (Pass times and angles reveal the station, so the list is left out.)
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_init.py tests/test_sensor.py tests/test_diagnostics.py -v`. Expected: setup failures.
- [ ] **Step 3: Implement.** `update_interval=UPDATE_INTERVAL`; every update calls `async_refresh`, then `predict(now, now + LOOK_AHEAD)` in the executor, then syncs repairs. This hourly recalculation satisfies the spec's "at least every 6 hours". After each update, and at each boundary, use `async_track_point_in_utc_time` for the next AOS or LOS among passes at or above the minimum elevation, then call `async_update_listeners()`. Do not raise `UpdateFailed` when data is missing; use `has_data` for sensor availability. Entities use `_attr_has_entity_name`, translation keys `next_pass` and `data_age`, unique IDs `<entry_id>_<key>`, and one service-type device per entry. Issues are `is_fixable=False`, severity warning, translation keys `no_data` and `old_data`, with the satellite name (or NORAD ID) as a placeholder.
- [ ] **Step 4: Run all tests.** Expected: all pass, with no blocking-call warnings in the log. Run ruff.
- [ ] **Step 5: Commit** `feat: add pass sensors, repairs and diagnostics`

---

### Task 5: Setup and options forms

**Files:**
- Create: `custom_components/satpasses/config_flow.py`
- Modify: `custom_components/satpasses/translations/en.json`
- Test: `tests/test_config_flow.py`

**Interfaces:**
- Consumes: option keys and entry shape (Task 4), `fetch_amsat`, `coordinator.orbital_data.elements`
- Produces: `SatPassesConfigFlow` with steps `user` then `notifications`; `SatPassesOptionsFlow(OptionsFlowWithReload)` with steps `init` then `notifications`; `parse_satellites(values: list[str]) -> list[int]` (raises `ValueError`; removes duplicates, keeps order)

- [ ] **Step 1: Write the failing tests**
  - `test_full_setup`: satellites `["44909", "25544"]`; the entry matches Task 4's shape with integer IDs, name as title, and location defaulting to `hass.config`.
  - `test_satellite_choices_come_from_amsat`: options include `{"value": "44909", "label": "RS-44 (44909)"}`, sorted by name.
  - `test_feed_down_still_allows_typed_ids`: AMSAT 500; the form shows base error `cannot_load_satellites`, and submitting `["25544"]` continues.
  - `test_invalid_satellites`: parametrize `["abc"]`, `["0"]`, `["-5"]` to `invalid_norad_id` and `[]` to `no_satellites`, reported on the `satellites` field; a corrected submission then succeeds.
  - `test_active_hours_rules`: only one of start/end gives `active_hours_incomplete`; equal times give `active_hours_equal`; `22:00:00` to `06:00:00` is accepted; both empty means off.
  - `test_options_are_prefilled_and_reload`: changing the minimum to 45 reloads the entry and the sensor's `min_elevation` becomes 45.
  - `test_optional_settings_can_be_cleared`: clearing targets and active hours removes them.
  - `test_untracked_satellite_is_pruned_from_notify_subset`: tracked `[25544, 44909]` with subset `[44909]`; dropping 44909 stores an empty subset.
  - `test_every_error_and_field_has_text`: each error key and field above exists in `en.json`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_config_flow.py -v`. Expected: failures, no flow handler.
- [ ] **Step 3: Implement.** Selectors: `LocationSelector`, `NumberSelector` with the spec's ranges (altitude in metres, unrestricted sign), `SelectSelector(multiple=True, custom_value=True, mode=DROPDOWN)`, `EntitySelector(domain="notify", multiple=True)`, `TimeSelector`. Use `suggested_value`, not `default`, for clearable fields. Convert NumberSelector floats to int for count and lead time. The "notify for" choices are only the satellites picked in the first step; help text says empty means all. Options use saved elements for names when the feed is down. Use `probatio.Schema`.
- [ ] **Step 4: Run all tests.** Expected: all pass. Run ruff.
- [ ] **Step 5: Commit** `feat: add setup and options forms`

---

### Task 6: Notifications

**Files:**
- Create: `custom_components/satpasses/{alerts.py,notifier.py}`
- Modify: `custom_components/satpasses/__init__.py`
- Test: `tests/test_alerts.py`, `tests/test_notifier.py`

**Interfaces:**
- Consumes: `Pass`, `SatPassesCoordinator.data.passes`
- Produces, in `alerts.py`:
  - `@dataclass(frozen=True, slots=True) class AlertSettings`: `lead: timedelta`, `min_elevation: float`, `satellites: frozenset[int]` (empty means all), `active_start: time | None`, `active_end: time | None`
  - `@dataclass(frozen=True, slots=True) class HandledPass`: `norad_id: int`, `aos: datetime`, `los: datetime`
  - `pending(passes: Iterable[Pass], handled: Iterable[HandledPass], settings: AlertSettings, now: datetime) -> list[Pass]` (eligible, not handled, `aos > now`, sorted by AOS)
  - `is_active(local: time, settings: AlertSettings) -> bool` (start included, end excluded)
  - `message(item: Pass, now: datetime, tz: tzinfo) -> tuple[str, str]` (title, body)
- Produces, in `notifier.py`: `class PassNotifier(hass, entry, coordinator)` with `async async_start() -> None`, `async_stop() -> None`, `async async_remove() -> None`

- [ ] **Step 1: Write the failing tests for `alerts.py`**

```python
def test_message():
    # RS-44, AOS 18:04:00 az 212.4, LOS 18:25:00 az 47.6, max 47.2, now 17:54:00
    assert message(item, now, UTC) == ("RS-44 in 10 min", "AOS 18:04 (az 212°), max 47°, LOS 18:25 (az 48°)")

def test_active_hours():
    night = settings(active_start=time(22), active_end=time(6))
    assert [is_active(t, night) for t in (time(21, 59), time(22), time(3), time(6))] == [False, True, True, False]
    day = settings(active_start=time(7), active_end=time(22))
    assert [is_active(t, day) for t in (time(6, 59), time(7), time(22))] == [False, True, False]
    assert is_active(time(3), settings())
```

  Plus `test_message_uses_actual_minutes` (4 min left gives "in 4 min"; 20 s left gives "in 1 min"), `test_message_uses_local_time` (America/Denver), `test_pending_filters` (elevation exactly at the threshold is included, below is not; subset respected; a started pass excluded), and `test_handled_matches_overlap` (same ID with AOS shifted 40 s is handled; a later pass of that ID and an overlapping pass of another ID are not).

- [ ] **Step 2: Write the failing tests for `notifier.py`.** Register fake notify entities that record `(title, message)`. Use notification minimum 15° so the first ISS/RS-44 alert is the RS-44 pass with AOS 01:07:40.
  - `test_one_alert_at_lead_time`: nothing at 00:57:00, one at 00:57:45, still one at 01:08:00.
  - `test_list_minimum_also_applies`: list minimum 20, notification minimum 15; no alert for the 17.49° pass.
  - `test_alerts_are_not_limited_to_the_listed_passes`: `pass_count` 1 and lead 120; by 01:01:00 both RS-44 passes (AOS 01:07:40 and 03:00:24) have been sent.
  - `test_outside_active_hours_is_dropped_not_delayed`: active from 01:00 UTC; nothing at 00:57:45, and nothing after the 01:00 hourly update.
  - `test_restart_inside_lead_window_sends_late`: set up at 01:03:00; title is "RS-44 in 5 min".
  - `test_waits_for_home_assistant_to_start`: `hass.set_state(CoreState.starting)`; nothing sent until `EVENT_HOMEASSISTANT_STARTED`.
  - `test_no_duplicate_after_reload_or_new_elements`: alert sent, then reload, then an epoch-shifted element set; still one.
  - `test_failing_target_does_not_stop_others`: first target raises `HomeAssistantError`; second receives it; a warning is logged.
  - `test_target_without_title_support_gets_name_in_body`: body starts `"RS-44 in 10 min: AOS "`.
  - `test_no_targets_means_no_alerts` and `test_remove_deletes_saved_state`.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_alerts.py tests/test_notifier.py -v`. Expected: import errors.
- [ ] **Step 4: Implement.** Effective minimum is `max(list minimum, notification minimum)`. Minutes are `max(1, round(seconds / 60))`. `async_start` loads handled passes from `Store(hass, 1, f"satpasses.{entry_id}.handled")` and uses `async_at_started` before the first check. Re-check on each coordinator update and at the earliest `aos - lead` by timer, under an `asyncio.Lock`. For each due pass: mark handled and save first, then check active hours against the current local time, then call `notify.send_message` per target with `blocking=True`. Passes dropped for active hours are also marked handled. Discard handled records once LOS has passed. With no targets, schedule nothing and mark nothing. For targets lacking `NotifyEntityFeature.TITLE` in their state's `supported_features`, omit the title and send `f"{title}: {body}"`.
- [ ] **Step 5: Run all tests.** Expected: all pass. Run ruff.
- [ ] **Step 6: Commit** `feat: send one alert before each pass`

---

### Task 7: README, HACS and continuous integration

**Files:**
- Create: `README.md`, `hacs.json`, `.github/workflows/ci.yml`
- Test: `tests/test_readme.py`

**Interfaces:**
- Consumes: `sensor.satellite_passes_next_pass` and its `passes` attribute

- [ ] **Step 1: Write the failing test** `test_readme_card_renders`: extract the README's single `jinja` code block, render it with HA's `Template` against a state with one RS-44 pass, and assert the result contains the header `| Satellite | AOS | LOS | Max El |` and the row `| RS-44 | 18:04 | 18:25 | 47° |`, with no blank line between rows.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_readme.py -v`. Expected: README not found.
- [ ] **Step 3: Write the files.** README: what it does, HACS custom-repository install, settings table from the spec, Markdown card using that template, an automation example triggered by the next-pass sensor, data sources, the two repairs, and what is not included. `hacs.json`: name "Satellite Passes", `homeassistant` "2026.10.4", `render_readme` true. CI on push and pull request: pytest and ruff on Python 3.14, `home-assistant/actions/hassfest@master`, and `hacs/action@main` with `category: integration` and `ignore: brands`.
- [ ] **Step 4: Run all tests and ruff.** Expected: all pass.
- [ ] **Step 5: Commit** `docs: add README, HACS metadata and CI`
- [ ] **Step 6: Try it in a real Home Assistant.** Start a throwaway `ghcr.io/home-assistant/home-assistant:2026.12.2` container with a temporary config directory and `custom_components` mounted read-only. Confirm setup works with live data, the sensor fills, and the log has no errors from `satpasses`. This also covers 2026.12, which the test framework does not yet run. Then remove that container.
- [ ] **Step 7: Owner's check.** Ask the owner to compare a day of passes with Gpredict and to confirm one real phone alert.
