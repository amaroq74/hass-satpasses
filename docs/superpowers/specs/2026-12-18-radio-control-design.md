# Radio Control: Design

Status: approved 2026-12-18. Items marked **(call)** were decided by the author,
not requested by the owner.

## Intent

Let Home Assistant run the radios through a satellite pass the way Gpredict
does, so the owner can work satellites without Gpredict running. The owner
has a separate receive (RX) radio and transmit (TX) radio, each behind its own
Hamlib `rigctld` server. During a pass Home Assistant keeps both on the chosen
transponder with Doppler correction, follows the owner as they tune the RX
radio's dial, and keeps the uplink matched to the downlink. The owner works
both linear transponders (such as RS-44) and FM satellites (such as SO-50).

This builds on antenna tracking (`2026-12-17-antenna-tracking-design.md`,
updated 2026-12-18 for two-decimal angles and −180 to 180 azimuth sensors).
The antenna and the radios follow the same pass.

## Goals

- Choose a transponder for each satellite from a list downloaded from
  SatNOGS DB, like Gpredict's transponder list.
- During a pass, tune both radios once a second with Doppler correction.
- The owner tunes with the RX radio's dial. Home Assistant reads it back each
  second, works out the new position in the passband, moves the uplink to
  match, and keeps applying Doppler after the adjustment.
- De-link RX and TX to fine-tune the TX radio on its own, then link again
  keeping that fine-tuning.
- Show and set the passband position and the uplink offset, and reset each to
  its default at any time, including during a pass.
- Remember, per transponder, the passband position, the uplink offset and the
  CTCSS tone, so a satellite works the same way next pass.
- Optionally signal AOS and LOS to the RX radio.
- Configured in the Home Assistant interface, with no YAML. Stations without
  radios are unchanged.

## Non-goals

- Keying the transmitter (PTT) or any audio handling.
- Split operation on one radio, or FT-817-style VFO toggling. There are always
  two radios.
- A built-in CTCSS tone table, or importing Gpredict `.trsp` files.
- Applying SatNOGS's published frequency-drift estimates **(call)**. The
  owner's offsets cover the same need and are under their control.
- A custom dashboard card (a tuning dial or waterfall).

## Anti-goals

- Transmitting on the wrong frequency because the uplink did not follow the
  downlink, or was sent with the wrong Doppler sign.
- Fighting the owner's dial: undoing a turn of the dial, or reading Home
  Assistant's own small tuning steps or the radio's frequency rounding as a
  turn of the dial.
- A radio problem stopping antenna tracking, or the other way round.
- Radios changing when the owner has not turned Radio control on. A new or
  upgraded station starts with it off.
- Commands piling up while a radio server is slow or unreachable (same rule as
  the rotator).

## Constraints

- Two radios, always: RX and TX, each its own `rigctld` server (host and
  port). Radio control is available only when both are configured. Default
  port 4532 for both **(call)**; two servers on one machine need different
  ports, which the README says.
- Protocol: Hamlib `rigctld` over TCP, the same line protocol family as
  `rotctld`: `F <Hz>` set frequency, `f` get frequency (one line, Hz),
  `M <mode> <passband>` set mode (passband 0 = radio default),
  `C <tone>` set CTCSS tone in tenths of Hz (670 = 67.0 Hz), replies
  `RPRT <n>`. Assume no `--vfo` option on the servers **(call)**.
- AOS/LOS signalling sends the plain lines `AOS` and `LOS` to the RX server,
  as Gpredict does; Gqrx uses them to start and stop recording. A real Hamlib
  `rigctld` rejects them, so the option defaults to off.
- Tuning interval: once per second, the same timer as the rotator.
- Doppler, first order, with range rate `v` (positive when the satellite is
  moving away) and `c` the speed of light:
  - RX frequency sent = downlink at the satellite × (1 − v/c)
  - TX frequency sent = uplink at the satellite × (1 + v/c)
- Frequencies are sent as whole hertz.

## Transponder data

Source: SatNOGS DB transmitters API, the same service already used as the
fallback for orbital data, no account or key:
`https://db.satnogs.org/api/transmitters/?satellite__norad_cat_id=<id>&format=json`.

Each record has (seen 2026-12-18 for RS-44, SO-50 and AO-91): `uuid`,
`description`, `type` (`Transmitter`, `Transceiver`, `Transponder`),
`uplink_low`, `uplink_high`, `downlink_low`, `downlink_high` (Hz, any may be
null), `mode` (downlink), `uplink_mode`, `invert`, `status` (`active`,
`inactive`, `invalid`), `alive`. Examples:

- RS-44 "Mode V/U - Transponder": uplink 145.935–145.995 MHz LSB, downlink
  435.610–435.670 MHz USB, inverting.
- SO-50 "Mode V/U FM Voice CTCSS 67.0 Hz": uplink 145.850 MHz FM, downlink
  436.795 MHz FM, `uplink_high` and `downlink_high` null.
- Beacons: downlink only, uplink null.

