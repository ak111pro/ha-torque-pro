"""Trip end against a real Home Assistant: the hub ends trips, the Trip entity relays them.

Uses the fixtures of ``tests_ha/conftest.py``. Synthetic values only.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.torque_pro.const import (
    API_PATH,
    DEFAULT_DRIVING_TIMEOUT,
    DOMAIN,
    SIGNAL_TRIP_ENDED,
    TRIP_ENDED,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .conftest import VEHICLE_ID, upload_params

TRIP_UNIQUE_ID = f"{VEHICLE_ID}_trip"


async def _upload(hass: HomeAssistant, client, **extra: str) -> None:
    response = await client.get(API_PATH, params=upload_params(**extra))
    assert await response.text() == "OK!"
    await hass.async_block_till_done()


async def _wait_past_the_timeout(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=DEFAULT_DRIVING_TIMEOUT + 2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _drive(hass: HomeAssistant, client, freezer: FrozenDateTimeFactory) -> None:
    """Half a minute of changing OBD values and trip counters, then the car stands still."""
    await _upload(hass, client, k5="80", kff1204="10.0", kff1271="1.0")
    freezer.tick(timedelta(seconds=30))
    await _upload(hass, client, k5="85", kff1204="12.5", kff1271="1.2")
    await _wait_past_the_timeout(hass, freezer)


def _trip_entity_id(hass: HomeAssistant) -> str | None:
    return er.async_get(hass).async_get_entity_id("event", DOMAIN, TRIP_UNIQUE_ID)


async def test_trip_end_fires_the_trip_event_with_the_summary(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _drive(hass, await hass_client(), freezer)

    state = hass.states.get(_trip_entity_id(hass))
    assert state.attributes["event_type"] == TRIP_ENDED
    assert state.attributes["duration_minutes"] == 0.5
    assert state.attributes["distance_km"] == 2.5
    assert state.attributes["fuel_used_l"] == 0.2
    assert state.attributes["fuel_l_per_100km"] == 8.0
    assert state.attributes["start_odometer_km"] == 12000.0
    assert state.attributes["end_odometer_km"] == 12002.5
    assert loaded_entry.runtime_data.vehicles[VEHICLE_ID].trip is None


async def test_trip_ends_while_the_trip_entity_is_disabled(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
) -> None:
    er.async_get(hass).async_get_or_create(
        "event",
        DOMAIN,
        TRIP_UNIQUE_ID,
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    summaries: list[dict[str, Any]] = []

    @callback
    def _trip_ended(summary: dict[str, Any]) -> None:
        summaries.append(summary)

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_TRIP_ENDED.format(VEHICLE_ID), _trip_ended)
    )

    client = await hass_client()
    await _drive(hass, client, freezer)
    assert hass.states.get(_trip_entity_id(hass)) is None  # disabled: never added
    vehicle = entry.runtime_data.vehicles[VEHICLE_ID]
    assert vehicle.trip is None
    assert [summary["distance_km"] for summary in summaries] == [2.5]

    # The next drive is a trip of its own instead of running on from the last one.
    await _upload(hass, client, k5="90", kff1204="20.0")
    assert vehicle.trip is not None
    assert vehicle.trip.first["ff1204"] == 20.0


async def test_unload_cancels_the_pending_trip_end(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _upload(hass, await hass_client(), k5="80")
    hub = loaded_entry.runtime_data
    assert VEHICLE_ID in hub._trip_timers

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert hub._trip_timers == {}

    await _wait_past_the_timeout(hass, freezer)
    # Nothing ran after the unload: the trip of the old hub was never ended.
    assert hub.vehicles[VEHICLE_ID].trip is not None
