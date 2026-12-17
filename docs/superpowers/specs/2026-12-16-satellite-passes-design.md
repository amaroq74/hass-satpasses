# Satellite Passes for Home Assistant: Design

Status: approved 2026-12-16. Items marked **(call)** were decided by the author,
not requested by the owner.

## Intent

A Home Assistant custom integration that lists the next N amateur satellite
passes over the owner's station and announces them shortly before they start. The
owner is a licensed amateur operator who already uses Gpredict. Understood
purpose: see at a glance in Home Assistant which passes are worth working, and
be told before they start.

## Goals

- Configurable list of satellites.
- Configurable minimum elevation. Passes that peak below it are not listed.
- Configurable number of passes to list.
- Each pass shows satellite, AOS, LOS and maximum elevation.
- AOS and LOS are always at the 0° horizon, whatever the elevation setting.
- One alert per pass, before AOS, delivered by Home Assistant automations so it
  can go anywhere, such as a single Google speaker. A ready-made blueprint means
  the owner fills in a form instead of writing an automation.
- Everything is configured in the Home Assistant interface, with no YAML.

## Non-goals for this version

Rotator control, rig/frequency control, Doppler, maps, live position tracking,
naked-eye visibility, and a custom dashboard card. Rotator and rig control may
come later, so prediction code stays separate from Home Assistant code.

## Anti-goals

- Flooding the owner with alerts. At a 10° minimum, 13 of the owner's
  satellites gave 45 passes in one day at a sample location.
- Times that disagree with Gpredict by more than a few seconds when both use
  the same orbital data.
- Silently showing wrong passes from old orbital data.

## Constraints

- Home Assistant 2026.10.4 or later **(call)**, on Python 3.14.2+. Lowered from
  2026.12 during planning: the newest published test framework runs 2026.10.4.
- Installable through HACS as a custom repository.
- The GitHub repository may be public. Never commit the owner's coordinates;
  tests and examples use made-up locations.
- Prediction is CPU work and must run in the executor, not the event loop.

## Approaches considered

1. **Local calculation with Skyfield (chosen by the owner).** No account or
   key, works through internet outages, one small daily download. Adds the
   Skyfield library. Measured on a desktop PC (Ryzen 5 5600X), 13 satellites:
   0.09 s for 2 days, 0.26 s for 7 days, about 45 MB total process memory.
2. **External prediction service such as N2YO.** Less calculation code, but
   needs an API key, has request limits, sends the station location to a third
   party, and fails when the service does.

For delivering alerts:

1. **Event plus automation blueprint (chosen by the owner).** The integration
   decides when; automations decide what to do. Reaches any device and allows
   several rules. Needs a one-time blueprint import and an automation.
2. **Built-in notification targets (first design, replaced).** Less setup, but
   only reaches `notify` entities. Google speakers are media players that need
   a text-to-speech action, so they could not be targeted.

## Behaviour

### Setup and options

One config entry per station location. Initial setup and later changes offer
the same settings; changes take effect without restarting Home Assistant.

| Setting | Default | Rules |
|---|---|---|
| Name | "Satellite Passes" | Setup only |
| Location | Home Assistant home location and elevation | Latitude, longitude, altitude in metres |
| Satellites | none | At least one. Searchable multi-select of names from the AMSAT feed; NORAD IDs can also be typed in |
| Minimum elevation | 10° | 0 to 90. Compared with the pass's peak |
| Number of passes | 10 | 1 to 50 |
| Alert lead time | 10 min | 1 to 120; shared by all automations |

Satellites are stored by NORAD ID; names are for display. If the feeds cannot
be reached during setup, the form explains this and still accepts typed NORAD
IDs **(call)**. A typed ID must be a positive integer. An ID with no data is
accepted and reported as described under Problems.

### Pass list

- A pass runs from its rise through 0° to its set through 0° for the station.
- List every tracked satellite's passes with LOS in the future and peak
  elevation at or above the minimum, sorted by AOS, cut to N.
- A pass in progress stays in the list, with its true AOS, until LOS.
- Overlapping passes of different satellites are separate rows.
- Search up to 7 days ahead **(call)**. Fewer than N results is normal, not an
  error. Satellites that never rise or never set yield no passes.

Each pass has: `satellite`, `norad_id`, `aos`, `los`, `max_elevation`,
`max_elevation_time`, `duration` (seconds), `aos_azimuth`, `los_azimuth`.
Times are timezone-aware ISO 8601 in UTC; angles are whole degrees for
display, but filtering uses unrounded values.

### Entities

- **Next pass** (timestamp sensor): AOS of the soonest listed pass that has
  not started; unknown if there is none. Attributes: `passes` (the full list,
  including any in progress) and the minimum elevation in use. `passes` is
  excluded from the recorder so history does not grow.
- **Orbital data age** (diagnostic timestamp sensor) **(call)**: the oldest
  element-set epoch among tracked satellites.

State changes at each AOS and LOS by timer, not by polling. Predictions are
recalculated after a data download, a settings change, startup, and at least
every 6 hours **(call)**.

### Alerts

