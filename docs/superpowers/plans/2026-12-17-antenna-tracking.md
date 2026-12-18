# Antenna Tracking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Point the owner's rotator at each predicted pass by sending the satellite's position to a `rotctld`-protocol server once per second, and waiting at the next AOS azimuth between passes.

**Architecture:** A pure module calculates pointing and picks the target pass. A pure asyncio client speaks `rotctld`. An `AntennaTracker` in the Home Assistant layer runs a 1-second timer, holds the single connection only while Auto track is on, and feeds new switch, select, button, binary sensor and sensor entities on the station's existing device.

**Tech Stack:** Python 3.14, Home Assistant 2026.10.4, Skyfield 1.55, `probatio`, asyncio streams, pytest-homeassistant-custom-component 0.13.375 (allows sockets to 127.0.0.1 only).

**Spec:** `docs/superpowers/specs/2026-12-17-antenna-tracking-design.md`

## Global Constraints

- Commands: `P <az> <el>` with one decimal each, `p`, `S`; one command per line, `\n` terminated. Server replies `RPRT <n>` to `P`/`S` (0 = success) and two lines (azimuth, elevation) to `p`.
- Sent azimuth in (−180, 180]: 0 north, positive east; true 270° → −90; due south → `180.0`, never `-180.0`; never `-0.0`.
- Sent elevation clamped to 0–85.
- During the target pass, one `P` per second for the current second. Never queue: if a command is still unanswered at the next tick, skip that tick.
- Command timeout 2 s, which counts as a lost connection. Reconnect after 5 s, doubling to 60 s. Log the first failure as a warning and the recovery as info.
- The server accepts one client: connect only while Auto track is on; disconnect when it is turned off or the station unloads.
- Sensors show whole degrees; azimuth sensors show 0–360.
- Auto track is off for a new or upgraded station. Station options without a `rotator` key mean no rotator.
- `pointing.py` and `rotctld.py` import nothing from `homeassistant`. Skyfield work runs in the executor.
- Never commit the owner's coordinates or rotator address; tests use 40.0, −100.0, 500 m and 127.0.0.1.
- Commit at the end of each task; do not push.

## Review Focus

1. **Azimuth rounding at the seam:** true 180.04° rounds to −180.0 and 359.97° to −0.0; both must go out as `180.0` and `0.0`. (Task 1)
2. **Station reload while tracking:** with only one client allowed, the old connection must be closed before the reloaded station connects, or tracking never comes back after a settings change. (Task 4)
3. **Server reboots mid-pass:** the connection drops; after reconnecting, resume with the current second's position, not a stale one. Between passes, resend the AOS azimuth. (Task 4)
4. **Target satellite removed from the station, or without usable orbital data:** fall back to Next pass, or stay idle; never raise inside the 1-second timer. (Task 1, Task 4)
5. **Stop pressed while the server is unreachable:** the button shows an error and Auto track still turns off; nothing crashes. (Task 4)

## File Structure

| File in `custom_components/satpasses/` | Change |
|---|---|
| `const.py` | Rotator keys, defaults and timings |
| `pointing.py` (new) | `Position`, position at a moment, conversions, target choice |
| `rotctld.py` (new) | asyncio `rotctld` client and its errors |
| `tracker.py` (new) | `AntennaTracker`: timer, state, connection, saved settings |
| `entity.py` (new) | Shared device info and tracker entity base |
| `switch.py`, `select.py`, `button.py`, `binary_sensor.py` (new) | Auto track, Target, Stop, Rotator connected |
| `sensor.py` | Use shared device info; add tracking state and four position sensors |
| `coordinator.py` | Public `station` and `elements_for(norad_id)`; `tracker` attribute |
| `__init__.py` | Create/stop tracker; platforms depend on rotator; remove tracker store |
| `config_flow.py`, `translations/en.json` | Collapsed Rotator section; entity names and states |
| `diagnostics.py` | Redact host; tracker summary |

Tests: `tests/test_pointing.py`, `tests/fake_rotctld.py`, `tests/test_rotctld.py`, `tests/test_tracker.py`, `tests/test_tracker_entities.py`, plus additions to `tests/test_config_flow.py`, `tests/test_diagnostics.py` and `tests/conftest.py`.

Run all checks with `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .`.

