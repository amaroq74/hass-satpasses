# Antenna Tracking: Design

Status: approved 2026-12-17. Items marked **(call)** were decided by the author,
not requested by the owner.

## Intent

Let Home Assistant point the owner's antenna rotator at each satellite pass
the integration already predicts. The owner runs a rotator server that speaks
the Hamlib `rotctld` protocol and protects its own cable wrap and motion, so
the integration only has to say where the satellite is, once a second. This
builds on the existing station (see `2026-12-16-satellite-passes-design.md`),
whose first version listed rotator control as a later addition.

## Goals

- During a pass, send the satellite's position to the rotator server once per
  second.
- Between passes, park the antenna at the next pass's AOS azimuth, 0°
  elevation, so it is ready when the satellite rises.
- Show the antenna's real position, read back from the server, in Home
  Assistant.
- Turn tracking on and off, and choose which satellite to follow, from the
  dashboard and from automations.
- Configured in the Home Assistant interface, with no YAML. Stations without
  a rotator are unchanged.

## Non-goals

- Doppler or radio (`rigctld`) control.
- Motion planning: deadbands, rate limits, north-crossing or flip modes,
  wrap handling. The rotator server does all of this.
- A park position after LOS, manual pointing actions, and a custom dashboard
  (sky-plot) card. These may come later.
- More than one rotator per station.

## Anti-goals

- The antenna moving when the owner has not turned tracking on. A new or
  upgraded station starts with tracking off.
- Pointing at the wrong place: an azimuth sign or range error, or a stale
  position sent late after a slow connection.
- Commands piling up while the server is slow or unreachable.
- Slowing Home Assistant: Skyfield work stays off the event loop.

## Constraints

- The rotator server is the owner's own controller speaking the `rotctld`
  protocol. It answers `P` immediately, not after the move, and accepts only
  one client at a time.
- Protocol: Hamlib `rotctld` over TCP. The commands used are `P <az> <el>`
  (set position), `p` (get position) and `S` (stop). The server replies
  `RPRT <n>` to `P` and `S` (0 means success) and two lines, azimuth then
  elevation, to `p`.
- Azimuth sent in the range −180 to 180: 0 is north, positive is east
  (clockwise), so 90 is east and 270° true is sent as −90. Due south is sent
  as 180, never −180. The server handles the wrap and allows full rotation.
- Elevation sent in the range 0 to 85: values above 85 are sent as 85, values
  below 0 as 0.
- Positions are sent once per second during a pass.
- Same Home Assistant and Python versions as the rest of the integration.
- Never commit the owner's coordinates or rotator address.

## Approaches considered

1. **Part of each station, set in its settings (chosen by the owner).** An
   optional rotator address in the station's settings adds the tracking
   entities to that station's device. Reuses the station's pass predictions
   and minimum elevation directly. One rotator per station.
2. **Rotator as a sub-entry of a station.** Allows several rotators per
   station, each with its own server and satellites. More setup code and
   screens for a need the owner does not have. Can be added later without
   breaking approach 1.
3. **Integration publishes az/el; the owner's automation drives the rotator.**
   Least integration code, but a once-a-second automation is clumsy, and
   connection handling and readback would fall on the owner.

## Behaviour

### Settings

A collapsed **Rotator** section in both the setup form and the Configure form
**(call: a section of the existing form, not a separate step)**:

| Setting | Default | Rules |
|---|---|---|
| Rotator host | empty | Empty means no rotator: no tracking entities, no connection |
| Rotator port | 4533 | 1 to 65535; 4533 is the `rotctld` default |

Changing these reloads the station, like other settings. Existing stations
upgrade with an empty host **(call)**. Diagnostics redact the host.

### Which pass is tracked

- Only passes at or above the station's minimum elevation are tracked
  **(call: same rule as alerts)**.
- The **Target** select chooses between **Next pass** (any tracked satellite)
  and one tracked satellite by name.
- The target pass is the pass in progress, if any, otherwise the next one to
  rise, among the passes the target allows.
- When passes overlap, keep tracking the current pass until its LOS, then
  move on **(call: the owner did not answer; this was the stated default)**.
- If tracking is turned on mid-pass, or the station starts mid-pass, join the
  pass at the satellite's current position.
- Changing the target takes effect at once, including mid-pass.

### What is sent

While tracking is on and the server is connected:

