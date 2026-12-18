# Radio Control Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tune a separate RX and TX radio, each behind a `rigctld` server, through each satellite pass with Doppler correction, Gpredict style. The plan covers the transponders downloaded from SatNOGS DB, the owner's dial followed by read-back, link and de-link, per-transponder memory, CTCSS tones and AOS/LOS signalling.

**Architecture:**
- **Pass core:** target selection, the 1 Hz timer and the per-second geometry (now including range rate) move out of `AntennaTracker` into a shared `PassCore`.
- **Consumers:** the antenna tracker and a new `RadioController` both follow the core.
- **Pure modules:** transponder parsing and the tuning arithmetic are pure, with no Home Assistant imports.
- **Clients:** a shared Hamlib line-protocol client gains a `rigctld` subclass.

**Tech Stack:**
- Python 3.14 and Home Assistant 2026.10.4.
- Skyfield 1.55, which provides `frame_latlon_and_rates` for range rate.
- `probatio` and asyncio streams.
- pytest-homeassistant-custom-component 0.13.375, which allows sockets to 127.0.0.1 only.

**Spec:** `docs/superpowers/specs/2026-12-18-radio-control-design.md` (read it; it is the authority). Background: `docs/superpowers/specs/2026-12-17-antenna-tracking-design.md`.

## Global Constraints

**Protocol and Doppler**
- `rigctld` commands, one per line, `\n` terminated:
  - `F <Hz>` sets the frequency; send whole hertz.
  - `f` gets the frequency; the reply is one line in Hz, or `RPRT <n>` on error.
  - `M <mode> 0` sets the mode.
  - `C <tenths>` sets the CTCSS tone (670 = 67.0 Hz). `U TONE 1` turns tone encoding on and `U TONE 0` turns it off.
  - `AOS` and `LOS` are the signals.
  - Set commands reply `RPRT <n>`; 0 is success.
- Doppler, with `v` the range rate in m/s (positive when receding) and `c` = 299 792 458 m/s:
  - RX dial = downlink at satellite × (1 − v/c)
  - TX dial = uplink at satellite × (1 + v/c)

**Tuning model** (all values in Hz, at the satellite)
- Downlink = downlink centre + `p`.
- Uplink = uplink centre + `p` on a non-inverting transponder, or − `p` on an inverting one, then + `o`.
- On a single-frequency transponder (downlink low == high), uplink = uplink centre + `o`.
- `p` is clamped to the passband half-width, or ±10 000 Hz on a single-frequency transponder.
- `o` is clamped to ±100 000 Hz.
- While de-linked, a dial-driven change of `p` changes `o` so that the uplink at the satellite does not move.

**Dial read-back**
- The dial counts as turned only if it differs from the radio's **baseline** by more than `DIAL_TOLERANCE = 50` Hz. The baseline is the `f` read right after Home Assistant's own `F`.
- The dial is not read between passes. It is also not read, and only a fresh baseline is taken, in these seconds:
  - the first second of a pass
  - the second after a reconnect of that radio
  - the second after a transponder change or a mode send
  - the second after Passband position or Uplink offset is set from Home Assistant
- The TX dial is read only while de-linked.

**When things are sent**
- Mode is sent only on enable, on reconnect of that radio, and on transponder change. Only `USB`, `LSB`, `CW`, `FM` and `AM` are sent.
- Tone is sent on enable, on TX reconnect, and on a transponder or tone change.
- `AOS`/`LOS` go to RX only with the setting on:
  - `AOS` at AOS, or on enable mid-pass.
  - `LOS` at LOS, or on disable mid-pass, sent before disconnecting.
- Never queue: if the previous tick's radio task is still running, skip this tick.
- Same timings as the rotator: a 2 s command timeout, and reconnect after 5 s doubling to 60 s. Log the first failure as a warning and the recovery as info. Each radio has its own connection and backoff; one failing never stops the other or the antenna.
- A rejected command (`RPRT` ≠ 0) is logged once per kind of command until it succeeds again, and never counts as a connection failure.

**State and persistence**
- Each radio is connected only while Radio control is on, and disconnected when it turns off or the station unloads.
- Radio control is off on a new or upgraded station. Options without a `radios` key, or with both hosts empty, mean no radios.
- Existing entity unique IDs and entity IDs must not change.
- An upgraded station keeps its saved Target. It was stored in the tracker store and now moves to the core store.

**Project rules**
- `pointing.py`, `transponders.py`, `tuning.py` and `hamlib.py` import nothing from `homeassistant`. Skyfield work runs in the executor.
- Never commit the owner's coordinates or addresses. Tests use 40.0, −100.0, 500 m and 127.0.0.1.
- Commit at the end of each task; do not push.

## Review Focus

