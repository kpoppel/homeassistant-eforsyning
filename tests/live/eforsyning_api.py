#!/usr/bin/env python3
"""
Eforsyning.dk REST API client - browser-free data fetching.

Mirrors the authentication flow used by the Home Assistant integration
(custom_components/eforsyning/pyeforsyning/eforsyning.py):

1. Resolve the supplier's API server from the central plant list
   (https://umbraco.eforsyning.dk/umbraco/dff/dffapi/GetVaerkerMedEforsyningerForTekniker)
2. Get a security token:  GET  {api}/system/getsecuritytoken/project/app/consumer/{unr}
3. Calculate the access token:  MD5(MD5(code) + security_token)
4. Login:                 GET  {api}/system/login/project/app/consumer/{unr}/installation/1/id/{token}
5. Call the data endpoints (getebrugerinfo, FindInstallationer, getforbrug, ...)

Credentials are read from scripts/login_config.json by default (see README.md).
"""

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

SCRIPT_DIR = Path(__file__).parent
DEFAULT_CONFIG = SCRIPT_DIR / "login_config.json"

# The billing endpoint (getberegnregnskab) can be slow on the supplier side.
DEFAULT_TIMEOUT = 30

PLANT_LIST_URL = (
    "https://umbraco.eforsyning.dk/umbraco/dff/dffapi/"
    "GetVaerkerMedEforsyningerForTekniker"
)


class EforsyningAPIError(Exception):
    """Raised when an API call fails."""