In the test station, RS-44 (44909) has a pass with AOS at about 2026-12-17 01:07:45 UTC (see `tests/test_notifier.py`). Tests read exact times from `entry.runtime_data.data.passes` instead of hard-coding them.

---

### Task 1: Pointing

**Files:**
- Create: `custom_components/satpasses/pointing.py`
- Test: `tests/test_pointing.py`

**Interfaces:**
- Consumes: `ElementSet` (`elements.py`), `Station`, `Pass`, `_timescale` (`predictor.py`).
- Produces, in `pointing.py`:
  - `@dataclass(frozen=True, slots=True) class Position`: `azimuth: float` (true, 0–360), `elevation: float` (unclamped)
  - `position_at(item: ElementSet, station: Station, moment: datetime) -> Position | None`: `None` if SGP4 reports an error or a NaN position (same checks as `predictor._predict_one`)
  - `rotator_azimuth(azimuth: float) -> float`: one decimal in (−180, 180]
  - `rotator_elevation(elevation: float) -> float`: one decimal in [0, 85]
  - `display_azimuth(azimuth: float) -> int`: `round(azimuth) % 360`
  - `same_pass(a: Pass, b: Pass) -> bool`: same NORAD ID and overlapping AOS–LOS (the rule `alerts.py` uses)
  - `choose_target(passes: Iterable[Pass], now: datetime, min_elevation: float, satellite: int | None, current: Pass | None) -> Pass | None`

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("true", "sent"), [
    (0, 0.0), (90, 90.0), (179.9, 179.9), (180, 180.0), (180.04, 180.0),
    (180.1, -179.9), (270, -90.0), (359.9, -0.1), (359.97, 0.0), (360, 0.0),
])
def test_rotator_azimuth(true, sent):
    result = rotator_azimuth(true)
    assert result == sent
    assert str(result) != "-0.0"

@pytest.mark.parametrize(("true", "sent"), [(-1, 0.0), (0, 0.0), (42.26, 42.3), (85, 85.0), (89, 85.0)])
def test_rotator_elevation(true, sent): ...

def test_display_azimuth(): assert [display_azimuth(a) for a in (0, 211.6, 359.6)] == [0, 212, 0]

def test_position_matches_skyfield():
    # RS-44 from the fixture file, test station, a moment inside its pass;
    # compare with (satellite - wgs84.latlon(...)).at(t).altaz() directly.
    assert abs(position.azimuth - az) < 0.1 and abs(position.elevation - el) < 0.1

def test_position_of_decayed_satellite_is_none(): ...  # reuse the decayed-elements trick from tests/test_predictor.py

def test_choose_next_pass():            # no current: in-progress pass first, else soonest AOS
def test_choose_skips_low_passes():     # max_elevation below min_elevation is never chosen
def test_choose_keeps_current_on_overlap():   # current RS-44 in progress, SO-50 rises later inside it and peaks higher -> RS-44
def test_choose_current_matches_new_prediction():  # current is an older Pass object with AOS 5 s off -> the new object is returned
def test_choose_satellite():            # satellite=44909 ignores other satellites, even an in-progress current one
def test_choose_none():                 # all ended, or none for the chosen satellite -> None
```

Build `Pass` objects directly for the `choose_*` tests.

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_pointing.py -q`
Expected: FAIL, `ModuleNotFoundError: custom_components.satpasses.pointing`.

- [ ] **Step 3: Implement `pointing.py`**

Azimuth: wrap to [−180, 180), round to one decimal, map `-180.0` to `180.0` and `-0.0` to `0.0`, in that order. `choose_target`: if `current` matches a pass in `passes` (`same_pass`) that has not ended, meets `min_elevation` and fits `satellite` (or `satellite` is `None`), return that new object. Otherwise return the earliest-AOS pass with `los > now`, peak ≥ `min_elevation`, and matching `satellite`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `.venv/bin/pytest tests/test_pointing.py -q && .venv/bin/ruff check .`
Expected: all pass, no lint errors.

- [ ] **Step 5: Commit**

```bash
git add custom_components/satpasses/pointing.py tests/test_pointing.py
git commit -m "feat: calculate antenna pointing and choose the target pass"
```

---

### Task 2: rotctld client