1. **De-linked on an inverting transponder (RS-44):** turning the RX dial up by Δ must leave the uplink at the satellite unchanged, so `o` grows by +Δ. Both inverting and non-inverting cases are pinned in Task 2.
2. **A radio that rounds to a step:** an FM radio set to 145 851 234 Hz that reads back 145 850 000 must not be taken as a turn of the dial on the next seconds. Pinned in Task 6 with the fake's `step`.
3. **Radios with no rotator:** the Target select, Target az/el and Tracked satellite entities exist and update, and nothing rotator-related is created. Pinned in Tasks 4 and 8.
4. **Upgrade of a station with a saved Target:** the Target choice survives, and entity IDs are unchanged. Pinned in Task 4.
5. **One radio unreachable:** the other is still tuned every second, and the antenna keeps tracking. Pinned in Task 6.

## File Structure

| File in `custom_components/satpasses/` | Change |
|---|---|
| `const.py` | Radio keys and defaults, `RadioSettings`, `radio_settings()`, `TRANSMITTERS_URL`, tuning limits |
| `transponders.py` (new) | `Transponder`, parsing SatNOGS records, labels, default choice, tone prefill, `CTCSS_TONES` |
| `transponder_data.py` (new) | Download and save transponder lists |
| `coordinator.py` | Load and refresh transponders; `transponders_for()`; `core` and `radio` attributes |
| `pointing.py` | `Position.range_rate`; `aos_position()` moves here |
| `tuning.py` (new) | Doppler and the tuning arithmetic |
| `hamlib.py` (new) | Shared line-protocol client and errors; `RigctldClient` |
| `rotctld.py` | `RotctldClient` built on `hamlib.py`; old error names kept as aliases |
| `core.py` (new) | `PassCore`: Target, timer, geometry, core store |
| `tracker.py` | Follows `PassCore` instead of owning the timer and Target |
| `radio.py` (new) | `RadioController`, `RadioState`, radio store |
| `connection.py` (new) | `ServerConnection`: connect, backoff and logging for one server (used by the radio controller) |
| `entity.py` | Generic listener entity base; tracker, core and radio flavours |
| `select.py`, `switch.py`, `button.py`, `binary_sensor.py`, `sensor.py`, `number.py` (new) | Radio entities; Target and target sensors follow the core; Tracked satellite sensor |
| `__init__.py` | Create core, tracker and radio as configured; platforms; forget removed parts |
| `config_flow.py`, `translations/en.json` | Collapsed Radios section; entity names |
| `diagnostics.py` | Redact radio hosts; radio summary |

Tests:
- New: `tests/test_transponders.py`, `tests/test_transponder_data.py`, `tests/test_tuning.py`, `tests/test_hamlib.py`, `tests/fake_rigctld.py`, `tests/test_core.py`, `tests/test_radio.py`, `tests/test_radio_entities.py`.
- Fixtures: `tests/fixtures/transmitters_44909.json`, `tests/fixtures/transmitters_27607.json`.
- Updated as needed: existing tests.

Run all checks with `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .`

**Mocking SatNOGS:** `mock_feeds` registers the generic SatNOGS URLs first. `AiohttpClientMocker` uses the first matching registration, and a registration with `params` matches only those params. So to serve a satellite's transmitters, call `aioclient_mock.clear_requests()` and re-register the specific URL before the generic ones. Put this in a helper in `conftest.py`, `serve_transmitters(aioclient_mock, amsat_text, {norad_id: records})`.

---

### Task 1: Transponder data

**Files:**
- Create: `custom_components/satpasses/transponders.py`, `custom_components/satpasses/transponder_data.py`, `tests/test_transponders.py`, `tests/test_transponder_data.py`, `tests/fixtures/transmitters_44909.json`, `tests/fixtures/transmitters_27607.json`
- Modify: `const.py` (`TRANSMITTERS_URL = "https://db.satnogs.org/api/transmitters/"`), `coordinator.py`, `__init__.py` (`async_remove_entry` deletes the transponder store), `tests/conftest.py` (`mock_feeds` also serves `TRANSMITTERS_URL` with `json=[]`; add `serve_transmitters`)

**Interfaces:**
- Produces, in `transponders.py`:
  - `CTCSS_TONES: tuple[float, ...]`: the 50 standard EIA tones, from 67.0 to 254.1.
  - `@dataclass(frozen=True, slots=True) class Transponder`, with fields:
    - `uuid: str`, `norad_id: int`, `description: str`, `kind: str` (the SatNOGS `type`)
    - `downlink_low: int`, `downlink_high: int`
    - `uplink_low: int | None`, `uplink_high: int | None`
    - `downlink_mode: str | None`, `uplink_mode: str | None`
    - `inverting: bool`
  - `Transponder` properties:
    - `downlink_centre: float`, `half_width: float`, `single: bool` (downlink low == high)
    - `has_uplink: bool`, `uplink_centre: float | None`
  - `Transponder` methods: `as_dict()` and `Transponder.from_dict(d)`; `from_dict` raises `ValueError` on damage.
  - `parse_transmitters(records: Any, norad_id: int) -> list[Transponder]`, which skips:
    - records whose `status` is not `active`
    - records with no `downlink_low`
    - records of another satellite
    - malformed records

    A missing `_high` means the same as `_low`. Order is kept.
  - `labels(transponders: list[Transponder]) -> dict[str, Transponder]`: the label is the description. Duplicates get `f"{description} ({downlink_low / 1e6:.3f} MHz)"`.
  - `default_transponder(transponders) -> Transponder | None`: the first with `kind` in (`Transponder`, `Transceiver`) and an uplink; else the first; else `None`.
  - `tone_from_description(text: str) -> float | None`: matches `CTCSS <n> Hz` (case-insensitive), and only if `n` is in `CTCSS_TONES`.
