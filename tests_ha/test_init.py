"""Entry setup and unload, the upload endpoint and deleting devices and the entry."""

from __future__ import annotations

from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import (
    ClientSessionGenerator,
    WebSocketGenerator,
)

from custom_components.torque_pro.const import (
    API_PATH,
    CONF_EMAIL,
    DOMAIN,
    LEGACY_API_PATH,
    TRIP_STARTED,
)
from custom_components.torque_pro.hub import TorqueHub
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import PHONE_ID, VEHICLE_ID, VEHICLE_NAME, stored, upload_params

# Synthetic position (open sea), not a real place of anyone.
LATITUDE, LONGITUDE = 1.25, 2.5


def _entity_id(hass: HomeAssistant, platform: str, key: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{VEHICLE_ID}_{key}")


def _state(hass: HomeAssistant, platform: str, key: str):
    entity_id = _entity_id(hass, platform, key)
    assert entity_id is not None, f"no {platform} entity for {key}"
    return hass.states.get(entity_id)


def _device(hass: HomeAssistant) -> dr.DeviceEntry | None:
    devices = dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, VEHICLE_ID)})
    assert len(devices) <= 1
    return devices[0] if devices else None


def _store_key(entry: MockConfigEntry) -> str:
    return f"{DOMAIN}.{entry.entry_id}"


async def _upload(hass: HomeAssistant, client, **extra: str) -> None:
    response = await client.get(API_PATH, params=upload_params(**extra))
    assert response.status == 200
    assert await response.text() == "OK!"  # anything else makes the app retry the upload
    await hass.async_block_till_done()


# --- setup and unload -----------------------------------------------------------


