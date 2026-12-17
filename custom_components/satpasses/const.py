"""Constants for the Satellite Passes integration."""

from datetime import timedelta

DOMAIN = "satpasses"
EVENT_PASS_SOON = "satpasses_pass_soon"

CONF_LOCATION = "location"
CONF_ALTITUDE = "altitude"
CONF_SATELLITES = "satellites"
CONF_MIN_ELEVATION = "min_elevation"
CONF_PASS_COUNT = "pass_count"
CONF_LEAD_TIME = "lead_time"

DEFAULT_NAME = "Satellite Passes"
DEFAULT_MIN_ELEVATION = 10
DEFAULT_PASS_COUNT = 10
DEFAULT_LEAD_TIME = 10

AMSAT_URL = "https://www.amsat.org/amsat/ftp/keps/current/nasabare.txt"
SATNOGS_URL = "https://db.satnogs.org/api/tle/"

LOOK_AHEAD = timedelta(days=7)
LOOK_BACK = timedelta(hours=12)
DOWNLOAD_INTERVAL = timedelta(days=1)
UPDATE_INTERVAL = timedelta(hours=1)
MAX_ELEMENT_AGE = timedelta(days=14)