- Produces, in `transponder_data.py`:
  - `async fetch_transmitters(session, norad_id) -> list[Transponder]`: params `{"format": "json", "satellite__norad_cat_id": str(norad_id)}`. Raises `OrbitalDataError` on network, HTTP or JSON failure, as `fetch_satnogs` does.
  - `class TransponderData(hass, entry_id)`, with:
    - `by_satellite: dict[int, list[Transponder]]`
    - `async_load()`
    - `async_refresh(tracked: list[int], now: datetime)`: due daily or when a tracked satellite was never checked. On failure it keeps the saved list for that satellite and logs a warning, the same pattern as `OrbitalData`.
    - `async_remove()`
    - Store key `f"{DOMAIN}.{entry_id}.transponders"`.
- Produces, in `coordinator.py`:
  - `self.transponder_data`, loaded in `async_start`, and refreshed in `_async_update_data` after orbital data. A failure there never fails the update.
  - `transponders_for(norad_id: int) -> list[Transponder]`.

- [ ] **Step 1: Save the fixtures.** These are real public SatNOGS records, trimmed to the fields used.
  - `transmitters_44909.json`: the five RS-44 records from the spec's examples (beacon CW 435.605, "Mode U" FSK, "Mode V/U - Transponder" inverting 145.935–145.995 LSB up / 435.610–435.670 USB down, "Doka-B", "Mode U Audio"). Add one invented record with `status: "inactive"`.
  - `transmitters_27607.json`: the two SO-50 records ("Mode V/U FM Voice CTCSS 67.0 Hz" with `_high` null, and "Mode V TLM").
  - Get exact values with:
    `curl -s "https://db.satnogs.org/api/transmitters/?satellite__norad_cat_id=44909&format=json"`
- [ ] **Step 2: Write failing tests.** In `test_transponders.py`:
  - `test_parse_rs44`: 5 active entries in order. The inactive one is dropped. The transponder's `inverting` is true, and its `downlink_centre == 435_640_000` and `half_width == 30_000`.
  - `test_parse_so50_single_frequency`: `single`; `downlink_high == downlink_low == 436_795_000`; `uplink_centre == 145_850_000`.
  - `test_parse_skips_bad_records`: input `None`, a string, a record missing `uuid`, and a record with a non-numeric frequency. None of them raises.
  - `test_labels_disambiguate_duplicates`.
  - `test_default_prefers_transponder_with_uplink`: on RS-44 it picks "Mode V/U - Transponder". With only beacons it picks the first. With an empty list it returns `None`.
  - `test_tone_from_description`: "CTCSS 67.0 Hz" → 67.0; "Mode U/V FM Voice (no CTCSS any longer)" → `None`; "CTCSS 66.0 Hz" → `None`.
  - `test_round_trip`: `from_dict(as_dict())`.

  In `test_transponder_data.py`: the download is saved and loaded back after a restart. A failed download keeps the saved list. Nothing is fetched again within a day. A newly tracked satellite is fetched at once.
- [ ] **Step 3: Run them and watch them fail.** `.venv/bin/pytest -q tests/test_transponders.py tests/test_transponder_data.py`
- [ ] **Step 4: Implement the interfaces above.**
- [ ] **Step 5: Run all checks; everything passes.**
- [ ] **Step 6: Commit** "feat: download satellite transponders from SatNOGS DB".

---

### Task 2: Doppler and tuning arithmetic