Rules:

- Download for each tracked satellite on the same schedule as orbital data
  (daily, and when a satellite is added), and save the last good copy so it
  keeps working offline. A failed download keeps the saved list.
- List only records with `status` `active` and a downlink frequency **(call)**.
- A missing `_high` means a single frequency equal to `_low`.
- Downlink-only entries (beacons, telemetry) can be chosen; on them the TX
  radio is left alone.
- Option label: the SatNOGS description; if two on one satellite share a
  description, add the downlink frequency **(call)**.
- Transponders are identified by `uuid` in everything Home Assistant stores.
- Default transponder for a satellite with none chosen: the first `Transponder`
  or `Transceiver` with an uplink, else the first entry **(call)**.
- Tone prefill: if a transponder has no saved tone and its description
  contains "CTCSS <n> Hz", start with that tone **(call)**. Otherwise "None".

## How tuning works

For the chosen transponder Home Assistant holds two numbers, both measured at
the satellite, in Hz:

- **Passband position** `p`: the downlink's distance from the centre of the
  downlink passband. 0 is the centre. Limited to the passband's half-width.
  On a single-frequency (FM) transponder it is a downlink correction instead,
  limited to ±10 kHz (owner's choice 2026-12-18): a nudge of the RX dial for
  the satellite's frequency error.
- **Uplink offset** `o`: the uplink's distance from where the link would put
  it.

From them:

- Downlink at satellite = downlink centre + `p`
- Uplink at satellite = uplink centre + `p` (non-inverting) or uplink centre −
  `p` (inverting), then + `o`
- Except on a single-frequency transponder: uplink at satellite = uplink
  centre + `o`. A downlink correction never moves the uplink, linked or not;
  the owner corrects the uplink with `o` (tune the TX dial, or set Uplink
  offset).

Each second during a pass, with Radio control on:

1. Read the RX frequency (`f`). If it differs from the RX **baseline** by
   more than a tolerance **(call: builder picks a value of tens of Hz;
   named constant)**, the owner turned the dial: undo Doppler with the
   current range rate and set `p` from it, clamped to the passband.
2. Read the TX frequency too, linked or not. If it differs from the TX
   baseline by more than the tolerance, set `o` so that the uplink matches
   the dial; `p` does not change. Also, while de-linked, a change of `p` from the
   RX dial changes `o` so that the uplink at the satellite stays exactly
   where it was: by +Δp on an inverting transponder, −Δp on a non-inverting
   one.
3. While **linked**, a change of `p` from the RX dial moves the uplink with
   it and keeps `o`. (Amended 2026-12-18 at the owner's request: the TX dial
   was first read only while de-linked.)
4. Compute both frequencies for this second, apply Doppler, send `F` to each.
5. Read each radio's frequency back right after its `F`; that reading is the
   radio's new baseline **(call)**. Comparing the dial with what the radio
   actually holds, not with what was sent, means a radio that rounds to its
   tuning or channel step (for example 5 kHz in FM) is never mistaken for a
   turn of the dial.

The dial is not read (steps 1 and 2 are skipped, and only a new baseline is
taken) in the first second of a pass, and in the second after a reconnect, a
transponder change, a mode change, or a new Passband position or Uplink
offset set from Home Assistant **(call)**. So the saved spot always wins at
the start of a pass, even if the owner tuned elsewhere between passes.

Linking again keeps the current `o`, so de-linked fine-tuning carries over.

**Between passes**, with Radio control on: once the previous pass ends (or
Radio control is turned on, the target or transponder changes, or the radios
reconnect), tune both radios to the next pass's starting spot with the Doppler
shift at its AOS, so the downlink is in the receiver's passband as the
satellite rises. Dials are not read between passes **(call)**; the position
and offset entities still work.

**Start of a pass:** the radios start at the transponder's saved `p` and `o`
(the last values used), or the defaults the first time: `p` = 0, `o` = the
station's default uplink offset.

**Mode:** each radio's mode is set from the transponder (downlink `mode` to
RX, `uplink_mode` to TX) when Radio control turns on, the transponder changes,
or the radio reconnects; not every second, so the owner's filter choices are
not reset **(call)**. Only `USB`, `LSB`, `CW`, `FM` and `AM` are sent; other
SatNOGS modes (digital ones such as BPSK) leave the radio's mode alone
**(call)**.

**Tone:** if the transponder's tone is set, send `C` to the TX radio when
Radio control turns on, the transponder or tone changes, or TX reconnects.
Turning the tone to "None" clears it. If the radio rejects tones, log one
warning and keep tuning. Whether to also send Hamlib's tone-enable function
is left to the builder, as long as "None" turns tone encoding off.

**AOS/LOS signalling:** with the option on, send `AOS` to the RX server at
AOS and `LOS` at LOS. Turning Radio control on mid-pass sends `AOS`; turning
it off mid-pass sends `LOS` **(call)**, so recordings are paired. A rejected
signal is logged once.

