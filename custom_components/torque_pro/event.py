"""Trip events: start/resume as the app reports them, and a trip end with a summary."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TorqueConfigEntry
from .const import (
    SIGNAL_TRIP_ENDED,
    TRIP_ENDED,
    TRIP_NOTICE,
    TRIP_RESUMED,
    TRIP_STARTED,
)
from .entity import TorqueEntity, async_setup_vehicle_entities
from .hub import TorqueHub, Vehicle


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TorqueConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    hub = entry.runtime_data
    async_setup_vehicle_entities(
        hass, entry, hub, lambda vehicle: [TorqueTripEvent(hub, vehicle)], async_add_entities
    )


class TorqueTripEvent(TorqueEntity, EventEntity):
    """Fires when the app reports a trip start or resume, and when the car stops being active.

    "Trip ended" means that no OBD value changed for TRIP_TIMEOUT, or for
    the Active timeout if that is longer. The hub decides that, so trips also end while this entity
    is disabled; the entity only passes the summary (distance, duration, fuel, ...) on as the event.
    """

    _attr_translation_key = "trip"

    def __init__(self, hub: TorqueHub, vehicle: Vehicle) -> None:
        super().__init__(hub, vehicle, "trip")
        self._attr_event_types = [TRIP_STARTED, TRIP_RESUMED, TRIP_NOTICE, TRIP_ENDED]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_TRIP_ENDED.format(self.vehicle.vehicle_id), self._handle_trip_end
            )
        )

    @callback
    def _handle_upload(self) -> None:
        if self.vehicle.last_notice is not None:
            event_type, message = self.vehicle.last_notice
            self._trigger_event(event_type, {"message": message})
            self.async_write_ha_state()

    @callback
    def _handle_trip_end(self, summary: dict[str, Any]) -> None:
        self._trigger_event(TRIP_ENDED, summary)
        self.async_write_ha_state()
