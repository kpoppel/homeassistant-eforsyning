"""The Eforsyning integration."""
from __future__ import annotations

import asyncio
from custom_components.eforsyning.coordinator import EforsyningUpdateCoordinator

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import DOMAIN

# The eForsyning integration - not on PyPi, just bundled here.
# Contrary to:
# https://developers.home-assistant.io/docs/creating_component_code_review#4-communication-with-devicesservices
from custom_components.eforsyning.pyeforsyning.eforsyning import Eforsyning

# Development help
import logging
_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]

#async def async_setup(hass: HomeAssistant, config: dict) -> bool:
#    """Set up the Novafos component if we want to do more before the async_setup_entry()"""
#      hass.data[DOMAIN] = {}
#    or
#      hass.data.setdefault(DOMAIN, {})
#    return True

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Eforsyning from a config entry."""
    username = entry.data['username']
    password = entry.data['password']
    supplierid = entry.data['supplierid']
    installation_id = entry.data.get('installation_id')
    entityname = entry.data['entityname']
    billing_period_skew = entry.data['billing_period_skew'] # This one is true if the billing period is from July to June
    is_water_supply = entry.data['is_water_supply'] # This one is true if the module is for eforsyning water delivery (false for regional heating)

    _LOGGER.debug(f"eForsyning ConfigData: {entry.data}")

    # Use the coordinator which handles regular fetch of API data.
    api = Eforsyning(
        username,
        password,
        supplierid,
        billing_period_skew,
        is_water_supply,
        installation_id,
    )
    coordinator = EforsyningUpdateCoordinator(hass, api, entry)
    # Fetch the first data in the background so Home Assistant startup does
    # not wait for the login and download. The sensors show no value until
    # the data has arrived.
    # If it fails, try again after 30 s, then 1, 2, 4 min and so on, at most
    # every 30 min, instead of waiting for the regular 6 hour update.
    async def _first_refresh() -> None:
        delay = 30
        await coordinator.async_refresh()
        while not coordinator.last_update_success:
            await asyncio.sleep(delay)
            delay = min(delay * 2, 1800)
            await coordinator.async_refresh()

    entry.async_create_background_task(
        hass, _first_refresh(), "eforsyning first refresh"
    )

    # Add the HomeAssistant specific API to the eForsyning integration.
    # The Sensor entity in the integration will call function here to do its thing.
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator" : coordinator
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok

async def async_migrate_entry(hass, config_entry: ConfigEntry) -> bool:
    """Handle migration of setup entry data from one version to the next."""
    _LOGGER.info("Migrating from version %s", config_entry.version)

    if config_entry.version == 1:

        new = {**config_entry.data}
        # Data:
        # {'supplierid': '...', 'password': '...', 'username': '...', 'billing_period_skew': <False or True>}
        new['entityname'] = "eforsyning"

        config_entry.version = 2
        hass.config_entries.async_update_entry(config_entry, data=new)

        _LOGGER.info("Migration to version %s successful", config_entry.version)

    if config_entry.version == 2:
        new = {**config_entry.data}
        # Data:
        # {'supplierid': '...', 'password': '...', 'username': '...', 'billing_period_skew': <False or True>, entityname = eforsyning}
        new['is_water_supply'] = False

        config_entry.version = 3
        hass.config_entries.async_update_entry(config_entry, data=new)

        _LOGGER.info("Migration to version %s successful", config_entry.version)

    return True