async def test_setup_restores_stored_vehicles_and_unload_saves_them(
    hass: HomeAssistant, entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    key = _store_key(entry)
    hass_storage[key] = stored(
        entry,
        {
            "vehicles": {
                VEHICLE_ID: {
                    "name": VEHICLE_NAME,
                    "phone_id": PHONE_ID,
                    "profile": {"Name": VEHICLE_NAME, "Odometer": "12000"},
                    "sensors": {"5": {"full_name": "Engine Coolant Temperature", "created": True}},
                    "odometer_correction": 500.0,
                }
            },
            "sessions": {},
            "last_vehicle_of_phone": {PHONE_ID: VEHICLE_ID},
        },
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert isinstance(entry.runtime_data, TorqueHub)

    # The stored vehicle has its device and entities before the app sends anything.
    assert _device(hass).name == VEHICLE_NAME
    unique_ids = {
        registry_entry.unique_id
        for registry_entry in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert unique_ids == {
        f"{VEHICLE_ID}_{key}"
        for key in (
            "active",
            "location",
            "trip",
            "odometer_reading",
            "odometer_correction",
            "last_upload",
            "odometer",
            "tank_capacity",
            "pid_5",
        )
    }
    assert float(_state(hass, "sensor", "odometer").state) == 12500.0
    assert float(_state(hass, "number", "odometer_reading").state) == 12500.0
    # The correction number is disabled by default: registered, but without a state.
    assert _entity_id(hass, "number", "odometer_correction") is not None
    assert hass.states.get(_entity_id(hass, "number", "odometer_correction")) is None

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": _entity_id(hass, "number", "odometer_reading"), "value": 12750},
        blocking=True,
    )
    assert float(_state(hass, "sensor", "odometer").state) == 12750.0

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    # Unload writes at once instead of waiting for the delayed save.
    assert hass_storage[key]["data"]["vehicles"][VEHICLE_ID]["odometer_correction"] == 750.0
    assert _state(hass, "sensor", "odometer").state == STATE_UNAVAILABLE


# --- the upload endpoint ----------------------------------------------------------


async def test_upload_creates_the_vehicle_and_its_entities(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, hass_client: ClientSessionGenerator
) -> None:
    client = await hass_client()
    assert _device(hass) is None

    await _upload(
        hass,
        client,
        k5="90",
        kd="50",
        kff1005=str(LONGITUDE),
        kff1006=str(LATITUDE),
        kff1239="8",
        userFullName5="Engine Coolant Temperature",
        userShortName5="Coolant",
        userUnit5="°C",
        notice="Trip started",
    )

    device = _device(hass)
    assert device.name == VEHICLE_NAME
    assert device.model == "petrol, 1500 kg"

    coolant = _state(hass, "sensor", "pid_5")
    assert float(coolant.state) == 90.0
    assert coolant.attributes["unit_of_measurement"] == "°C"
    assert coolant.attributes["short_name"] == "Coolant"
    assert float(_state(hass, "sensor", "pid_d").state) == 50.0
    assert float(_state(hass, "sensor", "odometer").state) == 12000.0
    assert _state(hass, "binary_sensor", "active").state == STATE_ON

    tracker = _state(hass, "device_tracker", "location")
    assert (tracker.attributes["latitude"], tracker.attributes["longitude"]) == (
        LATITUDE,
        LONGITUDE,
    )
    assert tracker.attributes["gps_accuracy"] == 8

    trip = _state(hass, "event", "trip")
    assert trip.attributes["event_type"] == TRIP_STARTED
    assert trip.attributes["message"] == "Trip started"

    # A later upload updates the same entities.
    await _upload(hass, client, k5="91")
    assert float(_state(hass, "sensor", "pid_5").state) == 91.0


async def test_upload_by_post_and_on_the_legacy_path(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, hass_client: ClientSessionGenerator
) -> None:
    client = await hass_client()
    response = await client.post(LEGACY_API_PATH, data=upload_params(k5="88"))
    assert response.status == 200
    assert await response.text() == "OK!"
    await hass.async_block_till_done()
    assert float(_state(hass, "sensor", "pid_5").state) == 88.0


async def test_upload_needs_authentication(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    client = await hass_client_no_auth()
    response = await client.get(API_PATH, params=upload_params(k5="90"))
    assert response.status == 401
    assert loaded_entry.runtime_data.vehicles == {}


async def test_upload_with_another_email_is_answered_but_ignored(
    hass: HomeAssistant, hass_client: ClientSessionGenerator
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Torque Pro", data={}, options={CONF_EMAIL: "other@example.com"}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await _upload(hass, await hass_client(), k5="90")  # sent with EMAIL, not the filter's
    assert entry.runtime_data.vehicles == {}
    assert _device(hass) is None


# --- deleting a vehicle device and the entry -----------------------------------------


async def test_vehicle_device_can_be_deleted_and_comes_back_with_the_next_profile(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    hass_ws_client: WebSocketGenerator,
) -> None:
    # Set up before the first client: creating a client freezes the HTTP routes.
    assert await async_setup_component(hass, "config", {})
    ws_client = await hass_ws_client(hass)
    client = await hass_client()
    await _upload(hass, client, k5="90")
    device = _device(hass)
    assert device is not None

    response = await ws_client.remove_device(device.id)
    assert response["success"]
    await hass.async_block_till_done()

    assert _device(hass) is None
    assert VEHICLE_ID not in loaded_entry.runtime_data.vehicles
    assert not er.async_entries_for_config_entry(er.async_get(hass), loaded_entry.entry_id)

    # The app sends its profile with every upload: the vehicle and its entities return.
    await _upload(hass, client, k5="91")
    assert _device(hass) is not None
    assert VEHICLE_ID in loaded_entry.runtime_data.vehicles
    assert float(_state(hass, "sensor", "pid_5").state) == 91.0


async def test_vehicle_device_is_kept_while_the_entry_is_not_loaded(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    hass_ws_client: WebSocketGenerator,
) -> None:
    assert await async_setup_component(hass, "config", {})
    ws_client = await hass_ws_client(hass)
    await _upload(hass, await hass_client(), k5="90")
    device = _device(hass)
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()

    response = await ws_client.remove_device(device.id)
    # Refused: the stored vehicle would bring the device back at the next setup.
    assert not response["success"]
    assert _device(hass) is not None


async def test_removing_the_entry_deletes_its_vehicle_file(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    hass_storage: dict[str, Any],
) -> None:
    key = _store_key(loaded_entry)
    await _upload(hass, await hass_client(), k5="90")
    await loaded_entry.runtime_data.async_flush()
    assert VEHICLE_ID in hass_storage[key]["data"]["vehicles"]

    await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
