# Satellite Passes for Home Assistant

Lists the next amateur satellite passes over your station, and tells you shortly
before each one starts.

- Choose your satellites, a minimum elevation and how many passes to list.
- Each pass shows the satellite, AOS, LOS and maximum elevation. AOS and LOS are
  always at the 0° horizon, whatever minimum elevation you choose.
- Each pass fires one event before AOS. A ready-made blueprint turns it into a
  speaker announcement, a phone notification or anything else.
- Passes are calculated on your own Home Assistant, so they keep working when
  the internet is down. No account or API key is needed.

Requires Home Assistant 2026.10.4 or later.

## Install

1. In HACS, open the menu and choose **Custom repositories**.
2. Add `https://github.com/amaroq74/hass-satpasses` with the type **Integration**.
3. Download **Satellite Passes** and restart Home Assistant.
4. Go to **Settings > Devices & services > Add integration** and choose
   **Satellite Passes**.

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

HACS does not install blueprints, so import this one once:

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

Rotator and rig control, Doppler, maps, live position tracking and naked-eye
visibility.

## Releasing

1. Set `version` in `custom_components/satpasses/manifest.json`, for example
   `0.2.0`, and commit it to `main`.
2. Tag that commit with the same version and push the tag:
   `git tag v0.2.0 && git push origin v0.2.0`.

The Release workflow checks that the tag matches the manifest and publishes a
GitHub release. HACS then offers it as an update.

## License

[GPLv3](LICENSE)
