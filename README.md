# Satellite Passes for Home Assistant

Lists the next amateur satellite passes over your station, and tells you shortly
before each one starts.

- Choose your satellites, a minimum elevation and how many passes to list.
- Each pass shows the satellite, AOS, LOS and maximum elevation. AOS and LOS are
  always at the 0° horizon, whatever minimum elevation you choose.
- Each pass fires one event before AOS. A ready-made blueprint turns it into a
  speaker announcement, a phone notification or anything else.
- Optionally, an antenna rotator can follow each pass, and a receiver and
  transmitter can be tuned for Doppler shift. You need neither for pass lists
  and alerts.
- Passes are calculated on your own Home Assistant, so they keep working when
  the internet is down. No account or API key is needed.

Requires Home Assistant 2026.10.4 or later.

See the [project page](https://n6amq.com/sat-software/) for how I use it with my satellite rotator and radios.

## Install

1. Open **Settings → Marketplace** (Home Assistant 2026.11 or newer) or
   [HACS](https://hacs.xyz/) (older versions), search for **Satellite Passes**,
   download it and restart Home Assistant.
2. If it doesn't show up, open the menu there, choose **Custom repositories**,
   add `https://github.com/amaroq74/hass-satpasses` with category
   **Integration**, and search again.
3. Go to **Settings → Devices & services → Add integration → Satellite Passes**.

## Settings

You can change everything except the name later, with **Configure** on the
integration's page. Changes take effect without a restart.

| Setting | Default | Notes |
|---|---|---|
| Name | Satellite Passes | Used to name the sensors |
| Location and altitude | Your Home Assistant home | Altitude is in metres |
| Satellites | none | Choose from the AMSAT list, or type a NORAD ID and press Enter |
| Minimum elevation | 10° | Passes that peak below this are neither listed nor announced |
| Number of passes | 10 | 1 to 50. Passes are searched up to 7 days ahead |
| Alert lead time | 10 min | 1 to 120 minutes before AOS |
| Rotator host | empty | Address of your `rotctld` server. Leave empty if you have no rotator |
| Rotator port | 4533 | 1 to 65535. 4533 is the `rotctld` default |
| RX host, RX port | empty, 4532 | Address of the `rigctld` server for your receiver. Leave both hosts empty if you have no radios |
| TX host, TX port | empty, 4532 | The same for your transmitter. Both radios are needed, or neither |
| Signal AOS and LOS | off | Send `AOS` and `LOS` to the RX radio at the start and end of each pass |
| Default uplink offset | 0 Hz | The uplink offset each transponder starts with, from -100000 to 100000 |

## Sensors

- **Next pass**: AOS of the next pass that has not started. Its `passes`
  attribute holds the full list, including any pass in progress.
- **Orbital data age**: when the oldest orbital data in use was measured.

## Dashboard table

Add a **Markdown** card and paste this as its content. If you chose another name
during setup, change the sensor's name to match.

```jinja
| Satellite | AOS | LOS | Max El |
|:--|:--|:--|--:|
{% for p in state_attr('sensor.satellite_passes_next_pass', 'passes') or [] -%}
| {{ p.satellite }} | {{ as_timestamp(p.aos) | timestamp_custom('%H:%M') }} | {{ as_timestamp(p.los) | timestamp_custom('%H:%M') }} | {{ p.max_elevation }}° |
{% endfor %}
```

## Alerts

The Marketplace (or HACS) does not install blueprints, so import this one once:

[![Import the blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Famaroq74%2Fhass-satpasses%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsatpasses%2Fpass_alert.yaml)

You can also copy
[`pass_alert.yaml`](blueprints/automation/satpasses/pass_alert.yaml) to
`config/blueprints/automation/satpasses/`.

Then create an automation from **Satellite pass alert**. Make one automation per
rule, for example the office speaker in the daytime and your phone at any hour.

| Input | Default | Notes |
|---|---|---|
| Minimum elevation | 30° | The integration's own minimum also applies |
| Active from / until | 00:00 / 00:00 | May cross midnight. Equal times mean all day. Alerts outside these hours are dropped, not delayed |
| Satellites | all | Names as shown in the pass list, such as `RS-44`, or NORAD IDs |
| Actions | none | What to do. Required |

In the actions you can use `{{ spoken }}`, `{{ title }}`, `{{ message }}` and any
field of `pass`, such as `{{ pass.aos_azimuth }}`.

### Example: announce on one Google speaker

Replace the two entity names with your own text-to-speech service and speaker.
The delay keeps two alerts that are due together from talking over each other.

```yaml
- action: tts.speak
  target:
    entity_id: tts.google_translate_en_com
  data:
    media_player_entity_id: media_player.office_speaker
    message: "{{ spoken }}"
- delay: "00:00:10"
```

You hear: "RS-44 pass in 10 minutes, rising in the southwest, maximum elevation
47 degrees."

### Example: notify a phone

```yaml
- action: notify.send_message
  target:
    entity_id: notify.my_phone
  data:
    title: "{{ title }}"
    message: "{{ message }}"
```

You see: "RS-44 in 10 min" and "AOS 18:04 (az 212°), max 47°, LOS 18:25 (az 48°)".

### The event

If you would rather write your own automation, trigger on the event
`satpasses_pass_soon`. It fires once per pass, for every pass at or above the
integration's minimum elevation. If Home Assistant starts less than the lead time
before a pass, the event fires late, with the minutes that are really left.

| Field | Content |
|---|---|
| `station` | The name chosen at setup |
| `satellite`, `norad_id` | Which satellite |
| `aos`, `los`, `max_elevation_time` | ISO 8601 times in UTC |
| `max_elevation`, `aos_azimuth`, `los_azimuth` | Whole degrees |
| `duration` | Seconds |
| `minutes` | Minutes until AOS |
| `title`, `message`, `spoken` | Ready-made text, with times in your timezone |

## Antenna tracking

This is optional.
Home Assistant can point your antenna rotator at each pass. It needs a server
that speaks the Hamlib `rotctld` protocol, such as `rotctld` itself. Set the
**Rotator** section in the settings, for example host `192.0.2.10` and port
`4533`. With the host empty, none of the entities below exist.

Auto track starts off. Turn it on and Home Assistant connects to the server.
Turn it off and it lets go.

- **During a pass**, from AOS to LOS, it sends the satellite's position once a
  second.
- **Between passes**, the antenna waits at the azimuth of the next AOS, at 0°
  elevation, ready for the satellite to rise.
- If you turn Auto track on in the middle of a pass, it joins the pass where
  the satellite is now.

Azimuth is sent from −180 to 180, with north at 0, east positive and due south
at 180. Elevation is sent from 0 to 85. The target and antenna sensors use the
same ranges, with two decimals. (The pass list still gives AOS and LOS
azimuths from 0 to 360.) Only passes that reach your minimum elevation are
followed.

The server allows one connection. Home Assistant holds it only while Auto track
is on. When Auto track is off, Gpredict or another program can use the server.
If the server goes away, Home Assistant keeps trying to reconnect, then carries
on with the current position.

| Entity | Notes |
|---|---|
| **Auto track** switch | Turns tracking on and off |
| **Target** select | **Next pass** follows any satellite you chose. Or pick one satellite |
| **Stop** button | Sends `S` to the rotator and turns Auto track off |
| **Tracking state** | Off, Idle (no pass to follow), Waiting at AOS, Tracking or Disconnected |
| **Tracked satellite** | The satellite whose pass is being followed or waited for, so you can see which one **Next pass** picked. Unknown when there is none |
| **Tracked AOS** | When that pass starts, shown as a countdown. With **Target** on **Next pass** it matches the **Next pass** sensor; with one satellite chosen it counts down to that satellite's next pass. During the pass it shows how long ago AOS was, then moves on after LOS. The satellite, LOS, maximum elevation and AOS and LOS azimuths are attributes |
| **Target azimuth**, **Target elevation** | Where the satellite is now, during a pass. Before the pass, the AOS position the antenna waits at. Shown even with Auto track off |
| **Antenna azimuth**, **Antenna elevation** | Where the rotator says it is. Unavailable while Auto track is off |
| **Rotator connected** | On while Home Assistant holds the connection |

When two passes overlap, it finishes the current pass before moving on. If you
change the target, it takes effect at once.

Add an **Entities** card. If you chose another name during setup, change the
entity names to match.

```yaml
type: entities
entities:
  - switch.satellite_passes_auto_track
  - select.satellite_passes_target
  - sensor.satellite_passes_tracked_satellite
  - sensor.satellite_passes_tracked_aos
  - sensor.satellite_passes_tracking_state
  - sensor.satellite_passes_target_azimuth
  - sensor.satellite_passes_target_elevation
  - sensor.satellite_passes_antenna_azimuth
  - sensor.satellite_passes_antenna_elevation
  - binary_sensor.satellite_passes_rotator_connected
  - button.satellite_passes_stop
```

### Sky plot

Stations with a rotator or radios also get a **Sky plot** image. It shows the
pass being followed on a polar plot, with north at the top, east on the right,
the horizon as the outer ring and the zenith in the middle:

- **Blue line:** the pass's track, with a dot at AOS and a square at LOS.
- **Orange dot:** the satellite, during the pass.
- **Pink ring:** where the antenna actually is, as the rotator reports it,
  while Auto track is on. See at a glance whether it keeps up.
- **Below the plot:** the satellite, AOS and LOS in local time, and the
  maximum elevation. With no pass to follow it says **No pass**.

Between passes it shows the next pass's track. During a pass it is redrawn at
most every 2 seconds. The background is transparent, so it suits light and
dark dashboards.

```yaml
type: picture-entity
entity: image.satellite_passes_sky_plot
show_state: false
show_name: false
```

## Radio control

This is optional.
Home Assistant can tune a receiver and a transmitter through each pass,
correcting for Doppler shift, much as Gpredict does. Each radio needs its own
Hamlib `rigctld` server. Set the **RX host** and **TX host** (and the ports) in
the settings, for example `192.0.2.20` and `192.0.2.21`, both on port `4532`.
To use radio control you need both. With either empty, none of the entities
below exist. If both
servers run on one machine, give them different ports, because two servers
cannot share one. For example `rigctld -m 1035 -t 4532` and
`rigctld -m 1035 -t 4533`, with models and devices to match your radios.

Radio control starts off, like Auto track. Turn it on and Home Assistant
connects to both servers. Turn it off and it lets go. Transponder lists come
from [SatNOGS DB](https://db.satnogs.org/), downloaded with the orbital data;
only the NORAD ID is sent.

**Radio control never keys the transmitter.** It only sets the TX radio's dial
(and its mode and tone). You press the push-to-talk or send the audio yourself.

### What it does

- **During a pass** it sets both dials once a second. The RX dial is the
  downlink at the satellite, shifted for the satellite's speed toward or away
  from you. The TX dial is the uplink, shifted the other way.
- **Before a pass** the radios wait at the frequencies the pass will start on,
  and are read and set every second just as during a pass. Turn a dial before
  AOS to choose your spot for the pass. Turn Radio control off to use the
  radios for anything else.
- If you turn Radio control on in the middle of a pass, it joins the pass.
- It sets each radio's mode (for example `USB` on the RX and `LSB` on the TX
  for an inverting linear transponder) when you turn Radio control on, when a
  radio reconnects and when you change transponder.
- If one radio is unreachable, the other keeps being tuned, and the antenna
  keeps tracking. Home Assistant keeps trying to reconnect.

### Tuning

- **Passband position** is where you listen in the transponder's passband,
  in Hz from the middle. It is limited to the passband, or to ±10 000 Hz on a
  single-frequency transponder such as an FM repeater satellite.
- **Uplink offset** corrects the uplink, in Hz, for a transmitter that is a
  little off frequency, or for a transponder that is. It is limited to
  ±100 000 Hz.
- On a linear transponder the uplink moves with your position: the same way on
  a non-inverting transponder, the opposite way on an inverting one (such as
  RS-44), so your own signal stays at the same place in the passband.
- **Link RX/TX** on (the default) makes the TX follow the RX. Turn the RX dial
  and the position changes, and the TX follows. With it off the TX stays put
  when you turn the RX dial: the offset changes instead, so that the uplink
  does not move.
- Turning the TX dial changes the offset, whether Link RX/TX is on or off, so
  you can trim your uplink on the radio itself. The RX does not move.
- Turn a radio's dial and Home Assistant reads it back each second and follows
  it (a turn of more than 50 Hz), in a pass or waiting for one.
  Each transponder remembers its own position, offset and CTCSS tone, also
  after a restart.
- **CTCSS tone** is sent to the TX radio. Choose **None** for no tone. The
  tone named in a transponder's description is chosen for you the first time.
- Changing the position or offset in Home Assistant is sent on the next
  second. The reset buttons go back to the middle of the passband and to the
  default uplink offset.

### AOS and LOS signals

With **Signal AOS and LOS** on, the RX radio's server is sent `AOS` at the start
of each pass and `LOS` at the end, or when you turn Radio control off in the
middle of one. Receivers such as Gqrx use these to start and stop recording.

| Entity | Notes |
|---|---|
| **Radio control** switch | Turns radio control on and off |
| **Link RX/TX** switch | The TX follows the RX, or not |
| **Transponder** select | The target satellite's transponders. Unavailable when it has none |
| **CTCSS tone** select | None, or a standard tone, for the current transponder |
| **Passband position**, **Uplink offset** | Numbers in Hz for the current transponder |
| **Reset position**, **Reset offset** buttons | Back to the middle, and to the default offset |
| **Radio state** | Off, Idle (no pass or transponder), Waiting at AOS, Tracking or Disconnected |
| **Downlink frequency**, **Uplink frequency** | At the satellite, without Doppler |
| **QSO uplink** | The transponder's nominal uplink, for your log: the middle of its uplink passband, without Doppler, passband position or uplink offset. It changes only with the transponder. Unknown when there is no uplink, as with a beacon |
| **RX frequency**, **TX frequency** | The dial frequencies last sent, with Doppler |
| **RX connected**, **TX connected** | On while Radio control is on and the connection is held |

The **Target** select and the target sensors, including **Tracked
satellite**, work with radios alone, without a rotator. Add an **Entities** card, changing the names if you chose another
name during setup.

```yaml
type: entities
entities:
  - switch.satellite_passes_radio_control
  - switch.satellite_passes_link_rx_tx
  - select.satellite_passes_target
  - sensor.satellite_passes_tracked_satellite
  - sensor.satellite_passes_tracked_aos
  - select.satellite_passes_transponder
  - number.satellite_passes_passband_position
  - number.satellite_passes_uplink_offset
  - select.satellite_passes_ctcss_tone
  - sensor.satellite_passes_radio_state
  - sensor.satellite_passes_rx_frequency
  - sensor.satellite_passes_tx_frequency
  - binary_sensor.satellite_passes_rx_connected
  - binary_sensor.satellite_passes_tx_connected
```

## Orbital data

Orbital data is downloaded once a day from
[AMSAT](https://www.amsat.org/). Satellites missing there are looked up in
[SatNOGS DB](https://db.satnogs.org/). Only the NORAD ID is sent, never your
location. If a download fails, the saved data stays in use and the download is
tried again every hour.

## Problems

Two problems are shown under **Settings > System > Repairs**. Each disappears by
itself when it is solved.

- **No orbital data for a satellite**: neither source has usable data. The
  satellite may be very new or may have re-entered. Your others keep working.
- **Orbital data is out of date**: the newest data is over 14 days old. Passes
  are still listed and announced, but their times may be wrong.

## Not included

Maps, live position tracking and naked-eye visibility. Radio control
tunes your radios but never transmits (see Radio control above).

## Releasing

1. Set `version` in `custom_components/satpasses/manifest.json`, for example
   `0.2.0`, and commit it to `main`.
2. Tag that commit with the same version and push the tag:
   `git tag v0.2.0 && git push origin v0.2.0`.

The Release workflow checks that the tag matches the manifest and publishes a
GitHub release. The Marketplace (or HACS) then offers it as an update.

## License

[GPLv3](LICENSE)
