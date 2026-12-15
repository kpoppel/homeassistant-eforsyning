from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eforsyning.const import DOMAIN
from custom_components.eforsyning.coordinator import EforsyningUpdateCoordinator
from custom_components.eforsyning.pyeforsyning.eforsyning import HTTPFailed


def test_integration_can_be_imported() -> None:
    # This is a deliberately cheap smoke test: pytest collects this file and
    # proves the integration package can be imported before HA starts it.
    assert DOMAIN == "eforsyning"


async def test_setup_entry_uses_mocked_api(hass, enable_custom_integrations) -> None:
    # MockConfigEntry is the test equivalent of an entry created in HA's UI.
    # Version 3 is the current entry version, so this test exercises setup
    # rather than the legacy migration path.
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={
            "username": "user",
            "password": "password",
            "supplierid": "supplier",
            "entityname": "Test heating",
            "billing_period_skew": False,
            "is_water_supply": True,
        },
    )
    entry.add_to_hass(hass)

    class FakeApi:
        # The integration calls these methods from an executor. The fake keeps
        # the same synchronous API while returning deterministic test data.
        def __init__(self, *args) -> None:
            pass

        def authenticate(self) -> bool:
            return True

        def get_latest(self) -> dict[str, float]:
            return {"water-start": 1.0}

    with (
        # The integration module imported Eforsyning directly, so patch that
        # module-level name with the fake client used by this setup test.
        patch("custom_components.eforsyning.Eforsyning", FakeApi),
        # Platform setup is a separate concern. Mock forwarding so the test
        # can inspect coordinator data without constructing every sensor.
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            new=AsyncMock(),
        ) as forward_setups,
    ):
        # async_setup loads the integration, creates the coordinator, and
        # stores it in hass.data. The first refresh runs as a background
        # task, so wait for pending tasks to finish before asserting.
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # The fake API result crossed the same coordinator boundary as real data.
    assert hass.data[DOMAIN][entry.entry_id]["coordinator"].data == {"water-start": 1.0}
    # AsyncMock records awaits, so this verifies that platform setup was handed
    # off exactly once after the coordinator became ready.
    forward_setups.assert_awaited_once()


class ScriptedApi:
    """Fake API client whose methods return or raise what the test gives."""

    def __init__(self, authenticate, get_latest=None) -> None:
        self._authenticate = authenticate
        self._get_latest = get_latest

    def authenticate(self):
        if isinstance(self._authenticate, Exception):
            raise self._authenticate
        return self._authenticate

    def get_latest(self):
        if isinstance(self._get_latest, Exception):
            raise self._get_latest
        return self._get_latest


def make_coordinator(hass, api) -> EforsyningUpdateCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data={"supplierid": "supplier"})
    return EforsyningUpdateCoordinator(hass, api, entry)


@pytest.mark.parametrize(
    "api",
    [
        # A network problem while logging in is temporary.
        ScriptedApi(HTTPFailed("unreachable")),
        # So is a network problem while fetching the data.
        ScriptedApi(True, HTTPFailed("timeout")),
    ],
)
async def test_network_problems_are_temporary(hass, api) -> None:
    # UpdateFailed makes the sensors unavailable but keeps the regular
    # updates going. ConfigEntryAuthFailed would stop them.
    with pytest.raises(UpdateFailed):
        await make_coordinator(hass, api)._async_update_data()


async def test_rejected_credentials_are_an_auth_failure(hass) -> None:
    with pytest.raises(ConfigEntryAuthFailed):
        await make_coordinator(hass, ScriptedApi(False))._async_update_data()


async def test_successful_update_returns_data(hass) -> None:
    api = ScriptedApi(True, {"water-start": 1.0})
    coordinator = make_coordinator(hass, api)
    assert await coordinator._async_update_data() == {"water-start": 1.0}
