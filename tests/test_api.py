from unittest.mock import Mock, patch

import pytest
import requests

from custom_components.eforsyning.pyeforsyning.eforsyning import (
    Eforsyning,
    HTTPFailed,
)

# The retry delay is replaced with a mock in the tests below so they do not
# actually wait between attempts.
SLEEP = "custom_components.eforsyning.pyeforsyning.eforsyning.time.sleep"
GET = "custom_components.eforsyning.pyeforsyning.eforsyning.requests.get"
POST = "custom_components.eforsyning.pyeforsyning.eforsyning.requests.post"


def response(status_code: int, body: dict) -> Mock:
    # The API client only needs these two Response attributes in these tests.
    # A Mock lets us provide them without making an actual HTTP request.
    result = Mock()
    result.status_code = status_code
    result.json.return_value = body
    return result


def make_api() -> Eforsyning:
    # Keep credentials and other constructor arguments in one place so each
    # test focuses on the behavior it is trying to verify.
    return Eforsyning(
        username="user",
        password="password",
        supplierid="supplier",
        billing_period_skew=False,
        is_water_supply=False,
    )


def test_authenticate_uses_api_server_and_returns_true() -> None:
    api = make_api()

    # authenticate() makes three requests in order: fetch the central plant
    # list, obtain a token, and log in. These responses replace that entire
    # network conversation. The list is consumed one item per requests.get().
    # The plant list is a JSON array of plants; the matching plant provides
    # the appServerUri for the supplier's data API.
    responses = [
        response(
            200,
            [
                {
                    "forsyningId": "supplier",
                    "route": "supplier-route",
                    "appServerUri": "https://supplier.example/",
                }
            ],
        ),
        response(200, {"Token": "server-token"}),
        response(200, {"Result": 1}),
    ]

    with patch(
        # Patch the name used by the module under test. Patching requests.get
        # globally would affect unrelated code and make the test less precise.
        "custom_components.eforsyning.pyeforsyning.eforsyning.requests.get",
        side_effect=responses,
    ) as get:
        # The context manager restores requests.get automatically afterwards.
        assert api.authenticate() is True

    # Calls made through a Mock are recorded. These assertions verify both the
    # number of network calls and that later URLs use the discovered server.
    assert get.call_count == 3
    assert get.call_args_list[0].args[0].endswith(
        "GetVaerkerMedEforsyningerForTekniker"
    )
    assert get.call_args_list[1].args[0] == (
        "https://supplier.example/system/getsecuritytoken/project/app/consumer/user"
    )
    assert (
        "/system/login/project/app/consumer/user/installation/1/id/"
        in (get.call_args_list[2].args[0])
    )


def test_authenticate_returns_false_for_empty_token() -> None:
    api = make_api()

    # The first response is valid, but the empty token is an authentication
    # failure. This is a separate example of a short response sequence.
    responses = [
        response(
            200,
            [
                {
                    "forsyningId": "supplier",
                    "appServerUri": "https://supplier.example/",
                }
            ],
        ),
        response(200, {"Token": ""}),
    ]

    with patch(
        "custom_components.eforsyning.pyeforsyning.eforsyning.requests.get",
        side_effect=responses,
    ):
        # No live service is contacted: every requests.get call receives one
        # of the Mock responses above.
        assert api.authenticate() is False


PLANTS = response(
    200,
    [{"forsyningId": "supplier", "appServerUri": "https://supplier.example/"}],
)


def test_request_retries_temporary_network_errors() -> None:
    api = make_api()

    # The first plant list request fails with a connection error (for example
    # a DNS failure). The second attempt succeeds, so login goes through.
    responses = [
        requests.exceptions.ConnectionError("temporary"),
        PLANTS,
        response(200, {"Token": "server-token"}),
        response(200, {"Result": 1}),
    ]
    with patch(GET, side_effect=responses) as get, patch(SLEEP) as sleep:
        assert api.authenticate() is True

    assert get.call_count == 4
    sleep.assert_called_once()


@pytest.mark.parametrize(
    "responses",
    [
        # The plant list can not be fetched.
        [requests.exceptions.ConnectionError("down")] * 3,
        # The access token request times out.
        [PLANTS] + [requests.exceptions.ReadTimeout("slow")] * 3,
        # The login request can not connect.
        [PLANTS, response(200, {"Token": "server-token"})]
        + [requests.exceptions.ConnectionError("down")] * 3,
    ],
)
def test_authenticate_raises_when_api_is_unreachable(responses) -> None:
    api = make_api()

    # A network problem says nothing about the credentials, so authenticate()
    # must raise HTTPFailed instead of returning False (which means "wrong
    # credentials"). The message must not leak the access token.
    with patch(GET, side_effect=responses), patch(SLEEP):
        with pytest.raises(HTTPFailed) as error:
            api.authenticate()

    assert "attempts" in str(error.value)


