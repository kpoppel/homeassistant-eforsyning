from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eforsyning.const import DOMAIN

# The central plant list is fetched unauthenticated from
# GetVaerkerMedEforsyningerForTekniker. Tests patch fetch_plants so the
# supplier step works without HTTP access.
PLANTS = [
    {
        "forsyningId": "supplier-uuid-1",
        "route": "supplier-route",
        "eforsyningFirmanavn": "Supplier A",
        "vaerkNavn": "Plant A",
        "appServerUri": "https://api.example.dk/supplier/",
    },
    {
        "forsyningId": "supplier-uuid-2",
        "route": "supplier-route-2",
        "eforsyningFirmanavn": "Supplier B",
        "vaerkNavn": "Plant B",
        "appServerUri": "https://api.example.dk/supplier2/",
    },
]


async def test_user_flow_creates_entry(hass, enable_custom_integrations) -> None:
    # `hass` and `enable_custom_integrations` are pytest fixtures injected by
    # pytest-homeassistant-custom-component. The first enables the async Home
    # Assistant test instance; the second lets it load this local integration.
    with (
        # The supplier list comes from the unauthenticated central plant list.
        # Patch fetch_plants for the whole flow (DNS resolution is disabled
        # in tests, so the real request cannot run). The patch must be active
        # before the flow is initialised because the supplier step fetches
        # the plant list immediately.
        patch(
            "custom_components.eforsyning.config_flow.fetch_plants",
            return_value=PLANTS,
        ),
        # validate_input creates an Eforsyning object and calls authenticate().
        # Patch that method because this test is about the HA flow, not HTTP.
        patch(
            "custom_components.eforsyning.config_flow.Eforsyning.authenticate",
            return_value=True,
        ),
        patch(
            "custom_components.eforsyning.config_flow.Eforsyning.get_installations",
            return_value=[
                {
                    "InstallationNr": 1,
                    "AktivNr": 10,
                    "MålerNr": "meter-1",
                    "Adresse": "Main Street 1",
                }
            ],
        ),
        # Creating a config entry normally starts integration setup. Mock that
        # async function so this test does not also refresh the coordinator.
        patch(
            "custom_components.eforsyning.async_setup_entry",
            new_callable=AsyncMock,
            return_value=True,
        ),
    ):
        # Initialise the flow inside the patch context: the supplier step
        # fetches the plant list as soon as the flow starts.
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
        )

        # A config flow is interactive. Initialising it without input should
        # show the supplier form, just as clicking "Add integration" does.
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "supplier"

        # Show the supplier form with the plant list available, then pick a
        # supplier. The selector accepts the stable forsyningId value.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=None
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "supplier"
        assert result["data_schema"]({"supplierid": "supplier-uuid-1"}) == {
            "supplierid": "supplier-uuid-1"
        }

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"supplierid": "supplier-uuid-1"}
        )

        # After the supplier is chosen, the flow asks for credentials.
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "user"

        # This dictionary is the same data a user would submit through the form.
        user_input = {
            "username": "user",
            "password": "password",
            "entityname": "Test heating",
            "billing_period_skew": False,
            "is_water_supply": False,
        }
        # async_configure resumes the paused flow using its flow_id and input.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=user_input
        )

        # Credentials are validated before installations are fetched, so the
        # flow pauses on a second form instead of creating the entry immediately.
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "installation"
        # The selector schema accepts the stable InstallationNr value returned
        # by the API. Its label is supplied from the installation metadata.
        assert result["data_schema"]({"installation_id": "1"}) == {
            "installation_id": "1"
        }
        # Submitting the selection resumes the same flow and combines it with
        # the supplier, credentials and integration options from earlier steps.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"installation_id": "1"}
        )

    # A successful flow returns a create-entry result containing the submitted
    # values, ready for Home Assistant to persist.
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Eforsyning Supplier A (supplier-route)"
    assert result["data"] == {
        **user_input,
        "supplierid": "supplier-uuid-1",
        "supplier_name": "Supplier A (supplier-route)",
        "installation_id": "1",
    }


