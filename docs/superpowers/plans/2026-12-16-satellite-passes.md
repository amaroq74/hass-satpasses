# Satellite Passes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Home Assistant integration that lists the next N amateur satellite passes above a chosen peak elevation and fires one event before each, with a blueprint that turns those events into speaker or phone alerts.

**Architecture:** Pure Python modules parse orbital data, predict passes and decide which alerts are due. A thin Home Assistant layer fetches and stores data, runs predictions in the executor through a coordinator, and exposes sensors, forms, repairs and a pass-soon event. Delivery is left to automations.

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
3. **Two passes due together:** both must be announced, not the second dropped while the first is speaking. (Task 7)
4. **Home Assistant starts inside a lead window:** wait until HA has started, so automations and speakers are ready, then fire. (Task 6)
5. **Damaged saved data:** a corrupt stored record must not stop the integration from loading. (Task 3, Task 6)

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
| `alerts.py` | Pure alert decisions and text |
| `notifier.py` | Timing, firing and remembering pass-soon events |

The blueprint is `blueprints/automation/satpasses/pass_alert.yaml`.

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
- Produces, in `const.py`: `DOMAIN = "satpasses"`; option keys `CONF_LOCATION="location"`, `CONF_ALTITUDE="altitude"`, `CONF_SATELLITES="satellites"`, `CONF_MIN_ELEVATION="min_elevation"`, `CONF_PASS_COUNT="pass_count"`, `CONF_LEAD_TIME="lead_time"`; defaults 10°, 10 passes, 10 min; `AMSAT_URL`, `SATNOGS_URL` (base `https://db.satnogs.org/api/tle/`); `LOOK_AHEAD = timedelta(days=7)`, `LOOK_BACK = timedelta(hours=12)`, `DOWNLOAD_INTERVAL = timedelta(days=1)`, `UPDATE_INTERVAL = timedelta(hours=1)`, `MAX_ELEMENT_AGE = timedelta(days=14)`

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
  - Entry shape: `title` is the name, `data == {}`, everything else in `options`: `location` as `{"latitude", "longitude"}`, `altitude` float, `satellites` as `list[int]`, `pass_count` and `lead_time` int, `min_elevation` float
  - `pass_as_dict(item: Pass) -> dict[str, Any]` in `coordinator.py`: the nine keys listed in `test_next_pass_state`, times as ISO 8601 UTC strings, angles as whole degrees, duration in whole seconds
  - `type SatPassesConfigEntry = ConfigEntry[SatPassesCoordinator]`
  - `class SatPassesCoordinator(DataUpdateCoordinator[Prediction])` with `orbital_data: OrbitalData`, `tracked: list[int]`, `listed(now: datetime) -> list[Pass]`, `oldest_epoch: datetime | None`, `has_data: bool` (at least one tracked satellite has usable elements)
  - `conftest.py`: `make_entry(**options) -> MockConfigEntry` (station 40/-100/500, satellites `[25544, 44909]`, defaults otherwise), and `mock_feeds` (AMSAT serves the fixture; SatNOGS returns `[]`)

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
  - `test_diagnostics_hide_location`: output contains none of `40.0`, `-100.0` or any azimuth, and does include satellite epochs, `last_success` and the number of passes. (Pass times and angles reveal the station, so the list is left out.)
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
- Produces: `SatPassesConfigFlow` with the single step `user`; `SatPassesOptionsFlow(OptionsFlowWithReload)` with the single step `init` (no name field); `parse_satellites(values: list[str]) -> list[int]` (raises `ValueError`; removes duplicates, keeps order)

