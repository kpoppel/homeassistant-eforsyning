#!/usr/bin/env python3
"""
Test script for the eforsyning.dk REST API endpoints.

Walks through the complete endpoint sequence used by the Home Assistant
integration and reports pass/fail for each step, using the credentials from
scripts/login_config.json.

Usage:
    .venv/bin/python scripts/test_api.py
    .venv/bin/python scripts/test_api.py --supplier-id <supplier-route>
"""

import argparse
import json
import sys
from pathlib import Path

from tests.live.eforsyning_api import EforsyningAPI, EforsyningAPIError, load_config

SCRIPT_DIR = Path(__file__).parent


def _preview(data, limit=200):
    return json.dumps(data, ensure_ascii=False)[:limit]


def test_api(config_path: Path, supplier_id: str, api_server=None) -> int:
    """Test the API client against the real endpoints. Returns exit code."""
    try:
        config = load_config(config_path)
    except EforsyningAPIError as err:
        print(f"Error: {err}")
        return 1

    consumer_number = config.get("consumer_number")
    code = config.get("code")
    if not consumer_number or not code:
        print("Error: Missing consumer_number or code in config")
        return 1

    supplier_id = supplier_id or config.get("supplier_id")
    if not supplier_id and not api_server:
        print(
            "Error: no supplier specified. Set 'supplier_id' in the config file "
            "or pass --supplier-id / --api-server"
        )
        return 1

    print(f"Testing API with consumer number: {consumer_number}")
    print("=" * 60)

    api = EforsyningAPI(consumer_number, code, supplier_id=supplier_id, api_server=api_server)

    try:
        print("\n1. Resolving API server...")
        print(f"   {api.api_server}")

        print("\n2. Getting security token...")
        security_token = api.get_security_token()

        print("\n3. Calculating access token...")
        api._access_token = api.calculate_access_token(security_token)
        print(f"   Access token: {api._access_token}")

        print("\n4. Testing login...")
        login_data = api.login()
        print(f"   Login response: {_preview(login_data)}")

        print("\n5. Testing user info (getebrugerinfo)...")
        user_info = api.get_user_info()
        print(f"   User info: {_preview(user_info)}")

        print("\n6. Testing installations (FindInstallationer)...")
        installations = api.find_installations()
        print(f"   Found {len(installations)} installation(s)")
        for inst in installations:
            print(f"   - {inst}")

        print("\n7. Testing year marker (getaktuelaarsmaerke)...")
        year_marker = api.get_latest_year()
        print(f"   Year marker: {_preview(year_marker)}")

        year = year_marker.get("aarsmaerke")
        if year:
            print(f"\n8. Testing consumption data (getforbrug, year={year})...")
            forbrug = api.get_forbrug(year=year)
            if "response" in forbrug:
                print(f"   API returned: {_preview(forbrug)}")
            else:
                lines = forbrug.get("ForbrugsLinjer", {}).get("AntLinjer", "?")
                print(f"   Forbrug data received (AntLinjer: {lines})")

            print("\n9. Testing billing details (getberegnregnskab)...")
            billing = api.get_billing_details()
            faktlini = billing.get("faktlini", [])
            print(f"   Billing lines: {len(faktlini)}")

        print("\n" + "=" * 60)
        print("All tests passed!")
        print("=" * 60)
        return 0

    except (EforsyningAPIError, Exception) as e:
        print(f"\nTest failed: {e}")
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test eforsyning REST API endpoints")
    parser.add_argument(
        "--config",
        type=Path,
        default=SCRIPT_DIR / "login_config.json",
        help="Config file with credentials",
    )
    parser.add_argument(
        "--supplier-id",
        help="Supplier forsyningId/route used to resolve the API server "
        "(defaults to the 'supplier_id' entry in the config file)",
    )
    parser.add_argument("--api-server", help="Explicit API server URL (skips lookup)")
    args = parser.parse_args()

    sys.exit(test_api(args.config, args.supplier_id, args.api_server))