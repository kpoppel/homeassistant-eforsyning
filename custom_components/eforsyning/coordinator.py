"""DataUpdateCoordinator for Novafos."""

from __future__ import annotations

from custom_components.eforsyning.pyeforsyning.eforsyning import Eforsyning
from .sensor import EforsyningSensor

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.exceptions import HomeAssistantError

from .const import MIN_TIME_BETWEEN_UPDATES

import logging

_LOGGER = logging.getLogger(__name__)


class EforsyningUpdateCoordinator(DataUpdateCoordinator):
    """DataUpdateCoordinator for Novafos."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: Eforsyning,
        entry: ConfigEntry,
    ) -> None:
        """Initialize DataUpdateCoordinator"""
        self.api = api
        self.hass = hass
        self.supplierid = entry.data["supplierid"]

        super().__init__(
            hass,
            _LOGGER,
            name="eForsyning",
            update_interval=MIN_TIME_BETWEEN_UPDATES,
        )

    async def _async_update_data(self):
        """Get the data for eForsyning."""
        # Authenticate first. If this fails, abort the update - calling
        # get_latest() on an unauthenticated API object would build URLs
        # without a scheme (MissingSchema) because _api_server is empty.
        #
        # Only rejected credentials (authenticate() returns False) are an
        # authentication failure, and Home Assistant stops updating after
        # one. Any other error, such as a network problem, is temporary:
        # UpdateFailed makes the sensors unavailable and the next scheduled
        # update tries again.
        try:
            authenticated = await self.hass.async_add_executor_job(
                self.api.authenticate
            )
        except Exception as error:
            raise UpdateFailed(f"eForsyning login failed: {error}") from error

        if not authenticated:
            _LOGGER.error("eForsyning login failed - aborting data update")
            raise ConfigEntryAuthFailed("eForsyning login failed")

        # Retrieve latest data from the API
        try:
            data = await self.hass.async_add_executor_job(self.api.get_latest)
        except Exception as error:
            raise UpdateFailed(
                f"Fetching eForsyning data failed: {type(error).__name__}: {error}"
            ) from error

        # Return the data
        # The data is stored in the coordinator as a .data field.
        return data


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""