The integration fires the Home Assistant event `satpasses_pass_soon` once per
pass, at AOS minus lead time. There is no event at AOS.

- It fires for every predicted pass at or above the list's minimum elevation,
  not just the N listed. Automations narrow this down.
- If Home Assistant starts, or the settings change, inside a pass's lead
  window, fire at once with the actual minutes remaining. Never fire after AOS.
- After a restart, wait until Home Assistant has fully started, so automations
  and the devices they use are ready.
- Never fire twice for one pass, including across restarts and small AOS
  shifts from new orbital data. Two predictions are the same pass when the
  NORAD ID matches and their AOS to LOS intervals overlap. Remember fired
  passes on disk until LOS.

Event data: every field of a listed pass, plus `station` (the entry's name),
`minutes`, and ready-made text with times in Home Assistant's local timezone:

    title:   RS-44 in 10 min
    message: AOS 18:04 (az 212°), max 47°, LOS 18:25 (az 48°)
    spoken:  RS-44 pass in 10 minutes, rising in the southwest, maximum
             elevation 47 degrees.

### Blueprint

`blueprints/automation/satpasses/pass_alert.yaml`, imported once from a README
link. HACS does not install blueprints. One automation per rule, for example
the office speaker in the daytime and a phone at any hour.

| Input | Default | Rules |
|---|---|---|
| Minimum elevation | 30° | Compared with the whole-degree value shown **(call)** |
| Active from / until | 00:00 / 00:00 | Local time; may cross midnight; equal times mean all day. Alerts outside are dropped, not delayed |
| Satellites | all | Names (any letter case) or NORAD IDs |
| Actions | none, required | Any actions; `title`, `message`, `spoken` and `pass` are available |

### Orbital data

- Primary: AMSAT, `https://www.amsat.org/amsat/ftp/keps/current/nasabare.txt`
  (name line plus two element lines; 14 KB, 95 satellites when checked).
- Fallback, only for tracked satellites missing from AMSAT: SatNOGS DB,
  `https://db.satnogs.org/api/tle/?format=json&norad_cat_id=<id>`
  (JSON list with `tle0`, `tle1`, `tle2`, `norad_cat_id`). The per-ID filter
  was tested; an unknown ID returns an empty list. `tle0` can be a catalogue
  name (RS-44 is "BREEZE-KM R/B"), so a name already known from AMSAT wins.
- CelesTrak is not used: it timed out twice when checked on 2026-12-16.
- Download daily **(call)**. On failure, retry hourly and keep using saved
  data. Reject malformed records individually without losing good ones.
- Never replace an element set with one that has an older epoch.
- Save the last good data with Home Assistant's storage helper and load it at
  startup, so passes are available immediately and without internet.
- Use a generic User-Agent; send no location or personal details.

### Problems

Shown in Home Assistant's Repairs, cleared automatically when resolved:

- A tracked satellite has no orbital data from any source. Others keep
  working. Known case: HADES-ICM (63492) is in neither feed today.
- A tracked satellite's elements are over 14 days old **(call)**. Its passes
  and alerts continue.

If no tracked satellite has data, the sensors are unavailable.

## Structure

`custom_components/satpasses/` **(call: domain `satpasses`)**, with three parts
that can be understood and tested separately:

- **Prediction:** elements, station and time range in; passes out. Skyfield
  only, no Home Assistant imports, no network. Uses Skyfield's built-in time
  data so nothing else is downloaded.
- **Orbital data:** fetch, parse, merge, save.
- **Home Assistant layer:** config and options flow, coordinator, sensors,
  alert events, repairs, diagnostics with location redacted.

Also in the repository: `hacs.json`, README with install steps and a
ready-to-paste Markdown table card and speaker and phone alert examples, the
blueprint, English strings, GPLv3 license **(call,
matching the owner's esphome-rotator-controller)**,
and GitHub Actions for tests, lint, hassfest and HACS validation.

Dashboard table produced by the README card:

    Satellite  AOS    LOS    Max El
    RS-44      18:04  18:25  47°
    SO-50      18:41  18:54  23°

## Testing

Test-first, with `pytest-homeassistant-custom-component`; no test uses the
network.

- **Prediction:** fixed elements, station and dates compared with independent
  reference passes (Gpredict's SGP4 code or direct `sgp4`), AOS/LOS within
  5 s and peak within 0.5°. Filtering at the threshold, pass in progress,
  satellite that never rises, satellite that never sets.
- **Orbital data:** recorded samples, malformed records, fallback, outage with
  saved data, older-epoch rejection.
- **Home Assistant layer:** setup and options, sensor changes at AOS and LOS,
  repairs appearing and clearing.
- **Alerts:** lead time, elevation, restart inside the lead window, waiting for
  startup, no duplicates after reload or new orbital data, text content.
- **Blueprint:** elevation, satellites by name and ID, active hours across
  midnight, and an action receiving the spoken text.

Final check by the owner: compare a day of passes with Gpredict, and receive
one real alert on the Google speaker.

## Left to the builder

Module names, coordinator details, form layout and wording, storage schema,
lint setup, and exact pinned Skyfield version (1.55 is current).