class EforsyningAPI:
    """Client for the eforsyning.dk REST API - no browser required."""

    def __init__(
        self,
        consumer_number: str,
        code: str,
        supplier_id: Optional[str] = None,
        api_server: Optional[str] = None,
    ):
        """
        Args:
            consumer_number: Consumer number (Forbrugernummer / unr)
            code: The 4-digit login code
            supplier_id: Supplier identifier used to look up the API server
            api_server: Optional explicit API server URL (skips the plant-list lookup)
        """
        self.consumer_number = str(consumer_number)
        self.code = code
        self.supplier_id = supplier_id
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "X-Session-ID": "".join(
                    random.choice("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                    for _ in range(8)
                ),
                "User-Agent": "HomeAssistant - eforsyning integration, Python requests module",
            }
        )
        self._api_server = api_server
        self._access_token: Optional[str] = None
        self._ebruger_id: Optional[str] = None
        self._installation: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    @property
    def api_server(self) -> str:
        if not self._api_server:
            self._api_server = self.resolve_api_server()
        return self._api_server

    def resolve_api_server(self) -> str:
        """Look up the supplier's appServerUri in the central plant list."""
        print(f"Resolving API server for supplier '{self.supplier_id}'...")
        response = self.session.get(PLANT_LIST_URL, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        try:
            plants = response.json()
        except ValueError as err:
            raise EforsyningAPIError(
                f"Plant list response is not JSON (status {response.status_code}): "
                f"{response.text[:200]}"
            ) from err

        # The supplier can be identified by forsyningId (UUID), route slug
        # (e.g. the supplier's login URL path) or company name.
        supplier = str(self.supplier_id).lower()
        match = next(
            (
                plant
                for plant in plants
                if supplier
                in (
                    str(plant.get("forsyningId", "")).lower(),
                    str(plant.get("route", "")).lower(),
                    str(plant.get("eforsyningFirmanavn", "")).lower(),
                    str(plant.get("vaerkNavn", "")).lower(),
                )
            ),
            None,
        )
        if match is None or not match.get("appServerUri"):
            raise EforsyningAPIError(
                f"No appServerUri found for forsyningId {self.supplier_id}"
            )

        self._api_server = str(match["appServerUri"]).rstrip("/") + "/"
        print(f"  API server: {self._api_server}")
        return self._api_server

    def get_security_token(self) -> str:
        """Step 1: fetch the security token for the consumer number."""
        url = (
            f"{self.api_server}system/getsecuritytoken/project/app/consumer/"
            f"{self.consumer_number}"
        )
        response = self.session.get(url, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        token = data.get("Token") if isinstance(data, dict) else str(data)
        if not token:
            raise EforsyningAPIError(
                f"Empty security token (probably wrong consumer number): {data}"
            )
        print(f"  Security token: {token}")
        return token

    def calculate_access_token(self, security_token: str) -> str:
        """Calculate the access token: MD5(MD5(code) + security_token)."""
        hashed_code = hashlib.md5(self.code.encode()).hexdigest()
        return hashlib.md5((hashed_code + security_token).encode()).hexdigest()

    def login(self) -> Dict[str, Any]:
        """Step 2+3: get security token, calculate access token, login."""
        security_token = self.get_security_token()
        self._access_token = self.calculate_access_token(security_token)
        print(f"  Access token: {self._access_token}")

        url = (
            f"{self.api_server}system/login/project/app/consumer/"
            f"{self.consumer_number}/installation/1/id/{self._access_token}"
        )
        response = self.session.get(url, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        if not (isinstance(data, dict) and data.get("Result") == 1):
            raise EforsyningAPIError(f"Login failed: {data}")
        print("  Login successful (Result: 1)")
        return data

    def authenticate(self) -> bool:
        """Full login flow. Returns True on success."""
        try:
            self.login()
            return True
        except (EforsyningAPIError, requests.RequestException) as err:
            print(f"  Authentication failed: {err}")
            return False

    # ------------------------------------------------------------------
    # Data endpoints
    # ------------------------------------------------------------------

    def _require_token(self):
        if not self._access_token:
            raise EforsyningAPIError("Not authenticated. Call authenticate() first.")

    def get_user_info(self) -> Dict[str, Any]:
        """Get ebrugerinfo (user id and move-in date)."""
        self._require_token()
        url = f"{self.api_server}api/getebrugerinfo?id={self._access_token}"
        response = self.session.get(url, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        self._ebruger_id = str(data.get("id", ""))
        return data

    def find_installations(self) -> List[Dict[str, Any]]:
        """Find installations for the authenticated user."""
        self._require_token()
        if not self._ebruger_id:
            self.get_user_info()
        url = f"{self.api_server}api/FindInstallationer?id={self._access_token}"
        payload = {
            "Soegetekst": "",
            "Skip": "0",
            "Take": "10000",
            "EBrugerId": self._ebruger_id,
            "Huskeliste": "null",
            "MedtagTilknyttede": "true",
        }
        response = self.session.post(url, json=payload, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        installations = data.get("Installationer", []) if isinstance(data, dict) else data
        if installations:
            self._installation = installations[0]
        return installations

    def get_latest_year(self) -> Dict[str, Any]:
        """Get the current billing-year marker (aarsmaerke)."""
        self._require_token()
        url = f"{self.api_server}api/getaktuelaarsmaerke?id={self._access_token}"
        response = self.session.post(url, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        return response.json()

    def get_forbrug(
        self,
        year: Optional[int] = None,
        day: bool = False,
        unr: Optional[str] = None,
        anr: Optional[str] = None,
        inr: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Get consumption time series (getforbrug)."""
        self._require_token()
        unr = unr or self.consumer_number
        anr = anr or (self._installation or {}).get("AktivNr", "1")
        inr = inr or (self._installation or {}).get("InstallationNr", "1")

        url = (
            f"{self.api_server}api/getforbrug?id={self._access_token}"
            f"&unr={unr}&anr={anr}&inr={inr}"
        )
        payload = {
            "Ejendomnr": unr,
            "AktivNr": anr,
            "I_Nr": inr,
            "AarsMaerke": year or "0",
            "ForbrugsAfgraensning_FraDato": "0",
            "ForbrugsAfgraensning_TilDato": "0",
            "ForbrugsAfgraensning_FraAflaesning": "0",
            "ForbrugsAfgraensning_TilAflaesning": "2",
            "ForbrugsAfgraensning_MedtagMellemliggendeMellemaflas": "true" if day else "false",
            "Optioner": "foBestemtBeboer, foSkabDetaljer, foMedtagWebAflaes",
            "AHoejDetail": "false",
            "Aflaesningsfilter": "afDagsvis" if day else "afMaanedsvis",
            "AflaesningsFilterDag": "ULTIMO",
            "AflaesningsUdjaevning": "true" if day else "false",
            "SletFiltreredeAflaesninger": "true",
            "MedForventetForbrug": "true",
            "OmregnForbrugTilAktuelleEnhed": "true",
        }
        response = self.session.post(url, json=payload, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        return response.json()

    def get_billing_details(
        self,
        unr: Optional[str] = None,
        anr: Optional[str] = None,
        inr: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Get calculated billing (getberegnregnskab)."""
        self._require_token()
        unr = unr or self.consumer_number
        anr = anr or (self._installation or {}).get("AktivNr", "1")
        inr = inr or (self._installation or {}).get("InstallationNr", "1")

        url = (
            f"{self.api_server}api/getberegnregnskab?id={self._access_token}"
            f"&unr={unr}&anr={anr}&inr={inr}"
        )
        payload = {"aktivnr": 0, "beregnetVarmeRegnskab": "faktisk"}
        response = self.session.post(url, json=payload, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        return response.json()

    def fetch_all_data(self) -> Dict[str, Any]:
        """Run the full data flow like the integration does."""
        result: Dict[str, Any] = {
            "timestamp": datetime.now().isoformat(),
            "consumer_number": self.consumer_number,
            "api_server": self.api_server,
        }

        print("1. Authenticating...")
        if not self.authenticate():
            result["error"] = "authentication failed"
            return result

        print("2. Getting user info...")
        result["user_info"] = self.get_user_info()

        print("3. Finding installations...")
        result["installations"] = self.find_installations()

        print("4. Getting latest year marker...")
        result["year_marker"] = self.get_latest_year()

        year = result["year_marker"].get("aarsmaerke")
        if year:
            print(f"5. Getting consumption data for year {year}...")
            result["forbrug"] = self.get_forbrug(year=year)

            print("6. Getting billing details...")
            result["billing"] = self.get_billing_details()

        print("\nDone.")
        return result


def load_config(config_path: Path) -> Dict[str, Any]:
    """Load credentials from the JSON config file."""
    if not config_path.exists():
        raise EforsyningAPIError(
            f"Config file not found: {config_path}\n"
            "Create it with: ./scripts/login.sh record -n <number> -c <code>"
        )
    with open(config_path) as f:
        return json.load(f)


def main():
    parser = argparse.ArgumentParser(description="Fetch eforsyning data via the REST API")
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Config file with consumer_number and code (default: scripts/login_config.json)",
    )
    parser.add_argument("--consumer-number", "-n", help="Override consumer number")
    parser.add_argument("--code", "-c", help="Override 4-digit code")
    parser.add_argument(
        "--supplier-id",
        help="Supplier forsyningId/route used to resolve the API server "
        "(defaults to the 'supplier_id' entry in the config file)",
    )
    parser.add_argument(
        "--api-server",
        help="Explicit API server URL (skips the plant-list lookup)",
    )
    parser.add_argument(
        "--output", "-o", type=Path, help="Write the fetched data to this JSON file"
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Fetch all data (user info, installations, forbrug, billing)",
    )

    args = parser.parse_args()

    try:
        config = load_config(args.config)
    except EforsyningAPIError as err:
        print(err)
        sys.exit(1)

    consumer_number = args.consumer_number or config.get("consumer_number")
    code = args.code or config.get("code")
    if not consumer_number or not code:
        print("Error: missing consumer_number or code in config")
        sys.exit(1)

    supplier_id = args.supplier_id or config.get("supplier_id")
    if not supplier_id and not args.api_server:
        print(
            "Error: no supplier specified. Set 'supplier_id' in the config file "
            "or pass --supplier-id / --api-server"
        )
        sys.exit(1)

    api = EforsyningAPI(
        consumer_number,
        code,
        supplier_id=supplier_id,
        api_server=args.api_server,
    )

    if args.all:
        data = api.fetch_all_data()
    else:
        data = {}
        if not api.authenticate():
            sys.exit(1)
        data["user_info"] = api.get_user_info()
        data["installations"] = api.find_installations()
        data["year_marker"] = api.get_latest_year()

    if args.output:
        with open(args.output, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"Data saved to {args.output}")
    else:
        print(json.dumps(data, indent=2, ensure_ascii=False)[:2000])


if __name__ == "__main__":
    main()