- [ ] **Step 1: Write the failing tests**
  - `test_full_setup`: satellites `["44909", "25544"]`; the entry matches Task 4's shape with integer IDs, name as title, and location defaulting to `hass.config`.
  - `test_satellite_choices_come_from_amsat`: options include `{"value": "44909", "label": "RS-44 (44909)"}`, sorted by name.
  - `test_feed_down_still_allows_typed_ids`: AMSAT 500; the form shows base error `cannot_load_satellites`, and submitting `["25544"]` continues.
  - `test_invalid_satellites`: parametrize `["abc"]`, `["0"]`, `["-5"]` to `invalid_norad_id` and `[]` to `no_satellites`, reported on the `satellites` field; a corrected submission then succeeds.
  - `test_options_are_prefilled_and_reload`: changing the minimum to 45 reloads the entry and the sensor's `min_elevation` becomes 45.
  - `test_every_error_and_field_has_text`: each error key and field above exists in `en.json`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_config_flow.py -v`. Expected: failures, no flow handler.
- [ ] **Step 3: Implement.** Selectors: `LocationSelector`, `NumberSelector` with the spec's ranges (altitude in metres, unrestricted sign), `SelectSelector(multiple=True, custom_value=True, mode=DROPDOWN)`. Convert NumberSelector floats to int for count and lead time. Options use saved elements for names when the feed is down. Use `probatio.Schema`.
- [ ] **Step 4: Run all tests.** Expected: all pass. Run ruff.
- [ ] **Step 5: Commit** `feat: add setup and options forms`

---

### Task 6: Pass-soon events

**Files:**
- Create: `custom_components/satpasses/{alerts.py,notifier.py}`
- Modify: `custom_components/satpasses/__init__.py`
- Test: `tests/test_alerts.py`, `tests/test_notifier.py`

**Interfaces:**
- Consumes: `Pass`, `pass_as_dict` (Task 4), `SatPassesCoordinator.data.passes`
- Produces, in `alerts.py`:
  - `@dataclass(frozen=True, slots=True) class HandledPass`: `norad_id: int`, `aos: datetime`, `los: datetime`
  - `pending(passes: Iterable[Pass], handled: Iterable[HandledPass], min_elevation: float, now: datetime) -> list[Pass]` (at or above the minimum, not handled, `aos > now`, sorted by AOS)
  - `compass(azimuth: float) -> str` (eight points: "north", "northeast", ...)
  - `alert_text(item: Pass, now: datetime, tz: tzinfo) -> dict[str, Any]` with keys `minutes: int`, `title`, `message`, `spoken`
- Produces, in `notifier.py`: `class PassNotifier(hass, entry, coordinator)` with `async async_start() -> None`, `async_stop() -> None`, `async async_remove() -> None`
- Produces the bus event `EVENT_PASS_SOON = "satpasses_pass_soon"` (constant in `const.py`) with data `pass_as_dict(item) | alert_text(...) | {"station": entry.title}`

- [ ] **Step 1: Write the failing tests for `alerts.py`**

```python
def test_alert_text():
    # RS-44, AOS 18:04:00 az 212.4, LOS 18:25:00 az 47.6, max 47.2, now 17:54:00
    assert alert_text(item, now, UTC) == {
        "minutes": 10,
        "title": "RS-44 in 10 min",
        "message": "AOS 18:04 (az 212°), max 47°, LOS 18:25 (az 48°)",
        "spoken": "RS-44 pass in 10 minutes, rising in the southwest, maximum elevation 47 degrees.",
    }

def test_compass():
    assert [compass(a) for a in (0, 22.4, 22.6, 90, 212, 337.6, 359.9)] == [
        "north", "north", "northeast", "east", "southwest", "north", "north"]