async def test_supplier_step_aborts_when_plant_list_unavailable(
    hass, enable_custom_integrations
) -> None:
    # If the central plant list cannot be reached, the flow cannot offer a
    # supplier selection and must abort instead of showing an empty form.
    from custom_components.eforsyning.pyeforsyning.eforsyning import HTTPFailed

    with patch(
        "custom_components.eforsyning.config_flow.fetch_plants",
        side_effect=HTTPFailed("offline"),
    ):
        # The plant list is fetched as soon as the flow is initialised, so
        # the abort happens during async_init itself.
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_reconfigure_preserves_entity_identity(
    hass, enable_custom_integrations
) -> None:
    # Build an entry in the same state as an installation that has already
    # completed the identity migration. The stored identity is deliberately
    # different from the username/supplier combination so the test can detect
    # an accidental fallback to the old identity scheme.
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "username": "user",
            "password": "password",
            "supplierid": "supplier",
            "entityname": "Test heating",
            "billing_period_skew": False,
            "is_water_supply": False,
            "installation_id": "1",
            "entity_identity": "stable-entry-identity",
        },
        title="Eforsyning supplier",
        version=3,
    )
    # Register the entry with Home Assistant so _get_reconfigure_entry() can
    # resolve it when the reconfigure flow starts.
    await hass.config_entries.async_add(entry)

    with (
        # Reconfiguration validates credentials before showing the installation
        # selector. Patch authentication and installation retrieval so this
        # test covers flow state and persistence without making HTTP requests.
        patch(
            "custom_components.eforsyning.config_flow.Eforsyning.authenticate",
            return_value=True,
        ),
        # Completing a config flow normally reloads the integration. Mock the
        # setup callback because coordinator refreshes are outside this test.
        patch(
            "custom_components.eforsyning.config_flow.Eforsyning.get_installations",
            return_value=[
                {
                    "InstallationNr": 1,
                    "AktivNr": 10,
                    "MålerNr": "meter-1",
                    "Adresse": "Main Street 1",
                }
            ],
        ),
        patch(
            "custom_components.eforsyning.async_setup_entry",
            new_callable=AsyncMock,
            return_value=True,
        ),
    ):
        # Reconfigure is initiated for the registered entry and first displays
        # the credentials form, just as it would from Home Assistant's UI.
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": "reconfigure",
                "entry_id": entry.entry_id,
            },
            data={"entry_id": entry.entry_id},
        )
        # Submit the credentials. Successful validation advances the flow to
        # the second step where the user chooses an InstallationNr.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                "username": "user",
                "password": "password",
                "supplierid": "supplier",
                "entityname": "Test heating",
                "billing_period_skew": False,
                "is_water_supply": False,
            },
        )
        # Submit the existing installation selection to complete reconfigure.
        await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"installation_id": "1"}
        )
        # Completing reconfigure triggers an integration reload. Let the
        # reload (and its first-refresh task) finish inside the patch context
        # so no task lingers after the test.
        await hass.async_block_till_done()

    # Reconfigure must preserve an identity that was already migrated. If it
    # changed here, Home Assistant would see a new unique ID and create
    # duplicate sensors for the same installation.
    assert (
        hass.config_entries.async_get_entry(entry.entry_id).data["entity_identity"]
        == "stable-entry-identity"
    )


async def test_reauth_flow_updates_credentials(hass, enable_custom_integrations) -> None:
    # When the coordinator raises ConfigEntryAuthFailed, Home Assistant starts
    # a reauth flow. This test verifies the flow asks for new credentials,
    # validates them, and updates the existing entry instead of creating a new
    # one.
    from custom_components.eforsyning.pyeforsyning.eforsyning import LoginFailed

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "username": "user",
            "password": "old-password",
            "supplierid": "supplier-uuid-1",
            "entityname": "Test heating",
            "billing_period_skew": False,
            "is_water_supply": False,
            "installation_id": "1",
        },
        title="Eforsyning supplier",
        version=3,
    )
    await hass.config_entries.async_add(entry)

    with (
        # The first authenticate() call fails (simulating the stored password
        # being rejected), then succeeds after the user enters a new one.
        patch(
            "custom_components.eforsyning.config_flow.Eforsyning.authenticate",
            side_effect=[LoginFailed("bad credentials"), True],
        ),
        patch(
            "custom_components.eforsyning.coordinator.Eforsyning.authenticate",
            side_effect=[LoginFailed("bad credentials"), True],
        ),
        patch(
            "custom_components.eforsyning.config_flow.Eforsyning.get_installations",
            return_value=[
                {
                    "InstallationNr": 1,
                    "AktivNr": 10,
                    "MålerNr": "meter-1",
                    "Adresse": "Main Street 1",
                }
            ],
        ),
        patch(
            "custom_components.eforsyning.async_setup_entry",
            new_callable=AsyncMock,
            return_value=True,
        ),
    ):
        # Start the reauth flow as Home Assistant would after ConfigEntryAuthFailed.
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "reauth", "entry_id": entry.entry_id},
            data=entry.data,
        )

        # The flow should show the reauth_confirm form asking for credentials.
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reauth_confirm"

        # Submit new credentials. The first authenticate() call fails (LoginFailed),
        # so the flow should show an error and stay on the same step.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={"username": "user", "password": "new-password"},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reauth_confirm"
        assert result["errors"]["base"] == "invalid_auth"

        # Submit again. Now authenticate() succeeds (second side_effect value).
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={"username": "user", "password": "new-password"},
        )
        # The flow advances to the installation step.
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "installation"

        # Submit the installation selection to complete reauth.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"installation_id": "1"}
        )
        # Completing reauth triggers an integration reload. Let the reload finish.
        await hass.async_block_till_done()

    # The entry should now have the new password and still be the same entry.
    # The title is rebuilt from the supplier data, so it may differ from the
    # original title but the entry identity must be preserved.
    updated_entry = hass.config_entries.async_get_entry(entry.entry_id)
    assert updated_entry.data["password"] == "new-password"
    assert updated_entry.entry_id == entry.entry_id
