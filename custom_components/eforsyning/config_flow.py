"""Config flow for Eforsyning integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlowResult
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector
from .const import DOMAIN, DEFAULT_NAME

from custom_components.eforsyning.pyeforsyning.eforsyning import (
    Eforsyning,
    LoginFailed,
    HTTPFailed,
    fetch_plants,
)

import logging

_LOGGER = logging.getLogger(__name__)


# Username/password are the ones for the website.
# The supplier is selected from the central plant list in a dedicated step.
STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required("username"): str,
        vol.Required("password"): str,
        vol.Optional("entityname", default="EForsyning"): str,
        vol.Required("billing_period_skew", default=False): bool,
        vol.Required("is_water_supply", default=False): bool,
        # vol.Optional(CONF_NAME, default=DEFAULT_NAME): str,
    }
)


def _supplier_label(plant: dict[str, Any]) -> str:
    """Build a human readable label for a plant list entry."""
    name = plant.get("eforsyningFirmanavn") or plant.get("vaerkNavn") or ""
    route = plant.get("route") or ""
    if name and route:
        return f"{name} ({route})"
    return str(name or route or plant.get("forsyningId", "Unknown supplier"))


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Validate the user input allows us to connect.

    Data has the keys from STEP_USER_DATA_SCHEMA with values provided by the user.
    """
    # Returns True or False.  The API is not built for async operation
    # therefore it is wrapped in an async executor function.
    try:
        api = Eforsyning(
            data["username"],
            data["password"],
            data["supplierid"],
            data["billing_period_skew"],
            data["is_water_supply"],
        )
        if not await hass.async_add_executor_job(api.authenticate):
            raise InvalidAuth
        installations = await hass.async_add_executor_job(api.get_installations)
    except LoginFailed:
        raise InvalidAuth
    except HTTPFailed:
        raise CannotConnect

    # Return info to store in the config entry.
    # title becomes the title on the integrations screen in the UI
    return {
        "title": f"Eforsyning {data.get('supplier_name') or data['supplierid']}",
        "installations": installations,
    }


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Eforsyning."""

    VERSION = 3

    _pending_data: dict[str, Any] = {}
    _pending_info: dict[str, Any] = {}
    _pending_entry: config_entries.ConfigEntry | None = None
    _plants: list[dict[str, Any]] = []

    # Start the flow with the supplier selection step.
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Entry point: pick a supplier before entering credentials."""
        if user_input is None and not self._pending_data:
            return await self.async_step_supplier()
        return await self._async_step_credentials(user_input)

    async def async_step_supplier(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user select which supplier this entry belongs to.

        The supplier list is fetched unauthenticated from the central plant
        list (GetVaerkerMedEforsyningerForTekniker), so no credentials are
        needed for this step.
        """
        if user_input is None:
            try:
                self._plants = await self.hass.async_add_executor_job(fetch_plants)
            except HTTPFailed:
                _LOGGER.exception("Unable to fetch the supplier plant list")
                return self.async_abort(reason="cannot_connect")

            return self.async_show_form(
                step_id="supplier",
                data_schema=self._supplier_schema(
                    self._pending_data.get("supplierid")
                ),
            )

        # Remember the supplier's display name for the entry title.
        selected = next(
            (
                plant
                for plant in self._plants
                if str(plant.get("forsyningId", "")).lower()
                == str(user_input["supplierid"]).lower()
            ),
            None,
        )
        supplier_name = (
            _supplier_label(selected)
            if selected
            else self._pending_data.get("supplier_name")
        )
        self._pending_data = {
            **self._pending_data,
            **user_input,
            "supplier_name": supplier_name,
        }
        return await self._async_step_credentials()

    async def _async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the credentials step."""
        if user_input is None:
            return self.async_show_form(
                step_id="user", data_schema=STEP_USER_DATA_SCHEMA
            )

        errors = {}

        _LOGGER.debug(f"Setup Step User_input = {user_input}")

        # The supplier was selected in the supplier step; merge it into the
        # credentials before validating against the supplier's API.
        data = {**self._pending_data, **user_input}

        try:
            info = await validate_input(self.hass, data)
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        else:
            self._installations = info["installations"]
            self._pending_data = data
            self._pending_info = info
            self._pending_entry = None
            return await self.async_step_installation()

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    def _supplier_schema(self, default: str | None = None) -> vol.Schema:
        """Build a selector from the central supplier plant list."""
        options: list[selector.SelectOptionDict] = [
            selector.SelectOptionDict(
                value=str(plant["forsyningId"]),
                label=_supplier_label(plant),
            )
            for plant in self._plants
            if plant.get("forsyningId")
        ]
        return vol.Schema(
            {
                vol.Required(
                    "supplierid",
                    default=default or options[0]["value"],
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )

    def _installation_schema(self, default: str | None = None) -> vol.Schema:
        """Build a selector from the installations returned by the API."""
        options: list[selector.SelectOptionDict] = [
            selector.SelectOptionDict(
                value=str(installation["InstallationNr"]),
                label=(
                    f"{installation.get('Adresse', 'Unknown address')} - "
                    f"Meter {installation.get('MålerNr', 'unknown')} "
                    f"(installation {installation['InstallationNr']})"
                ),
            )
            for installation in self._installations
        ]
        return vol.Schema(
            {
                vol.Required(
                    "installation_id",
                    default=default or options[0]["value"],
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options)
                )
            }
        )

    async def async_step_installation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user select which installation this entry represents."""
        if user_input is None:
            return self.async_show_form(
                step_id="installation",
                data_schema=self._installation_schema(
                    self._pending_data.get("installation_id")
                ),
            )

        data = {**self._pending_data, **user_input}
        if self._pending_entry is None:
            return self.async_create_entry(
                title=self._pending_info["title"],
                data=data,
            )

        self.hass.config_entries.async_update_entry(
            self._pending_entry,
            title=self._pending_info["title"],
        )
        return self.async_update_reload_and_abort(
            self._pending_entry,
            data_updates=data,
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reauthentication triggered by ConfigEntryAuthFailed.

        The coordinator raises ConfigEntryAuthFailed when the API rejects the
        stored credentials. Home Assistant then starts this flow so the user
        can enter a new password without removing and re-adding the entry.
        """
        self._pending_data = dict(entry_data or {})
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials and validate them."""
        entry = self._get_reauth_entry()

        data_schema = vol.Schema(
            {
                vol.Required(
                    "username",
                    default=entry.data.get("username", ""),
                ): str,
                vol.Required(
                    "password",
                    default="",
                ): str,
            }
        )

        if user_input is None:
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=data_schema,
            )

        errors: dict[str, str] = {}

        # Merge the new credentials into the stored entry data so the rest of
        # the configuration (supplier, installation, options) is preserved.
        data = {**entry.data, **user_input}

        try:
            info = await validate_input(self.hass, data)
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        else:
            self._installations = info["installations"]
            self._pending_data = data
            self._pending_info = info
            self._pending_entry = entry
            # Reuse the installation step: when _pending_entry is set it
            # updates the existing entry and reloads it instead of creating a
            # new one.
            return await self.async_step_installation()

        return self.async_show_form(
            step_id="reauth_confirm", data_schema=data_schema, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reconfiguration of an existing entry."""
        entry = self._get_reconfigure_entry()

        data_schema = vol.Schema(
            {
                vol.Required(
                    "username",
                    default=entry.data.get("username", ""),
                ): str,
                vol.Required(
                    "password",
                    default=entry.data.get("password", ""),
                ): str,
                vol.Required(
                    "supplierid",
                    default=entry.data.get("supplierid", ""),
                ): str,
                vol.Optional(
                    "entityname",
                    default=entry.data.get("entityname", "EForsyning"),
                ): str,
                vol.Required(
                    "billing_period_skew",
                    default=entry.data.get("billing_period_skew", False),
                ): bool,
                vol.Required(
                    "is_water_supply",
                    default=entry.data.get("is_water_supply", False),
                ): bool,
            }
        )

        if user_input is None:
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=data_schema,
            )

        errors: dict[str, str] = {}

        try:
            info = await validate_input(self.hass, user_input)
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except Exception:
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        else:
            self._installations = info["installations"]
            selected_installation_id = entry.data.get("installation_id")
            existing_identity = entry.data.get("entity_identity") or (
                entry.entry_id
                if "installation_id" in entry.data
                else f"{entry.data.get('username')}-{entry.data.get('supplierid')}"
            )
            self._pending_data = {
                **user_input,
                "supplier_name": entry.data.get("supplier_name"),
                "installation_id": selected_installation_id,
                "entity_identity": existing_identity,
            }
            self._pending_info = info
            self._pending_entry = entry
            return await self.async_step_installation()

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=data_schema,
            errors=errors,
        )


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""
