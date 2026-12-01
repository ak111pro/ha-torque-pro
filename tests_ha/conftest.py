"""Fixtures for the tests against a real Home Assistant.

All phone ids, e-mail addresses, vehicle names, positions and values are synthetic examples,
not data from a real car or home.
"""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.torque_pro.const import CONF_EMAIL, DOMAIN
from homeassistant.core import HomeAssistant

PHONE_ID = "0123456789abcdef0123456789abcdef"
VEHICLE_NAME = "Test Car"
VEHICLE_ID = "0123456789ab_test_car"
EMAIL = "driver@example.com"


def upload_params(**extra: str) -> dict[str, str]:
    """One upload as the app sends it: identity, the vehicle profile and ``extra`` keys."""
    return {
        "eml": EMAIL,
        "v": "9",
        "session": "1700000000000",
        "id": PHONE_ID,
        "time": "1700000001000",
        "profileName": VEHICLE_NAME,
        "profileFuelType": "0",
        "profileWeight": "1500",
        "profileOdometer": "12000",
        **extra,
    }


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from custom_components."""


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Torque Pro", data={CONF_EMAIL: ""})
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded_entry(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def stored(entry: MockConfigEntry, data: dict[str, Any]) -> dict[str, Any]:
    """What ``hass_storage`` holds for the entry's vehicle file."""
    return {"version": 1, "minor_version": 1, "key": f"{DOMAIN}.{entry.entry_id}", "data": data}