**Files:**
- Create: `custom_components/satpasses/tuning.py`, `tests/test_tuning.py`
- Modify: `pointing.py`, `tests/test_pointing.py`, `tracker.py`, `tests/test_tracker.py` (for `aos_position`'s move), `const.py`

**Interfaces:**
- `const.py`: `DIAL_TOLERANCE = 50`, `SINGLE_POSITION_LIMIT = 10_000`, `OFFSET_LIMIT = 100_000` (all Hz).
- `pointing.py`:
  - `Position` gains `range_rate: float = 0.0`, in m/s and positive when receding. `position_at` fills it from `(satellite - ground).at(time).frame_latlon_and_rates(ground)`, taking the range rate's `km_per_s * 1000`.
  - `aos_position(target: Pass) -> Position` moves here from `tracker.py`, unchanged; `tracker.py` imports it.
- `tuning.py`:
  - `SPEED_OF_LIGHT = 299_792_458.0`
  - `rx_dial(downlink: float, range_rate: float) -> int` and `tx_dial(uplink: float, range_rate: float) -> int`, rounded to whole Hz.
  - `downlink_from_rx(dial: int, range_rate: float) -> float` and `uplink_from_tx(dial: int, range_rate: float) -> float`: the exact inverses.
  - `@dataclass(frozen=True, slots=True) class Tuning`: `position: float = 0.0`, `offset: float = 0.0`.
  - `position_limit(t: Transponder) -> float`
  - `clamp(t: Transponder, tuning: Tuning) -> Tuning`: clamps both fields.
  - `downlink_at(t, tuning) -> float`
  - `uplink_at(t, tuning) -> float | None`: `None` without an uplink.
  - `after_rx_dial(t, tuning, downlink: float, linked: bool) -> Tuning`:
    - The new `p` is `downlink − centre`, clamped.
    - If not linked and `t` has an uplink, `o` is adjusted so that `uplink_at` is unchanged, then clamped.
  - `after_tx_dial(t, tuning, uplink: float) -> Tuning`: `o` is set so that `uplink_at == uplink`, clamped. Without an uplink it returns `tuning` unchanged.

- [ ] **Step 1: Write failing tests**, with RS-44's numbers. `T` is RS-44's inverting transponder; `S` is SO-50's single-frequency one.

```python
def test_inverting_link_moves_uplink_down():
    assert uplink_at(T, Tuning(position=10_000)) == 145_965_000 - 10_000

def test_delinked_rx_turn_keeps_uplink_inverting():
    before = Tuning(position=0, offset=0)
    after = after_rx_dial(T, before, 435_650_000, linked=False)
    assert after.position == 10_000
    assert after.offset == 10_000                      # +Δp on inverting
    assert uplink_at(T, after) == uplink_at(T, before)

def test_delinked_rx_turn_keeps_uplink_non_inverting():   # make N with replace(T, inverting=False)
    after = after_rx_dial(N, Tuning(), N.downlink_centre + 5_000, linked=False)
    assert after.offset == -5_000

def test_linked_rx_turn_moves_uplink():
    after = after_rx_dial(T, Tuning(offset=300), 435_650_000, linked=True)
    assert after == Tuning(position=10_000, offset=300)

def test_single_frequency_correction_never_moves_uplink():
    for linked in (True, False):
        after = after_rx_dial(S, Tuning(offset=200), 436_796_500, linked)
        assert after == Tuning(position=1_500, offset=200)
        assert uplink_at(S, after) == 145_850_200

def test_position_clamped():  # T at 435_700_000 → 30_000; S at +20 kHz → 10_000
def test_offset_clamped():     # after_tx_dial far off → ±100_000
def test_doppler_round_trip(): # v = 5_000 m/s: rx_dial(435_640_000, v) == round(435_640_000 * (1 - v / c)); downlink_from_rx inverts within 1 Hz; same for tx
def test_doppler_sign():       # approaching (v < 0): RX dial above the satellite frequency, TX dial below
def test_beacon_has_no_uplink():  # uplink_at → None; after_tx_dial returns input
```

In `test_pointing.py`, `test_position_at_range_rate` asserts that `range_rate` matches Skyfield's own `frame_latlon_and_rates` within 1 m/s, and that `abs(range_rate) < 8_000`.

- [ ] **Step 2: Run the tests; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all checks; everything passes.**
- [ ] **Step 5: Commit** "feat: Doppler and transponder tuning arithmetic".

---

### Task 3: Hamlib clients

**Files:**
- Create: `custom_components/satpasses/hamlib.py`, `tests/test_hamlib.py`, `tests/fake_rigctld.py`
- Modify: `rotctld.py`, `tests/conftest.py` (`rx_radio` and `tx_radio` fixtures)

**Interfaces:**
- `hamlib.py`:
  - Errors: `HamlibError`, `HamlibConnectionError`, `HamlibReportError(code)` and `HamlibReplyError`, with the same meaning and behaviour as today's `Rotctld*` errors.
  - `HamlibClient(host, port, timeout=2.0)`, moved from `rotctld.py`, with `connect`, `close`, `connected`, `busy`, `_report(command)` and `_exchange(...)`.
  - `RigctldClient(HamlibClient)`:
    - `set_frequency(hz: int)` sends `F {hz}`.
    - `get_frequency() -> int` sends `f`. A one-line reply that starts with `RPRT` raises the report error; a non-integer reply raises `HamlibReplyError`.
    - `set_mode(mode: str)` sends `M {mode} 0`.
    - `set_tone(tone: float | None)`: for a tone, sends `C {round(tone * 10)}` then `U TONE 1`; for `None`, sends `U TONE 0`.
    - `signal(word: Literal["AOS", "LOS"])` sends the word and expects `RPRT 0`.
- `rotctld.py`:
  - `RotctldClient(HamlibClient)` keeps `set_position`, `get_position` and `stop`.
  - `RotctldError = HamlibError`, and so on for the other errors, so `tracker.py` and its tests are unchanged.
- `tests/fake_rigctld.py`: `FakeRigctld(FakeRotctld)` overrides `_reply`, and has:
  - `frequency: int`: the dial. A test sets it to imitate the owner.
  - `step: int = 1`: `F` stores `round(hz / step) * step`.
  - `reject: set[str]`: command words answered `RPRT -11`.
  - `max_clients = 4`.
  - Inherited: `commands`, `hold`, `drop()`.

- [ ] **Step 1: Write failing tests.**
  - The existing `tests/test_rotctld.py` passes unchanged.
  - In `test_hamlib.py`:
    - `F 145850000` sets the fake's `frequency`, and `get_frequency()` returns it.
    - `step=5000` rounds.
    - `set_mode("USB")` sends `["M USB 0"]`.
    - `set_tone(67.0)` sends `["C 670", "U TONE 1"]`, and `set_tone(None)` sends `["U TONE 0"]`.
    - `signal("AOS")` sends `["AOS"]`.
    - A rejected `C` raises `HamlibReportError(-11)` and the connection stays open.
    - A garbage `f` reply raises `HamlibReplyError`.
- [ ] **Step 2: Run the tests; they fail.**
- [ ] **Step 3: Implement.** Moving code from `rotctld.py` into `hamlib.py` must not change any behaviour.
- [ ] **Step 4: Run all checks; everything passes.**
- [ ] **Step 5: Commit** "feat: shared Hamlib client with rigctld support".

---

### Task 4: Pass core

The riskiest task: a refactor of working code. All existing tracker and entity tests must keep passing, changed only where an API moved.

**Files:**
- Create: `custom_components/satpasses/core.py`, `tests/test_core.py`
- Modify:
  - `tracker.py`, `entity.py`, `select.py`, `sensor.py`, `coordinator.py`, `__init__.py`, `diagnostics.py`, `translations/en.json`
  - `tests/test_tracker.py`, `tests/test_tracker_entities.py`, `tests/conftest.py`

**Interfaces:**
- `core.py`:
  - `core_store(hass, entry_id) -> Store`, with key `f"{DOMAIN}.{entry_id}.core"` holding `{"target": int | None}`.
  - `class PassCore(hass, entry, coordinator)`:
    - `async_start()`:
      - Loads the store. If it has never been saved, it reads `"target"` from the legacy `tracker_store` and saves it into the core store.
      - Starts the 1 s timer (`TRACK_INTERVAL`) and runs a first tick.
    - `async_stop()`.
    - `target_satellite -> int | None`: the same rule as the tracker's today.
    - `async_set_target(norad_id: int | None)`.
    - `target_pass -> Pass | None` and `in_pass -> bool`.
    - `target_position -> Position | None`: the satellite's position, including `range_rate`, during the pass; `aos_position(target)` while waiting; `None` when idle.
    - `aos_range_rate -> float | None`: the range rate at the target pass's AOS. It is computed in the executor once per target pass, and again if that pass's AOS shifts.
    - `async_request_tick()`: runs a tick now, or right after the one in progress. This is today's `_request_tick`.
    - `async_add_listener(update) -> CALLBACK_TYPE`: entity listeners, called only when the target, target position or target pass changed.
    - `async_add_tick_listener(handle: Callable[[datetime], None]) -> CALLBACK_TYPE`: called after every tick with `now`, once the geometry is current.
  - The executor calculation, the "position failed, logged once" rule and the overlap rule move here from the tracker unchanged.
- `tracker.py`: `AntennaTracker(hass, entry, core, host, port)`.
  - The timer, Target, target pass and target position are removed; it reads them from `core`.
  - Its tick listener calls today's `_send(now, core.target_pass, core.in_pass, core.target_position if core.in_pass else None)`.
  - It listens to the core so `state` changes reach its entities.
  - After connecting it calls `core.async_request_tick()`.
  - Its store holds only `{"enabled"}`.
  - Everything else is unchanged.
- `entity.py`: `class SourceEntity(Entity)`, generic over a source with `async_add_listener`. It does today's `TrackerEntity` work: device info, unique ID from the translation key, and writing state only on change. `TrackerEntity` and `CoreEntity` are thin aliases that expose `self._tracker` and `self._core`.
- `select.py`: `TargetSelect` uses the core.
- `sensor.py`:
  - `TargetAzimuthSensor` and `TargetElevationSensor` use the core.
  - New `TrackedSatelliteSensor(CoreEntity, SensorEntity)`: translation key `tracked_satellite`, value `core.target_pass.satellite`, or `None` with no target.
- `coordinator.py`: `core: PassCore | None`.
- `__init__.py`:
  - A core is created when a rotator or radios are configured. Radios arrive in Task 5; for now, a rotator.
  - The tracker gets the core.
  - Key and platform groups:

    ```python
    CORE_KEYS = {"target", "target_azimuth", "target_elevation", "tracked_satellite"}
    TRACKER_KEYS = {"auto_track", "stop", "rotator_connected", "tracking_state",
                    "antenna_azimuth", "antenna_elevation"}
    CORE_PLATFORMS = [Platform.SELECT]
    # tracker adds BINARY_SENSOR, BUTTON, SWITCH; platform lists are de-duplicated
    ```

  - With no core, the core store and the `CORE_KEYS` entities are forgotten.
  - `async_remove_entry` also removes the core store.
- `translations/en.json`: `sensor.tracked_satellite.name` is "Tracked satellite".

- [ ] **Step 1: Write failing tests.** In `test_core.py`:
  - `test_target_pass_and_position`: before AOS, `target_position == aos_position(target)`, and `aos_range_rate` is a float. Mid-pass, `target_position == position_at(...)`, including `range_rate`.
  - `test_tick_listener_called_each_second`.
  - `test_saved_target_migrates_from_tracker_store`:
    1. Pre-save `tracker_store` with `{"enabled": False, "target": 44909}`.
    2. Set up the station.
    3. Check that `core.target_satellite == 44909` and that the core store now holds it.
  - `test_overlap_keeps_current_until_los`, moved from `test_tracker.py`.

  In `test_tracker_entities.py`:
  - `test_tracked_satellite_sensor`: it shows the target pass's satellite name when Target is Next pass, and changes when Target is set to another satellite.
  - `test_entity_ids_unchanged`: every existing entity ID and unique ID listed in `ALL` is still present.
- [ ] **Step 2: Run them; the new tests fail.**
- [ ] **Step 3: Implement.** Move code rather than rewrite it, and keep the tracker's connection code as it is.
- [ ] **Step 4: Run all checks.** All 205 existing tests, adjusted only for moved APIs, and the new ones pass. Run `tests/test_tracker*.py tests/test_core.py` five times; there must be no flakiness.
- [ ] **Step 5: Commit** "refactor: share target and geometry through a pass core".

---

### Task 5: Radio settings

**Files:**
- Modify: `const.py`, `config_flow.py`, `translations/en.json`, `diagnostics.py`, `__init__.py`, `tests/test_config_flow.py`, `tests/test_diagnostics.py`

**Interfaces:**
- `const.py`:
  - Keys: `CONF_RADIOS = "radios"`, `CONF_RX_HOST`, `CONF_RX_PORT`, `CONF_TX_HOST`, `CONF_TX_PORT`, `CONF_SIGNAL_AOS_LOS`, `CONF_DEFAULT_OFFSET` (values `"rx_host"` and so on).
  - `DEFAULT_RIG_PORT = 4532`.
  - `@dataclass(frozen=True, slots=True) class RadioSettings`: `rx_host`, `rx_port`, `tx_host`, `tx_port`, `signal_aos_los: bool`, `default_offset: int`.
  - `radio_settings(options) -> RadioSettings | None`: `None` when the `radios` key is missing or both hosts are empty.
- `config_flow.py`: a collapsed `radios` section after `rotator`, with these fields:
  - RX host and TX host (`TextSelector`)
  - ports, 1–65535, default 4532
  - `signal_aos_los` (`BooleanSelector`, default off)
  - `default_offset` (number, Hz, −100 000 to 100 000, default 0)

  Hosts are stripped. If exactly one host is set, the error `radios: "one_radio"` reads "Fill in both the RX and TX radio, or neither."
- `diagnostics.py`: redact `rx_host` and `tx_host`, and add a `radio` summary of `state`, `enabled`, `rx_connected` and `tx_connected`. The summary is `None` until Task 6.
- `__init__.py`: the core is now created when `rotator_settings` or `radio_settings` is set.

- [ ] **Step 1: Write failing tests.**
  - The form has the section, with its defaults.
  - Both hosts are saved, with whitespace stripped.
  - One host gives the `one_radio` error.
  - Neither host gives no radios.
  - Old options without `radios` give no radios.
  - Diagnostics never contain either host. Use 10.1.2.3 and 10.1.2.4 in the test.
  - A station with radios and no rotator has the Target select and Tracked satellite sensor, and no Auto track.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all checks; everything passes.**
- [ ] **Step 5: Commit** "feat: radio settings".

---

### Task 6: Radio controller, tuning loop

**Files:**
- Create: `custom_components/satpasses/connection.py`, `custom_components/satpasses/radio.py`, `tests/test_radio.py`
- Modify: `coordinator.py` (`radio: RadioController | None`), `__init__.py` (create the controller and stop it on unload), `tests/conftest.py` (`setup_radios(hass, rx_radio, tx_radio, satellites=..., **options)` returns the entry and controller, with transponders served for 44909 and 27607)

**Interfaces:**
- `connection.py`: `ServerConnection(hass, entry, client: HamlibClient, label: str, on_change: Callable[[], None])`.
  - Methods and properties: `start()`, `async_close()`, `connected`, `lost(err)`, `works()`, `reconnected: bool`.
  - It connects in the background, retries with backoff and logs as the tracker does.
  - `reconnected` is true once after each new connection until it is read with `take_reconnected()`.
- `radio.py`:
  - `class RadioState(StrEnum)`: `off`, `idle`, `waiting`, `tracking`, `disconnected`. `disconnected` applies if either radio is not connected, and `off` wins over it.
  - `radio_store(hass, entry_id)`, with key `f"{DOMAIN}.{entry_id}.radio"`, holding:

    ```python
    {"enabled": bool, "linked": bool, "chosen": {"<norad>": "<uuid>"},
     "memory": {"<uuid>": {"position": float, "offset": float, "tone": float | None}}}
    ```

  - `class RadioController(hass, entry, core, settings: RadioSettings)`:
    - Lifecycle: `async_start()` and `async_stop()`. Stop closes both connections and waits.
    - Read-only properties:
      - `enabled`, `linked`, `rx_connected`, `tx_connected`, `state`.
      - `satellite -> int | None`: the target pass's NORAD ID, else `core.target_satellite`.
      - `transponders -> list[Transponder]` and `transponder -> Transponder | None`. The current transponder is the chosen one, else `default_transponder`. A chosen uuid that is no longer listed falls back to the default.
      - `tuning -> Tuning | None`, `tone -> float | None`, `position_limit -> float`.
      - `downlink_hz -> float | None`, `uplink_hz -> float | None`: at the satellite.
      - `rx_hz -> int | None`, `tx_hz -> int | None`: as last sent.
    - User actions:
      - `async_set_enabled(on)` and `async_set_linked(on)`.
      - `async_set_transponder(uuid)`.
      - `async_set_position(hz)`, `async_set_offset(hz)`, `async_reset_position()`, `async_reset_offset()`. The offset is reset to `settings.default_offset`.
      - `async_set_tone(tone: float | None)`.
    - `async_add_listener(update)`.
  - Memory:
    - A transponder with no memory starts at `Tuning(0, settings.default_offset)`, with the tone from `tone_from_description`.
    - User actions save at once. Dial-driven changes use `Store.async_delay_save(..., 10)`.
  - The tick listener on the core follows the spec's "How tuning works" and the Global Constraints:
    - It starts one background task per tick that handles RX then TX, each in its own `try`, so one radio's failure never skips the other.
    - During a pass it uses `core.target_position.range_rate`.
    - Between passes it tunes once per `(target pass, transponder uuid, tuning)` and on reconnect, using `core.aos_range_rate`. It does not read dials.
  - This task does not cover mode, tone or AOS/LOS (Task 7).

- [ ] **Step 1: Write failing tests** in `test_radio.py`, on the RS-44 pass from the test station. The fakes start with `frequency=0`.
  - `test_off_by_default_and_no_connection`.
  - `test_pretunes_at_aos`: waiting. RX gets `F rx_dial(downlink_at, aos_range_rate)` and TX gets `F tx_dial(uplink_at, aos_range_rate)`, each sent once over 5 ticks.
  - `test_tunes_every_second_with_doppler`: in the pass, each tick sends one `F` to each radio with that second's range rate, and each `F` is followed by `f`.
  - `test_rx_dial_moves_position_and_uplink`, linked:
    1. Mid-pass, set `rx_radio.frequency += 10_000`.
    2. On the next tick, `tuning.position` grows by about 10 000 Hz (within 2 Hz).
    3. The next TX `F` has moved about 10 kHz down, since RS-44 is inverting.
  - `test_delinked_rx_dial_keeps_uplink`: the same turn while de-linked leaves the TX uplink at the satellite unchanged (within 2 Hz).
  - `test_delinked_tx_dial_sets_offset`: while linked, TX is not read; while de-linked, a TX turn sets `offset`.
  - `test_quantising_radio_not_a_dial_turn` (Review Focus 2): with `rx_radio.step = 5_000`, over 10 ticks `tuning.position` stays 0.
  - `test_first_second_of_pass_ignores_dial` (Review Focus 1 and 2):
    1. Between passes, set `rx_radio.frequency` 1 MHz away.
    2. At the first in-pass tick, the saved `p` is kept and the RX is retuned.
  - `test_set_position_retunes_and_skips_dial`.
  - `test_single_frequency_correction` (SO-50, with Target set to 27607): a +1.5 kHz RX turn gives `position == 1_500`, and TX is unchanged.
  - `test_memory_per_transponder`:
    1. Set a position on RS-44.
    2. Switch to another transponder, then back.
    3. The position is restored, including after a restart.
  - `test_reset_offset_uses_default`: with `default_offset=-250`, reset gives -250.
  - `test_one_radio_down` (Review Focus 5): after `tx_radio.close()`, RX still gets `F` every tick, the state is `disconnected` and the warning is logged once.
  - `test_no_transponders_is_idle`: with ISS as Target and no transmitters, the state is `idle`, nothing is sent and nothing raises.
  - `test_skips_busy_tick`: with `rx_radio.hold` set, ticks do not queue.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all checks; everything passes.** Run `tests/test_radio.py` five times; there must be no flakiness.
- [ ] **Step 5: Commit** "feat: radio controller with Doppler and dial follow".

---

### Task 7: Mode, tone and AOS/LOS

**Files:**
- Modify: `radio.py`, `tests/test_radio.py`

**Interfaces:**
- No new public API. `RadioController` sends mode, tone and signals per the Global Constraints.
- Rejections are logged once per kind of command, through a `_rejected(kind, err)` helper with the tracker's `_command_rejected` behaviour.

- [ ] **Step 1: Write failing tests.**
  - `test_modes_sent_on_enable_and_transponder_change`:
    - On enable, RX gets `M USB 0` and TX gets `M LSB 0`, each once over 10 ticks.
    - After switching to the "Mode U Audio" BPSK entry, no `M` is sent.
    - After a reconnect, `M` is sent again.
  - `test_tone_sent_and_cleared`:
    - SO-50 prefills 67.0, so `C 670` and `U TONE 1` are sent on enable.
    - `async_set_tone(None)` sends `U TONE 0`.
    - RX never gets `C`.
  - `test_tone_rejected_keeps_tuning`: with `tx_radio.reject = {"C"}`, `F` continues every tick and one warning is logged.
  - `test_aos_los_signals`: with `signal_aos_los` on, RX gets exactly `AOS` at the first in-pass tick and `LOS` at the first tick after LOS. With it off, neither is sent.
  - `test_enable_mid_pass_sends_aos_and_disable_sends_los`.
  - `test_aos_rejected_by_real_rigctld`: with `rx_radio.reject = {"AOS", "LOS"}`, tuning continues and the warning is logged once.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all checks; everything passes.**
- [ ] **Step 5: Commit** "feat: radio modes, CTCSS tones and AOS/LOS signals".

---

### Task 8: Radio entities and docs

**Files:**
- Create: `custom_components/satpasses/number.py`, `tests/test_radio_entities.py`
- Modify:
  - Platforms: `switch.py`, `select.py`, `button.py`, `binary_sensor.py`, `sensor.py`
  - Wiring and text: `entity.py` (`RadioEntity`), `__init__.py`, `diagnostics.py`, `translations/en.json`, `README.md`
  - Tests: `tests/test_readme.py`, if it checks README sections

**Interfaces:** translation keys, which are also the unique ID suffixes, and their content:

| Key | Platform | Content |
|---|---|---|
| `radio_control` | switch | `enabled` |
| `link` | switch | `linked` |
| `transponder` | select | Options are the `labels(transponders)` keys. Unavailable with no transponder |
| `ctcss_tone` | select | `"None"` plus `f"{t:.1f}"` for each tone in `CTCSS_TONES` |
| `passband_position` | number | Hz, box, step 1, min/max ±`position_limit`. Unavailable with no transponder |
| `uplink_offset` | number | Hz, box, step 1, ±`OFFSET_LIMIT`. Unavailable with no transponder |
| `reset_position`, `reset_offset` | button | |
| `radio_state` | sensor, enum | `RadioState` values, with translated state names like `tracking_state` |
| `downlink_frequency`, `uplink_frequency`, `rx_frequency`, `tx_frequency` | sensor | `SensorDeviceClass.FREQUENCY`, Hz, `suggested_display_precision=0`, no state class |
| `rx_connected`, `tx_connected` | binary sensor | Connectivity, diagnostic; on only while enabled and connected |

- `RADIO_KEYS` is the set of these keys. `RADIO_PLATFORMS` adds `NUMBER`.
- With no radios, `radio_store` and the `RADIO_KEYS` entities are forgotten.
- `async_remove_entry` removes `radio_store`.
- README gains a "Radio control" section:
  - settings, entities and the tuning model in plain words
  - the same port needed by two servers on one machine
  - `AOS`/`LOS` for Gqrx-style receivers
  - Radio control never keys the transmitter
  - a yaml entities-card example using `192.0.2.20` and `192.0.2.21`

- [ ] **Step 1: Write failing tests** in `test_radio_entities.py`:
  - all 15 entities exist with radios configured, and none exist without them
  - Radio control on or off connects and disconnects
  - the Transponder select lists RS-44's labels, selecting one changes `transponder`, and its options change when Target changes
  - the Passband position number has range ±30 000 on RS-44 and ±10 000 on SO-50; setting it changes `tuning`, and it updates when the fake RX dial is turned mid-pass
  - Uplink offset and the CTCSS tone select round-trip
  - the reset buttons work
  - the frequency sensors match the controller's values
  - the RX/TX connected sensors
  - Radio state is `disconnected` with one fake closed
  - clearing both hosts removes every radio entity and the store
  - diagnostics show the radio summary without hosts
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run all checks; everything passes.**
- [ ] **Step 5: Commit** "feat: radio control entities and README".
