# Sky plot — design

Approved by the owner 2026-12-18.

## Intent

The owner wants one picture on the dashboard that shows three things together:

- the pass the station is following, drawn as its track across the sky
- where the satellite is on that track now
- where the antenna actually points

Seen together, the owner can tell at a glance whether the antenna is keeping
up with the satellite.

## Approaches

1. **An image entity the integration draws as SVG (chosen).** It needs no
   extra install, is written in Python and is tested like the rest. It
   refreshes as an image, every couple of seconds, and is not interactive.
2. Expose the track as an attribute and plot it with an existing HACS card
   such as Plotly Graph Card. It is the smallest change, but the owner must
   install and configure another card.
3. A custom dashboard card shipped with the integration. It would look the
   best, but it means JavaScript frontend code, its own build, and no test
   setup in this project.

## Design

- **Entity:** a new image entity, **Sky plot** (key `sky_plot`), on stations
  with a rotator or radios, since those have a Target to follow. It follows
  the core, and the tracker when there is one.
- **Plot layout:**
  - polar, with north at the top and east on the right
  - the outer ring is the horizon (0°), with rings at 30° and 60° and the
    zenith at the centre
  - the compass points are labelled
- **Track:** the followed pass's path, from AOS to LOS, at a point every 10
  seconds plus the exact endpoints. AOS and LOS are marked. It is calculated
  in the executor once per pass, and again if the pass's AOS or LOS moves.
- **Satellite:** a dot at its current position, shown only during the pass.
- **Antenna:** a separate marker at the rotator's read-back position, shown
  only with a rotator that is connected. The rotator's azimuth (−180 to 180)
  is drawn in the true 0–360 frame.
- **Label:** the satellite's name, plus AOS and LOS in local time and the
  maximum elevation.
- **No pass to follow:** the rings and "No pass".
- **Updates:**
  - The image is redrawn only when something it shows has changed visibly:
    the pass, the track, or a position after rounding to 0.1°.
  - It is redrawn at most once every 2 seconds. The core ticks every second,
    so a change held back is drawn on a later tick.
- **Look:**
  - plain SVG on a transparent background
  - colours that read on both light and dark dashboards
  - no new dependencies

## What's left to the builder

- the exact colours, sizes and fonts
- the SVG structure
- how drawing is split from calculating, as long as the drawing code has no
  Home Assistant imports
