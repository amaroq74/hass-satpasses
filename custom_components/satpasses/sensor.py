"""Sensors for upcoming passes and the age of the orbital data."""

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .coordinator import SatPassesConfigEntry, SatPassesCoordinator, pass_as_dict
from .entity import CoreEntity, TrackerEntity, station_device_info
from .pointing import display_elevation, rotator_azimuth
from .tracker import AntennaTracker, TrackingState


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of one station."""
    entities: list[SensorEntity] = [
        NextPassSensor(entry.runtime_data),
        DataAgeSensor(entry.runtime_data),
    ]
    if (core := entry.runtime_data.core) is not None:
        entities += [
            TargetAzimuthSensor(entry, core),
            TargetElevationSensor(entry, core),
            TrackedSatelliteSensor(entry, core),
        ]
    if (tracker := entry.runtime_data.tracker) is not None:
        entities += [
            TrackingStateSensor(entry, tracker),
            AntennaAzimuthSensor(entry, tracker),
            AntennaElevationSensor(entry, tracker),
        ]
    async_add_entities(entities)


class _SatPassesSensor(CoordinatorEntity[SatPassesCoordinator], SensorEntity):
    """Common parts of both sensors."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: SatPassesCoordinator) -> None:
        """Attach the sensor to its station's device."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{self._attr_translation_key}"
        self._attr_device_info = station_device_info(entry)

    @property
    def available(self) -> bool:
        """Return whether any tracked satellite has usable data."""
        return super().available and self.coordinator.has_data


class NextPassSensor(_SatPassesSensor):
    """AOS of the next pass, with the pass list as an attribute."""

    _attr_translation_key = "next_pass"
    _unrecorded_attributes = frozenset({"passes"})

    @property
    def native_value(self) -> datetime | None:
        """Return the soonest AOS still to come."""
        now = dt_util.utcnow()
        return next(
            (item.aos for item in self.coordinator.listed(now) if item.aos > now), None
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the pass list, including any pass in progress."""
        return {
            "passes": [
                pass_as_dict(item) for item in self.coordinator.listed(dt_util.utcnow())
            ],
            "min_elevation": self.coordinator.min_elevation,
        }


class DataAgeSensor(_SatPassesSensor):
    """Epoch of the oldest element set in use."""

    _attr_translation_key = "data_age"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> datetime | None:
        """Return the oldest epoch."""
        return self.coordinator.oldest_epoch


class TrackingStateSensor(TrackerEntity, SensorEntity):
    """What the antenna tracker is doing, with the target pass."""

    _attr_translation_key = "tracking_state"
    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, entry: SatPassesConfigEntry, tracker: AntennaTracker) -> None:
        """List the tracker's states as the sensor's options."""
        super().__init__(entry, tracker)
        self._attr_options = [state.value for state in TrackingState]

    @property
    def native_value(self) -> str:
        """Return the tracker's state."""
        return self._tracker.state.value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the pass being followed or waited for."""
        target = self._tracker.core.target_pass
        return {"target": pass_as_dict(target) if target else None}


class TrackedSatelliteSensor(CoreEntity, SensorEntity):
    """Name of the satellite whose pass is followed or waited for."""

    _attr_translation_key = "tracked_satellite"

    @property
    def native_value(self) -> str | None:
        """Return the satellite's name, or None with no target pass."""
        target = self._core.target_pass
        return None if target is None else target.satellite


class _AngleSensor(SensorEntity):
    """An angle with two decimals; azimuths in (-180, 180], due south 180.

    Only elevations have a state class: long-term statistics would average
    azimuths across north, so that 1° and 359° give 180°.
    """

    _attr_native_unit_of_measurement = "°"
    _attr_suggested_display_precision = 2


class TargetAzimuthSensor(CoreEntity, _AngleSensor):
    """Azimuth of the target satellite, or of its AOS before the pass."""

    _attr_translation_key = "target_azimuth"

    @property
    def native_value(self) -> float | None:
        """Return the azimuth in (-180, 180], as it is sent to the rotator."""
        position = self._core.target_position
        return None if position is None else rotator_azimuth(position.azimuth)


class TargetElevationSensor(CoreEntity, _AngleSensor):
    """Elevation of the target satellite, or 0 before the pass."""

    _attr_translation_key = "target_elevation"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the elevation."""
        position = self._core.target_position
        return None if position is None else display_elevation(position.elevation)


class _AntennaSensor(TrackerEntity, _AngleSensor):
    """An angle read back from the rotator."""

    @property
    def available(self) -> bool:
        """Return whether Auto track is on and the rotator is connected."""
        return self._tracker.enabled and self._tracker.connected


class AntennaAzimuthSensor(_AntennaSensor):
    """Azimuth the rotator reports."""

    _attr_translation_key = "antenna_azimuth"

    @property
    def native_value(self) -> float | None:
        """Return the azimuth in (-180, 180], as it is sent to the rotator."""
        position = self._tracker.antenna_position
        return None if position is None else rotator_azimuth(position[0])


class AntennaElevationSensor(_AntennaSensor):
    """Elevation the rotator reports."""

    _attr_translation_key = "antenna_elevation"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        """Return the elevation."""
        position = self._tracker.antenna_position
        return None if position is None else display_elevation(position[1])