**Connection:** each radio is connected only while Radio control is on, with
the rotator's timeout and backoff rules. One radio failing does not stop the
other from being tuned **(call)**.

## Architecture (approach chosen by the owner)

Considered:

1. **Shared pass core with two controllers (chosen).** The part of the
   antenna tracker that chooses the target pass and calculates the position
   each second moves into a shared core, which also calculates range rate.
   The antenna tracker and a new radio controller both follow it.
2. A separate radio controller copying the tracker's pattern: no change to
   working code, but duplicated timing and target logic, two orbit
   calculations a second, and near an overlap the antenna and radios could
   follow different passes.
3. One station controller for rotator and radios: fewest parts, but one class
   managing three connections and two on/off switches.

The owner chose 1 so that the antenna and radios always follow the same pass.

Consequences:

- The core owns the Target choice, the target pass, the 1 Hz timer, and the
  per-second position and range rate. It exists when a rotator or radios (or
  both) are configured. The Target select, Target azimuth and Target
  elevation sensors belong to the core, so they also exist on a station with
  radios and no rotator.
- A new **Tracked satellite** sensor, owned by the core, shows the name of
  the satellite whose pass is being followed or waited for, and "unknown" when
  there is none. It makes clear which satellite "Next pass" has picked
  (requested by the owner 2026-12-18). It exists whenever the core does, and
  updates the moment the target pass changes.
- Turning Auto track off does not stop the core; neither does turning Radio
  control off. The target sensors keep working as today.
- The existing `rotctld` client's connection, timeout and error handling are
  shared with a new `rigctld` client.
- Existing entity IDs and unique IDs stay as they are, so dashboards and
  history keep working. Existing tests for the tracker must keep passing,
  changed only where the core's API moves.

## Settings

A collapsed **Radios** section in the station's settings, like Rotator:

| Setting | Default | Notes |
|---|---|---|
| RX host | empty | Address of the RX radio's `rigctld` |
| RX port | 4532 | |
| TX host | empty | Address of the TX radio's `rigctld` |
| TX port | 4532 | |
| Signal AOS/LOS to RX | off | Sends `AOS`/`LOS` lines, as Gpredict does |
| Default uplink offset | 0 Hz | Used for transponders with no saved offset, and by Reset offset |

Both hosts empty: no radio entities and nothing changes. Only one host filled
in: the form shows an error **(call)**. Clearing both hosts removes the radio
entities and their saved state, as clearing the rotator host does.

## Entities

Added per station when radios are configured. Names are the default English
strings.

| Entity | Type | Content |
|---|---|---|
| Radio control | switch | On/off. Remembered; off on a new station |
| Transponder | select | Transponders of the target pass's satellite (or the chosen satellite). Choice remembered per satellite. Unavailable with no target or no transponder data |
| Link RX/TX | switch | Linked by default. Remembered **(call)** |
| Passband position | number, Hz | `p`. Updates as the owner turns the RX dial; setting it retunes on the next second. Range: the passband's half-width each way, or ±10 kHz on a single-frequency transponder. Remembered per transponder |
| Uplink offset | number, Hz | `o`. Settable. Range ±100 kHz **(call)**, wide enough never to fight the TX dial. Remembered per transponder |
| CTCSS tone | select | "None" and the standard tones. Remembered per transponder |
| Reset position | button | Sets `p` to 0 |
| Reset offset | button | Sets `o` to the station's default offset |
| Radio state | sensor (enum) | `off`, `idle`, `waiting`, `tracking`, `disconnected` (either radio), as for the antenna |
| Downlink frequency, Uplink frequency | sensors, Hz | At the satellite. Uplink unknown on a downlink-only transponder |
| RX frequency, TX frequency | sensors, Hz | As sent to each radio, with Doppler |
| RX connected, TX connected | binary sensors (connectivity, diagnostic) | |

Frequency sensors show whole hertz; the dashboard's unit conversion can show
MHz **(call)**. Number entities' ranges change with the transponder.

The Passband position and Uplink offset numbers are also settable from
automations, like any number entity.

## Storage

Remembered across restarts, per station: Radio control on/off, link state,
the chosen transponder per satellite (by NORAD ID), and per transponder (by
`uuid`) the passband position, uplink offset and tone. Transponder data is
saved like orbital data. Removing the station or clearing the radio hosts
deletes it.

## Testing

- Fake `rigctld` servers on 127.0.0.1, like the fake `rotctld`, that record
  commands, can be "tuned" by the test to imitate the owner's dial, and can
  reject commands.
- Doppler and the tuning arithmetic as pure functions, with worked examples
  for inverting and non-inverting transponders, single-frequency
  transponders, clamping, de-linked compensation and the tolerance.
- No real coordinates, addresses or NORAD data beyond public examples.

## Left to the builder

- Module and class names, and how the core's API is shaped.
- The dial tolerance value, within the rule above.
- Whether to send Hamlib's tone-enable function with `C`.
- Logging wording, following the rotator's once-per-problem rule.

## Open

None at this time.