**Files:**
- Create: `custom_components/satpasses/rotctld.py`, `tests/fake_rotctld.py`
- Modify: `tests/conftest.py` (add the `rotator` fixture)
- Test: `tests/test_rotctld.py`

**Interfaces:**
- Produces, in `rotctld.py`:
  - `class RotctldError(Exception)`; `class RotctldConnectionError(RotctldError)` (refused, timeout, EOF; the client is closed when this is raised); `class RotctldReportError(RotctldError)` with `code: int` (non-zero `RPRT`; the connection stays open); `class RotctldReplyError(RotctldError)` (unparseable readback; the connection stays open)
  - `class RotctldClient(host: str, port: int, timeout: float = 2.0)`: `async connect() -> None`; `async close() -> None`; `connected: bool`; `busy: bool` (a command is in progress); `async set_position(azimuth: float, elevation: float) -> None` (sends `f"P {azimuth:.1f} {elevation:.1f}\n"`); `async get_position() -> tuple[float, float]`; `async stop() -> None`
- Produces, in `tests/fake_rotctld.py`: `class FakeRotctld` running `asyncio.start_server` on `127.0.0.1` port 0, with `port: int`, `commands: list[str]` (lines received, without `\n`), `connections: int` (accepted so far), `open_connections: int`, `report: int = 0`, `position: tuple[float, float] = (0.0, 0.0)`, `garbage: bool = False` (reply `p` with `"nonsense\n"`), `hold: asyncio.Event | None` (when set to an unset event, delay every reply until it is set), `max_clients: int = 1` (refuse, by closing at once, a connection beyond this), `async start()`, `async close()`, `async drop()` (close all client connections). The `rotator` fixture in `conftest.py` starts and closes one.

- [ ] **Step 1: Write the failing tests**

```python
async def test_set_position(rotator):
    client = RotctldClient("127.0.0.1", rotator.port)
    await client.connect()
    await client.set_position(-90.04, 12.3)
    assert rotator.commands == ["P -90.0 12.3"]

async def test_get_position(rotator):   # position (211.5, 30.25) -> (211.5, 30.25)
async def test_stop(rotator):           # commands == ["S"]
async def test_report_error_keeps_connection(rotator):  # report = -1 -> RotctldReportError(code=-1); client.connected
async def test_garbage_readback(rotator):               # RotctldReplyError; client.connected
async def test_timeout(rotator):        # hold unset, RotctldClient(timeout=0.1) -> RotctldConnectionError; not connected
async def test_server_closes(rotator):  # rotator.drop() then set_position -> RotctldConnectionError
async def test_refused():               # port with nothing listening -> RotctldConnectionError from connect()
async def test_busy(rotator):           # hold unset: busy is True while set_position waits, False after hold.set()
```

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_rotctld.py -q`
Expected: FAIL, `ModuleNotFoundError: custom_components.satpasses.rotctld`.

- [ ] **Step 3: Implement `rotctld.py` and `FakeRotctld`**

`asyncio.open_connection`; one `asyncio.Lock` around each write-and-read; `asyncio.timeout(self._timeout)` around connect and each command. For `p`, a first line starting with `RPRT` is a report error. Any `OSError`, `TimeoutError` or empty read closes the client and raises `RotctldConnectionError`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `.venv/bin/pytest tests/test_rotctld.py -q && .venv/bin/ruff check .`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add custom_components/satpasses/rotctld.py tests/fake_rotctld.py tests/conftest.py tests/test_rotctld.py
git commit -m "feat: add a rotctld client"
```

---

### Task 3: Rotator settings and diagnostics

**Files:**
- Modify: `custom_components/satpasses/const.py`, `config_flow.py`, `diagnostics.py`, `translations/en.json`
- Test: `tests/test_config_flow.py`, `tests/test_diagnostics.py`

**Interfaces:**
- Produces, in `const.py`: `CONF_ROTATOR = "rotator"`; `DEFAULT_ROTATOR_PORT = 4533`; `TRACK_INTERVAL = timedelta(seconds=1)`; `READBACK_IDLE = timedelta(seconds=10)`; `COMMAND_TIMEOUT = 2.0`; `RECONNECT_MIN = timedelta(seconds=5)`; `RECONNECT_MAX = timedelta(seconds=60)`; `MAX_ROTATOR_ELEVATION = 85.0`. Use `CONF_HOST` and `CONF_PORT` from `homeassistant.const`.
- Produces, in `const.py`: `rotator_settings(options: Mapping[str, Any]) -> tuple[str, int] | None`: `(host, port)`, or `None` when the key is missing or the host is empty
- Stored options gain `"rotator": {"host": str, "port": int}`; the host is stripped.

