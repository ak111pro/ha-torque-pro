"""Config flow and options flow against a real Home Assistant."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.torque_pro.const import CONF_DRIVING_TIMEOUT, CONF_EMAIL, DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import EMAIL


async def test_user_flow_creates_the_entry_with_a_trimmed_email(hass: HomeAssistant) -> None:
    await hass.config.async_update(external_url="https://ha.example.com")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["description_placeholders"] == {
        "url": "https://ha.example.com/api/torque_pro",
        "legacy_url": "https://ha.example.com/api/torque",
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: f"  {EMAIL} "}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Torque Pro"
    assert result["data"] == {CONF_EMAIL: EMAIL}
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.email_filter == EMAIL


async def test_user_flow_hides_the_old_address_while_the_core_platform_is_loaded(
    hass: HomeAssistant,
) -> None:
    hass.config.components.add("torque.sensor")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["legacy_url"] == "—"


async def test_user_flow_without_email_accepts_every_upload(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_EMAIL: ""}
    assert result["result"].runtime_data.email_filter is None


async def test_second_entry_is_refused(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_options_flow_sets_filter_and_timeout_and_reloads(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    hub_before = loaded_entry.runtime_data
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EMAIL: f" {EMAIL} ", CONF_DRIVING_TIMEOUT: 120}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options == {CONF_EMAIL: EMAIL, CONF_DRIVING_TIMEOUT: 120}
    # OptionsFlowWithReload: the entry runs again, with a new hub that sees the new options.
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert loaded_entry.runtime_data is not hub_before
    assert loaded_entry.runtime_data.email_filter == EMAIL


async def test_options_flow_clearing_the_email_removes_the_setup_filter(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Torque Pro", data={CONF_EMAIL: EMAIL})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.email_filter == EMAIL

    result = await hass.config_entries.options.async_init(entry.entry_id)
    # The form suggests the e-mail from setup while no option has been saved yet.
    schema_keys = {str(key): key for key in result["data_schema"].schema}
    assert schema_keys[CONF_EMAIL].description == {"suggested_value": EMAIL}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DRIVING_TIMEOUT: 60}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_EMAIL] == ""
    assert entry.runtime_data.email_filter is None