- **During the target pass (AOS to LOS):** every second, compute the
  satellite's azimuth and elevation for that moment, convert as in
  Constraints, and send `P <az> <el>` with two decimal places (changed 2026-12-18 at the owner's request).
- **Between passes:** send `P <AOS azimuth> 0` for the next target pass once,
  as soon as the previous pass ends, tracking is turned on, the target
  changes, or new predictions move that pass's AOS azimuth by a degree or
  more **(call)**. Send it again after every reconnect.
- **No target pass in the next 7 days:** send nothing.
- If the previous command has not been answered when the next second comes,
  skip that second rather than queue it. Always send the position for the
  current moment, never a late one.
- A command times out after 2 s **(call)**; the connection is then treated
  as lost.

Turning tracking off sends nothing further and does not stop the rotator
mid-move. The **Stop** button sends `S` and turns tracking off.

### Readback

Send `p` once per second while a target pass is in progress, and every 10 s
otherwise **(call)**, only while Auto track is on (see Connection). A reply that cannot be parsed is logged and
leaves the last good value.

### Connection

- The server accepts only one client, so Home Assistant connects only while
  Auto track is on, and disconnects when it is turned off **(call)**. That
  leaves the server free for Gpredict or other tools whenever tracking is
  off.
- The Stop button connects if needed, sends `S`, then disconnects.
- When it fails, retry after 5 s, doubling to at most 60 s **(call)**. Log
  the first failure as a warning and the recovery as info, not every retry.
- An `RPRT` other than 0 is logged, and the connection stays up.

### Entities

Added to the station's existing device when a rotator host is set. Names below
are as seen in the default English strings.

| Entity | Type | Content |
|---|---|---|
| Auto track | switch | Tracking on or off. Remembered across restarts; off on a new station |
| Target | select | **Next pass**, or one tracked satellite by name. Stored by NORAD ID and remembered across restarts; falls back to Next pass if that satellite is removed from the station **(call)** |
| Tracking state | sensor (enum) | `off`, `idle` (no target pass), `waiting` (at AOS azimuth), `tracking`, `disconnected`. `off` wins over `disconnected` **(call)** |
| Target azimuth, Target elevation | sensors, ° | Where the target satellite is now. Updated every second during any target pass, whether Auto track is on or off **(call)**, so a pass can be watched without moving the antenna. While waiting for a pass, the AOS position requested from the antenna: the sent AOS azimuth and 0° elevation (changed 2026-12-18). Unknown when idle |
| Antenna azimuth, Antenna elevation | sensors, ° | Last position read back from the server. Unavailable while disconnected, including whenever Auto track is off |
| Rotator connected | binary sensor (connectivity, diagnostic) | Whether Home Assistant holds the connection. Off whenever Auto track is off |
| Stop | button | Sends `S` and turns tracking off |

Position sensors show two decimals (changed 2026-12-18 at the owner's
request; was whole degrees). Their azimuths are shown in (−180, 180], the
same convention as the commands, with due south as 180 (changed 2026-12-18
at the owner's request; was 0–360). The pass list keeps 0–360. The commands
use two decimals. The tracking state's
attributes include the target pass, in the same shape as a listed pass.

### Dashboard

The README gains a tile/entities card example. For example:

    Auto track        [on ]      Target      Next pass
    Tracking state    tracking   RS-44, LOS 18:25
    Target az/el      212° / 31°
    Antenna az/el     211° / 30°
    Rotator connected  ✓          [ Stop ]

## Structure

Same three-part split as the rest of the integration:

- **Pointing** (no Home Assistant imports): the satellite's azimuth and
  elevation at a given moment, from its elements and the station; the
  conversion to the rotator's ranges; choosing the target pass from a pass
  list, the target setting, the current pass and the time.
- **Rotator client** (asyncio only, no Home Assistant imports): connect,
  `P`, `p`, `S`, timeouts and reply parsing.
- **Home Assistant layer:** the tracker (1-second timer, state machine,
  reconnects), the new switch, select, binary sensor and button platforms,
  extra sensors, settings section, strings, diagnostics.

The 1-second position calculation runs in the executor. Whether to compute
each second or the whole pass ahead of time is left to the builder, as long
as the sent position is for the current second.

## Testing

Test-first, as before. No test uses the network beyond a fake `rotctld`
server on localhost.

- **Pointing:** azimuth conversion at 0, 90, 179.9, 180, 180.1, 270 and
  359.9; elevation clamping at −1, 0, 85 and 89; positions agree with
  Skyfield's own altaz within 0.1°; target selection for overlaps, a chosen
  satellite, mid-pass start, and no pass.
- **Rotator client:** against a fake server: replies, `RPRT` errors,
  unparseable readback, timeouts, server closing the connection.
- **Tracker:** with frozen time and the fake server: one `P` per second
  during a pass, AOS azimuth sent between passes and after reconnect, no
  commands while off, Stop, skipped seconds when the server is slow, backoff,
  state sensor values, switch restored after restart, no entities and no
  connection without a host.

Final check by the owner: watch one real pass with the rotator server,
comparing the antenna's readback with Gpredict.

## Left to the builder

Module names, state-machine details, the exact timer helper, the
precompute-or-compute-per-second choice, test fixtures, form wording, and
README wording.