- [ ] **Step 1: Write the failing tests**

```python
async def test_setup_with_rotator(hass, mock_feeds):   # user step with {"rotator": {"host": " 127.0.0.1 ", "port": 4533}} -> options["rotator"] == {"host": "127.0.0.1", "port": 4533}
async def test_setup_without_rotator(hass, mock_feeds): # section left at defaults -> {"host": "", "port": 4533}
async def test_options_form_defaults_for_old_entry(hass, mock_feeds):  # entry without "rotator": form shows host "" and port 4533; saving stores them
def test_rotator_settings():
    assert rotator_settings({}) is None
    assert rotator_settings({"rotator": {"host": "", "port": 4533}}) is None
    assert rotator_settings({"rotator": {"host": "10.0.0.5", "port": 4533}}) == ("10.0.0.5", 4533)
async def test_diagnostics_redacts_rotator_host(hass, ...):  # options.rotator.host == "**REDACTED**"; port shown
```

The section must be collapsed in both forms (`section(..., {"collapsed": True})` from `homeassistant.data_entry_flow`); assert this from the form's `data_schema` if the test framework exposes it, otherwise check it by hand in Step 4.

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_config_flow.py tests/test_diagnostics.py -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**

Add the section to `_schema` so both forms get it; port is `_number(minimum=1, maximum=65535)`; host is `TextSelector`. `_validate` returns the nested dict. Strings: section name "Rotator", description "Leave the host empty if this station has no rotator.", field names "Host" and "Port", port description "4533 is the rotctld default." In diagnostics, redact `CONF_HOST` too (`async_redact_data` works on nested keys).