def test_authenticate_raises_on_server_error_for_access_token() -> None:
    api = make_api()

    # A 5xx answer means the service is having trouble, not that the user
    # name is wrong.
    responses = [PLANTS, response(503, {})]
    with patch(GET, side_effect=responses):
        with pytest.raises(HTTPFailed):
            api.authenticate()


def test_billing_timeout_raises_http_failed() -> None:
    api = make_api()
    api._api_server = "https://supplier.example/"
    api._access_token = "access-token"
    api._x_session_id = "session"

    # Previously this ended in "'NoneType' object has no attribute
    # 'raise_for_status'", which hid the real cause.
    with patch(POST, side_effect=requests.exceptions.ReadTimeout("slow")), patch(SLEEP):
        with pytest.raises(HTTPFailed) as error:
            api._get_billing_details()

    assert "billing details" in str(error.value)
    assert "access-token" not in str(error.value)


def test_installations_selects_configured_installation() -> None:
    # This test starts after authentication because _get_installations() only
    # needs the authenticated session values shown below. Keeping the setup
    # local avoids repeating the three-request authentication test here.
    api = make_api()
    api._user_id = "user-id"
    api._api_server = "https://supplier.example/"
    api._access_token = "access-token"
    api._x_session_id = "session"
    # InstallationNr is the stable value stored by the config flow. It must
    # select the matching API record rather than relying on list position.
    api._configured_installation_id = "22"

    # The API returns two installations. The second record is deliberately
    # selected so the test would fail if the implementation always used [0].
    installations = [
        {"InstallationNr": 11, "AktivNr": 111, "MålerNr": "meter-1"},
        {"InstallationNr": 22, "AktivNr": 222, "MålerNr": "meter-2"},
    ]
    with patch(
        # Mock only the installation request. The response shape mirrors the
        # production FindInstallationer response and prevents network access.
        "custom_components.eforsyning.pyeforsyning.eforsyning.requests.post",
        return_value=response(200, {"Installationer": installations}),
    ):
        result = api._get_installations()

    # Returning the complete list lets the config flow build its named select
    # options, while the client stores the selected installation and asset IDs
    # for subsequent consumption and billing requests.
    assert result == installations
    assert api._installation_id == "22"
    assert api._asset_id == "222"


def billing_line(line_type: str, text: str, unit: str, units: str, total: str) -> dict:
    # Only the fields read by _parse_result_billing are included.
    return {
        "linieType": line_type,
        "tekst": text,
        "enhed": unit,
        "antalEnheder": units,
        "ialt": total,
    }


def test_parse_billing_supports_kwh_units() -> None:
    api = make_api()

    # Some suppliers (e.g. Sorø Fjernvarme) report consumption and prognosis
    # in kWh and use different texts for the totals. Values are illustrative.
    billing = {
        "faktlini": [
            billing_line("3", "12345678", "kWh", "20.000,00", "16.000,00"),
            billing_line("3", "Prognose: 22-11-2026 til 31-12-2026", "kWh", "4.000,00", "3.200,00"),
            billing_line("12", "Samlet varmeforbrug", "", "", "19.200,00"),
            billing_line("10", "Moms 25 %", "%", "", "6.000,00"),
            billing_line("12", "Total med moms", "", "", "30.000,00"),
            billing_line("18", "Tidligere opkrævet a conto med moms", "", "", "-28.000,00"),
            billing_line("12", "Årets forventede beløb til opkrævning", "", "", "2.000,00"),
        ]
    }

    result = api._parse_result_billing(billing)

    assert result["energy-total-used"] == 20000.0
    assert result["energy-use-prognosis"] == 24000.0
    assert result["amount-remaining"] == 2000.0
    assert result["billing"]["Amount-Total"] == 30000.0
    assert result["billing"]["MWh-Price"] == 800.0


def test_parse_billing_mwh_units_unchanged() -> None:
    api = make_api()

    billing = {
        "faktlini": [
            billing_line("3", "MWh", "MWh", "3,361", "2.000,00"),
            billing_line("3", "Prognose: 27-08-2022 til 31-12-2022", "MWh", "2,144", "1.000,00"),
            billing_line("12", "Total (incl.moms)", "", "", "5.000,00"),
            billing_line("12", "Til indbetaling ", "", "", "123,45"),
        ]
    }

    result = api._parse_result_billing(billing)

    assert result["energy-total-used"] == 3361.0
    assert result["energy-use-prognosis"] == 5505.0
    assert result["amount-remaining"] == 123.45
    assert result["billing"]["Amount-Total"] == 5000.0