```

  Plus `test_text_uses_actual_minutes` (4 min left gives 4; 20 s left gives 1, spoken "in 1 minute,"), `test_text_uses_local_time` (America/Denver), `test_pending_filters` (elevation exactly at the minimum is included, below is not; a started pass excluded), and `test_handled_matches_overlap` (same ID with AOS shifted 40 s is handled; a later pass of that ID and an overlapping pass of another ID are not).

- [ ] **Step 2: Write the failing tests for `notifier.py`** using `async_capture_events(hass, "satpasses_pass_soon")`. Time starts at `2026-12-17 00:00:00+00:00`. The first pass at or above 10° is RS-44 with AOS 01:07:40.
  - `test_one_event_at_lead_time`: none at 00:57:00, one at 00:57:45, still one at 01:08:00.
  - `test_event_data`: keys are exactly the nine pass keys plus `station, minutes, title, message, spoken`; `station == "Satellite Passes"`; the data survives `json.dumps`.
  - `test_minimum_elevation_applies`: minimum 20; no event for the 17.49° pass.
  - `test_events_are_not_limited_to_the_listed_passes`: `pass_count` 1 and lead 120; by 01:01:00 both RS-44 passes (AOS 01:07:40 and 03:00:24) have fired.
  - `test_restart_inside_lead_window_fires_late`: set up at 01:03:00; title is "RS-44 in 5 min".
  - `test_waits_for_home_assistant_to_start`: set up at 01:03:00 with `hass.set_state(CoreState.starting)`; nothing until `EVENT_HOMEASSISTANT_STARTED`.
  - `test_no_duplicate_after_reload_or_new_elements`: event fired, then reload, then an epoch-shifted element set; still one.
  - `test_corrupt_handled_store_is_ignored` and `test_remove_deletes_saved_state`.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_alerts.py tests/test_notifier.py -v`. Expected: import errors.
- [ ] **Step 4: Implement.** Minutes are `max(1, round(seconds / 60))`. `async_start` loads handled passes from `Store(hass, 1, f"satpasses.{entry_id}.handled")` and uses `async_at_started` before the first check. Re-check on each coordinator update and at the earliest `aos - lead` by timer, under an `asyncio.Lock`. For each due pass, mark it handled and save first, then fire. Discard handled records once LOS has passed.
- [ ] **Step 5: Run all tests.** Expected: all pass. Run ruff.
- [ ] **Step 6: Commit** `feat: fire one event before each pass`

---

### Task 7: Alert blueprint

**Files:**
- Create: `blueprints/automation/satpasses/pass_alert.yaml`
- Test: `tests/test_blueprint.py`

**Interfaces:**
- Consumes: the `satpasses_pass_soon` event (Task 6)
- Produces: template variables `spoken`, `title`, `message`, `pass` for the user's actions

- [ ] **Step 1: Write the failing tests.** Load the file by patching `DomainBlueprints._load_blueprint` to return `Blueprint(load_yaml(path), expected_domain="automation", path=path, schema=AUTOMATION_BLUEPRINT_SCHEMA)`. Set up one automation whose action is `tts.speak` with `media_player_entity_id: media_player.office` and `message: "{{ spoken }}"`, mock that action with `async_mock_service`, set the timezone to UTC, then fire an event for RS-44 (44909, max 47).

```python
NIGHT = {"active_start": "22:00:00", "active_end": "06:00:00"}
DAY = {"active_start": "08:00:00", "active_end": "22:00:00"}

@pytest.mark.parametrize(("inputs", "at", "runs"), [
    ({}, "12:00:00", True),
    ({"min_elevation": 47}, "12:00:00", True),
    ({"min_elevation": 48}, "12:00:00", False),
    ({"satellites": ["rs-44 "]}, "12:00:00", True),
    ({"satellites": ["44909"]}, "12:00:00", True),
    ({"satellites": ["ISS"]}, "12:00:00", False),
    (NIGHT, "21:59:59", False), (NIGHT, "22:00:00", True),
    (NIGHT, "03:00:00", True), (NIGHT, "06:00:00", False),
    (DAY, "07:59:59", False), (DAY, "08:00:00", True),
])
async def test_blueprint(hass, freezer, inputs, at, runs): ...
    # assert len(calls) == int(runs); when it runs, calls[0].data["message"] is the event's spoken text
```

  Plus `test_two_passes_at_once_are_both_announced`: two events fired back to back give two calls.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_blueprint.py -v`. Expected: file not found.
- [ ] **Step 3: Create the blueprint** exactly as below. It has already passed the 12 cases above on Home Assistant 2026.10.4.

```yaml
blueprint:
  name: Satellite pass alert
  description: Run actions, such as a speaker announcement, shortly before a satellite pass.
  domain: automation
  source_url: https://github.com/amaroq74/hass-satpasses/blob/main/blueprints/automation/satpasses/pass_alert.yaml
  homeassistant:
    min_version: 2026.10.4
  input:
    min_elevation:
      name: Minimum elevation
      description: Skip passes that peak below this. The integration's own minimum also applies.
      default: 30
      selector:
        number: {min: 0, max: 90, unit_of_measurement: "°"}
    active_start:
      name: Active from
      default: "00:00:00"
      selector:
        time:
    active_end:
      name: Active until
      description: May be past midnight. Set both times the same for all day.
      default: "00:00:00"
      selector:
        time:
    satellites:
      name: Satellites
      description: Names as shown in the pass list, or NORAD IDs. Leave empty for all.
      default: []
      selector:
        text:
          multiple: true
    actions:
      name: Actions
      description: "Available in templates: spoken, title, message and pass."
      selector:
        action:
mode: queued
max: 10
triggers:
  - trigger: event
    event_type: satpasses_pass_soon
variables:
  min_elevation: !input min_elevation
  active_start: !input active_start
  active_end: !input active_end
  satellites: !input satellites
  pass: "{{ trigger.event.data }}"
  title: "{{ trigger.event.data.title }}"
  message: "{{ trigger.event.data.message }}"
  spoken: "{{ trigger.event.data.spoken }}"
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.max_elevation >= min_elevation }}"
  - condition: template
    value_template: >-
      {% set t = now().strftime('%H:%M:%S') %}
      {{ active_start == active_end
         or (active_start < active_end and active_start <= t < active_end)
         or (active_start > active_end and (t >= active_start or t < active_end)) }}
  - condition: template
    value_template: >-
      {% set wanted = satellites | map('string') | map('trim') | map('lower') | list %}
      {{ not wanted or trigger.event.data.satellite | lower in wanted
         or trigger.event.data.norad_id | string in wanted }}
actions: !input actions
```

- [ ] **Step 4: Run all tests.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: add pass alert blueprint`

---

### Task 8: README, HACS and continuous integration

**Files:**
- Create: `README.md`, `hacs.json`, `.github/workflows/ci.yml`
- Test: `tests/test_readme.py`

**Interfaces:**
- Consumes: `sensor.satellite_passes_next_pass` and its `passes` attribute; the blueprint (Task 7)

- [ ] **Step 1: Write the failing test** `test_readme_card_renders`: extract the README's single `jinja` code block, render it with HA's `Template` against a state with one RS-44 pass, and assert the result contains the header `| Satellite | AOS | LOS | Max El |` and the row `| RS-44 | 18:04 | 18:25 | 47° |`, with no blank line between rows.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_readme.py -v`. Expected: README not found.
- [ ] **Step 3: Write the files.** README: what it does, HACS custom-repository install, settings table from the spec, Markdown card using that template, a My Home Assistant link that imports the blueprint from GitHub, two filled-in action examples (`tts.speak` to one Google speaker with `{{ spoken }}`; `notify.send_message` to a phone with `{{ title }}` and `{{ message }}`), the event's data fields, data sources, the two repairs, and what is not included. `hacs.json`: name "Satellite Passes", `homeassistant` "2026.10.4", `render_readme` true. CI on push and pull request: pytest and ruff on Python 3.14, `home-assistant/actions/hassfest@master`, and `hacs/action@main` with `category: integration` and `ignore: brands`.
- [ ] **Step 4: Run all tests and ruff.** Expected: all pass.
- [ ] **Step 5: Commit** `docs: add README, HACS metadata and CI`
- [ ] **Step 6: Try it in a real Home Assistant.** Start a throwaway `ghcr.io/home-assistant/home-assistant:2026.12.2` container with a temporary config directory and `custom_components` mounted read-only. Confirm setup works with live data, the sensor fills, an automation made from the blueprint loads, and the log has no errors from `satpasses`. This also covers 2026.12, which the test framework does not yet run. Then remove that container.
- [ ] **Step 7: Owner's check.** Ask the owner to compare a day of passes with Gpredict and to confirm one real announcement on their Google speaker. The README import link works only once the repository is pushed and public; until then they copy the blueprint file into `config/blueprints/automation/satpasses/`.