- [ ] **Step 4: Run all tests and check**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add custom_components/satpasses tests
git commit -m "feat: add rotator settings"
```

---

### Task 4: Tracker

**Files:**
- Create: `custom_components/satpasses/tracker.py`
- Modify: `custom_components/satpasses/coordinator.py`, `__init__.py`
- Test: `tests/test_tracker.py`

**Interfaces:**
- Consumes: Task 1 (`Position`, `position_at`, `rotator_azimuth`, `rotator_elevation`, `choose_target`), Task 2 (`RotctldClient` and errors), Task 3 (`rotator_settings`, constants).
- Produces, in `coordinator.py`: `station: Station` property; `elements_for(norad_id: int) -> ElementSet | None` (`None` if missing or in `data.unusable`); attribute `tracker: AntennaTracker | None = None` (import under `TYPE_CHECKING`).
- Produces, in `tracker.py`:
  - `class TrackingState(StrEnum)`: `OFF = "off"`, `IDLE = "idle"`, `WAITING = "waiting"`, `TRACKING = "tracking"`, `DISCONNECTED = "disconnected"`
  - `tracker_store(hass, entry_id) -> Store[dict[str, Any]]`, key `f"{DOMAIN}.{entry_id}.tracker"`, holding `{"enabled": bool, "target": int | None}`
  - `class AntennaTracker(hass, entry, coordinator, host: str, port: int)` with:
    - `async async_start() -> None` (load the store, start the 1 s timer; connect if enabled) and `async async_stop() -> None` (cancel timers, close the client, and wait for it)
    - read-only: `state: TrackingState`, `enabled: bool`, `target_satellite: int | None`, `target_pass: Pass | None`, `target_position: Position | None` (set only between AOS and LOS of the target pass, whether enabled or not), `antenna_position: tuple[float, float] | None` (raw readback; `None` while disconnected), `connected: bool`
    - `async async_set_enabled(enabled: bool) -> None`; `async async_set_target(norad_id: int | None) -> None`; both save the store
    - `async async_stop_rotator() -> None`: connect if needed, send `S`, turn Auto track off; raise `HomeAssistantError` if the server cannot be reached or rejects it, after turning Auto track off
    - `async_add_listener(update: Callable[[], None]) -> CALLBACK_TYPE`
- State rules: `OFF` when not enabled; else `DISCONNECTED` when not connected; else `TRACKING` inside the target pass, `WAITING` with a later target pass, `IDLE` with none.
- A target satellite no longer in `coordinator.tracked` is treated as `None`.

- [ ] **Step 1: Write the failing tests**

Set up a station with `rotator={"host": "127.0.0.1", "port": rotator.port}`; reach the tracker as `entry.runtime_data.tracker`. Use the `advance` helper to move a frozen clock one second at a time.

```python
async def test_off_by_default(hass, freezer, mock_feeds, rotator):      # state OFF; rotator.connections == 0
async def test_waits_at_aos_azimuth(...):    # enable before the RS-44 pass -> commands == [f"P {rotator_azimuth(aos_az)} 0.0", "p"]; state WAITING
async def test_one_position_per_second(...): # advance AOS+1 s .. AOS+5 s -> exactly one P per second, each equal to the converted position_at(...) for that second; then a "p"
async def test_joins_pass_in_progress(...):  # enable at AOS+60 s -> first P is the position for that second, not the AOS azimuth
async def test_after_los_moves_to_next_aos(...)
async def test_no_station_without_host(hass, freezer, mock_feeds):  # tracker is None
async def test_disable_disconnects(...):     # open_connections becomes 0; no further commands
async def test_skips_busy_second(...):       # hold unset at AOS+1; advance to AOS+2 -> no second P sent; after hold.set(), next tick sends AOS+3's position
async def test_reconnects_with_backoff(...): # drop(); reconnect at +5 s; refuse once more -> next try +10 s more; state DISCONNECTED meanwhile
async def test_resumes_after_reconnect(...): # drop mid-pass -> first P after reconnect is for the current second
async def test_resends_aos_after_reconnect(...)
async def test_resends_aos_when_prediction_moves(...)  # coordinator.async_set_updated_data with that pass's aos_azimuth +1.5° -> new P; +0.5° -> none
async def test_target_satellite(...)         # async_set_target(other satellite) mid-pass -> switches at once
async def test_removed_target_falls_back(...)
async def test_satellite_without_data_is_idle(...)
async def test_stop_rotator(...)             # commands end with "S"; enabled False; disconnected
async def test_stop_unreachable(...)         # server closed -> HomeAssistantError; enabled False
async def test_report_error_logged(...)      # report = -1 -> warning logged, still connected
async def test_target_position_while_off(...)  # disabled, inside pass -> target_position set, no connection
async def test_settings_restored(...)        # enable + set target, reload entry -> both restored
async def test_reload_closes_first(...)      # Review Focus 2: max_clients=1, reload while tracking -> tracking resumes, open_connections == 1
```

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_tracker.py -q`
Expected: FAIL, `ModuleNotFoundError: custom_components.satpasses.tracker`.

- [ ] **Step 3: Implement `tracker.py` and wire it up**

Timer: `async_track_time_interval(hass, ..., TRACK_INTERVAL)`. Each tick:
1. Choose the target.
2. If now is inside it, compute `position_at` in the executor (skip if the previous calculation is still running).
3. If enabled, connected and `not client.busy`, start one background task (`entry.async_create_background_task`) that sends:
   - inside a pass: `P` then `p`;
   - between passes: `P <aos> 0` when the target pass is different from the last one sent, its AOS azimuth moved by ≥ 1° since, or this is the first tick after a connect;
   - otherwise: `p` when `READBACK_IDLE` has passed since the last readback.
4. Notify listeners.

Connecting and backoff use `async_call_later`. Log the first failure as a warning, and only the recovery after it, as info. `RotctldReportError` and `RotctldReplyError` are logged as warnings and leave the connection open.

In `__init__.py`:
- If `rotator_settings` returns settings, create the tracker after the coordinator starts, set `coordinator.tracker`, and await `async_start()`.
- Register `async_stop` so unload awaits it: `entry.async_on_unload(...)` with a task wrapper, or call it in `async_unload_entry` before unloading platforms.
- `async_remove_entry` also removes `tracker_store`.

