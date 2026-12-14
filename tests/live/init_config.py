#!/usr/bin/env python3
"""
Create scripts/login_config.json interactively.

Lists the available suppliers from the central plant list
(GetVaerkerMedEforsyningerForTekniker on umbraco.eforsyning.dk), lets the
user pick one, and writes the config file used by the other debug scripts.

Usage:
    ./scripts/login.sh init
    .venv/bin/python scripts/init_config.py [--supplier <route>] [--force]
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

SCRIPT_DIR = Path(__file__).parent
DEFAULT_CONFIG = SCRIPT_DIR / "login_config.json"
TEMPLATE = SCRIPT_DIR / "login_config.json_tmpl"

PLANT_LIST_URL = (
    "https://umbraco.eforsyning.dk/umbraco/dff/dffapi/"
    "GetVaerkerMedEforsyningerForTekniker"
)


def fetch_plants() -> List[Dict[str, Any]]:
    """Fetch the supplier plant list from the eforsyning central API."""
    response = requests.get(PLANT_LIST_URL, timeout=30)
    response.raise_for_status()
    plants = response.json()
    if not isinstance(plants, list):
        raise RuntimeError(f"Unexpected plant list response: {str(plants)[:200]}")
    return plants


def find_suppliers(plants: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Find suppliers matching a query on route, forsyningId or company name."""
    query = query.lower()
    matches = [
        plant
        for plant in plants
        if query
        in (
            str(plant.get("route", "")).lower(),
            str(plant.get("forsyningId", "")).lower(),
            str(plant.get("eforsyningFirmanavn", "")).lower(),
            str(plant.get("vaerkNavn", "")).lower(),
        )
    ]
    return matches


def find_supplier(plants: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    """Find a unique supplier matching a query, or None if ambiguous/unknown."""
    matches = find_suppliers(plants, query)
    return matches[0] if len(matches) == 1 else None


def list_suppliers(plants: List[Dict[str, Any]], pattern: str = ""):
    """Print the supplier list (optionally filtered by a substring)."""
    pattern = pattern.lower()
    for plant in plants:
        route = plant.get("route", "?")
        name = plant.get("eforsyningFirmanavn") or plant.get("vaerkNavn") or ""
        if pattern and pattern not in route.lower() and pattern not in name.lower():
            continue
        print(f"  {route:<30} {name}")


def prompt_supplier(plants: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Interactively pick a supplier from the plant list."""
    print("Available suppliers (search by route or company name):")
    list_suppliers(plants)
    print()

    while True:
        query = input("Supplier route or name: ").strip()
        if not query:
            continue
        matches = find_suppliers(plants, query)
        if len(matches) == 1:
            return matches[0]
        if not matches:
            print("No suppliers match that query. Try again.\n")
            continue
        # Ambiguous - let the user pick from the candidates
        print(f"{len(matches)} suppliers match '{query}':")
        for i, plant in enumerate(matches, 1):
            route = plant.get("route", "?")
            name = plant.get("eforsyningFirmanavn") or plant.get("vaerkNavn") or ""
            print(f"  [{i}] {route:<30} {name}")
        choice = input(f"Pick 1-{len(matches)} (or type a new query): ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(matches):
            return matches[int(choice) - 1]
        print()


def create_config(
    config_path: Path,
    supplier: Optional[Dict[str, Any]] = None,
    plants: Optional[List[Dict[str, Any]]] = None,
    force: bool = False,
) -> int:
    """Create the config file. Returns process exit code."""
    if config_path.exists() and not force:
        print(f"Config already exists: {config_path}")
        print("Use --force to overwrite it.")
        return 1

    if plants is None:
        print("Fetching supplier list from eforsyning.dk...")
        try:
            plants = fetch_plants()
        except requests.RequestException as err:
            print(f"Error: could not fetch the plant list: {err}")
            return 1

    if supplier is None:
        supplier = prompt_supplier(plants)

    route = supplier.get("route", "")
    name = supplier.get("eforsyningFirmanavn") or supplier.get("vaerkNavn") or ""
    print(f"\nSelected supplier: {name} (route: {route})")

    consumer_number = input("Consumer number (Forbrugernummer): ").strip()
    code = input("Login code (4 digits): ").strip()
    if not consumer_number or not code:
        print("Error: consumer number and code are required")
        return 1

    config = {
        "url": f"https://eforsyning.dk/login/{route}/forside",
        "supplier_id": route,
        "consumer_number": consumer_number,
        "code": code,
        "remember_me": False,
        "use_email_tab": False,
    }

    with open(config_path, "w") as f:
        json.dump(config, f, indent=2)
        f.write("\n")

    print(f"\nConfig written to {config_path}")
    print("You can now run: ./scripts/login.sh test")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Create scripts/login_config.json")
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Config file to create (default: scripts/login_config.json)",
    )
    parser.add_argument(
        "--supplier",
        help="Supplier route, forsyningId or company name (skips the interactive picker)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Only list the available suppliers and exit",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing config file",
    )
    args = parser.parse_args()

    try:
        plants = fetch_plants()
    except requests.RequestException as err:
        print(f"Error: could not fetch the plant list: {err}")
        sys.exit(1)

    if args.list:
        list_suppliers(plants)
        sys.exit(0)

    supplier = None
    if args.supplier:
        matches = find_suppliers(plants, args.supplier)
        if len(matches) == 1:
            supplier = matches[0]
        elif not matches:
            print(f"No suppliers match '{args.supplier}'.")
            sys.exit(1)
        else:
            print(f"{len(matches)} suppliers match '{args.supplier}':")
            list_suppliers(plants, args.supplier)
            print("Use the exact route or forsyningId to select one.")
            sys.exit(1)

    sys.exit(create_config(args.config, supplier=supplier, plants=plants, force=args.force))


if __name__ == "__main__":
    main()