- [ ] **Step 4: Run all tests and check**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add custom_components/satpasses tests/test_tracker.py
git commit -m "feat: track passes with the antenna rotator"
```

---

### Task 5: Tracking entities

**Files:**
- Create: `custom_components/satpasses/entity.py`, `switch.py`, `select.py`, `button.py`, `binary_sensor.py`
- Modify: `custom_components/satpasses/sensor.py`, `__init__.py`, `diagnostics.py`, `translations/en.json`
- Test: `tests/test_tracker_entities.py`, `tests/test_diagnostics.py`

**Interfaces:**
- Consumes: the Task 4 tracker API.
- Produces, in `entity.py`: `station_device_info(entry: ConfigEntry) -> DeviceInfo` (moved out of `sensor.py` unchanged); `class TrackerEntity(Entity)`: `_attr_has_entity_name = True`, unique ID `f"{entry_id}_{translation_key}"`, subscribes to `tracker.async_add_listener` in `async_added_to_hass`, `should_poll = False`.
- Entity IDs, for the default name: `switch.satellite_passes_auto_track`, `select.satellite_passes_target`, `button.satellite_passes_stop`, `binary_sensor.satellite_passes_rotator_connected`, `sensor.satellite_passes_tracking_state`, `sensor.satellite_passes_target_azimuth`, `..._target_elevation`, `..._antenna_azimuth`, `..._antenna_elevation`.
- `__init__.py`: `PLATFORMS` stays `[Platform.SENSOR]`; `TRACKER_PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SELECT, Platform.SWITCH]` are added (and unloaded) only when the station has a tracker. `sensor.py` adds the five tracker sensors only then.

- [ ] **Step 1: Write the failing tests**

```python
async def test_no_tracker_entities_without_host(...)   # none of the IDs above exist
async def test_switch_turns_tracking_on_and_off(...)   # switch.turn_on -> tracker.enabled; state "on"
async def test_target_options(...)   # options == ["Next pass", "ISS (ZARYA)", "RS-44"] in station order; duplicate names get " (<NORAD ID>)"; select_option "RS-44" -> target_satellite == 44909
async def test_stop_button(...)      # press -> "S" sent; switch off
async def test_stop_button_unreachable(...)  # press raises HomeAssistantError
async def test_tracking_state_sensor(...)    # enum device class; options are the five TrackingState values; "waiting" before AOS, "tracking" after; attribute "target" == pass_as_dict(target pass)
async def test_position_sensors(...) # inside the pass: target azimuth == display_azimuth(position.azimuth), elevation == round(position.elevation), unit "°"; between passes: unknown
async def test_antenna_sensors(...)  # rotator.position = (-90.0, 30.4) -> antenna azimuth "270", elevation "30"; unavailable when off
async def test_connected_sensor(...) # connectivity, diagnostic; "on" while connected, "off" when switch off
async def test_diagnostics_tracker(...)      # diagnostics["tracker"] == {"state": ..., "enabled": ..., "connected": ...}; None without a rotator
```

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_tracker_entities.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement the entities**

The target select lists "Next pass" first, then tracked satellites with orbital data, named as in the pass list. Angle sensors: `native_unit_of_measurement="°"`, `state_class=MEASUREMENT`, values as whole numbers. Antenna azimuth is `display_azimuth` of the readback, which handles values outside 0–360. Strings: entity names as in the IDs above ("Auto track", "Target", "Stop", "Rotator connected", "Tracking state", "Target azimuth", "Target elevation", "Antenna azimuth", "Antenna elevation"); tracking-state values "Off", "Idle", "Waiting at AOS", "Tracking", "Disconnected".

- [ ] **Step 4: Run all tests and check**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add custom_components/satpasses tests
git commit -m "feat: add antenna tracking entities"
```

---

### Task 6: README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Add an "Antenna tracking" section after "Alerts"**

Cover:
- The rotator settings, with a table like the Settings one.
- That the server must speak the `rotctld` protocol and that Home Assistant holds its only connection while Auto track is on.
- The az/el ranges sent.
- The entities.
- An **entities** card example in a ```yaml block. Not jinja: `tests/test_readme.py` expects exactly one jinja block.

Also add the two rotator rows to the Settings table.

- [ ] **Step 2: Check**

Run: `.venv/bin/pytest tests/test_readme.py -q`
Expected: pass.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: describe antenna tracking"
```
