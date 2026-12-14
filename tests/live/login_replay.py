#!/usr/bin/env python3
"""
Browser-based login replay for eforsyning.dk.

Replays the website login with Playwright and optionally captures the full
network traffic (requests + JSON responses) so the API flow can be analysed
for debugging and code fixes (e.g. when the integration's auth flow breaks).

Credentials are read from a JSON config file (default: scripts/login_config.json).
See scripts/README.md for usage instructions.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from playwright.sync_api import Browser, Page, Request, Response, sync_playwright
except ImportError:
    print(
        "Error: playwright not installed. Run:\n"
        "  .venv/bin/pip install -r requirements_dev.txt\n"
        "  .venv/bin/playwright install chromium"
    )
    sys.exit(1)

SCRIPT_DIR = Path(__file__).parent
DEFAULT_CONFIG = SCRIPT_DIR / "login_config.json"
DEFAULT_CAPTURE = SCRIPT_DIR / "network_capture.json"


class EforsyningLoginRecorder:
    """Records and replays the eforsyning.dk login process."""

    def __init__(self, config_path: Path = DEFAULT_CONFIG):
        self.config_path = Path(config_path)
        self.config = self._load_config()
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self.captured_requests: List[Dict[str, Any]] = []

    def _load_config(self) -> dict:
        """Load login configuration from file."""
        if self.config_path.exists():
            with open(self.config_path, "r") as f:
                return json.load(f)
        return {
            "url": "https://eforsyning.dk/login/<supplier-route>/forside",
            "consumer_number": "",
            "code": "",
            "remember_me": False,
            "use_email_tab": False,
        }

    def _save_config(self):
        """Save login configuration to file."""
        with open(self.config_path, "w") as f:
            json.dump(self.config, f, indent=2)

    def record_login(
        self,
        consumer_number: str,
        code: str,
        remember_me: bool = False,
        use_email: bool = False,
    ):
        """Save login credentials to the configuration file."""
        self.config["consumer_number"] = consumer_number
        self.config["code"] = code
        self.config["remember_me"] = remember_me
        self.config["use_email_tab"] = use_email
        self._save_config()

        print(f"Configuration saved to {self.config_path}")
        print(f"Consumer number: {consumer_number}")
        print(f"Code: {'*' * len(code)}")
        print(f"Remember me: {remember_me}")
        print(f"Use email tab: {use_email}")

    def replay_login(
        self,
        headless: bool = False,
        slow_mo: int = 500,
        capture_network: bool = False,
        capture_file: Path = DEFAULT_CAPTURE,
    ):
        """
        Replay the recorded login process.

        Args:
            headless: Run browser in headless mode
            slow_mo: Slow down operations by this many milliseconds
            capture_network: Capture all network requests/responses for API analysis
            capture_file: Where to write the captured network trace (JSON)
        """
        with sync_playwright() as p:
            self.browser = p.chromium.launch(headless=headless, slow_mo=slow_mo)
            self.page = self.browser.new_page()

            if capture_network:
                self.page.on("request", self._capture_request)
                self.page.on("response", self._capture_response)
                print("Network capture enabled")

            try:
                self._perform_login()
                print("\nLogin completed successfully!")
                print(f"Current URL: {self.page.url}")

                if capture_network:
                    self._save_network_data(capture_file)

                if not headless:
                    input("\nPress Enter to close browser...")

            except Exception as e:
                print(f"\nLogin failed: {e}")
                if capture_network:
                    self._save_network_data(capture_file)
                raise
            finally:
                if self.browser:
                    self.browser.close()

    def _perform_login(self):
        """Perform the actual login steps."""
        page = self.page

        print(f"Navigating to {self.config['url']}...")
        page.goto(self.config["url"])
        page.wait_for_load_state("networkidle")

        if self.config.get("use_email_tab", False):
            print("Switching to Email tab...")
            page.get_by_role("tab", name="E-mail").click()
            page.wait_for_timeout(500)

        print("Filling in credentials...")
        if self.config.get("use_email_tab", False):
            page.locator('input[formcontrolname="email"]').fill(
                self.config["consumer_number"]
            )
        else:
            page.locator("input#forbrugerNr").fill(self.config["consumer_number"])
        page.locator('input[formcontrolname="kode"]').fill(self.config["code"])

        if self.config.get("remember_me", False):
            print("Checking 'Husk mig'...")
            try:
                remember_checkbox = page.locator('input[type="checkbox"]').first
                if not remember_checkbox.is_checked():
                    remember_checkbox.check()
            except Exception:
                try:
                    page.get_by_text("Husk mig").click()
                except Exception:
                    print("Warning: Could not check 'Husk mig' checkbox")

        print("Clicking 'Log ind'...")
        # force=True bypasses cookie banners / overlays
        try:
            page.locator('button[type="submit"]').first.click(force=True)
        except Exception:
            try:
                page.get_by_text("Log ind").click(force=True)
            except Exception:
                page.locator('button:has-text("Log ind")').click(force=True)

        print("Waiting for login response...")
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(2000)

    def _capture_request(self, request: Request):
        """Capture network request details."""
        self.captured_requests.append(
            {
                "timestamp": datetime.now().isoformat(),
                "type": "request",
                "method": request.method,
                "url": request.url,
                "resource_type": request.resource_type,
                "headers": dict(request.headers),
                "post_data": request.post_data,
            }
        )
        print(f"  -> {request.method} {request.url}")

    def _capture_response(self, response: Response):
        """Capture network response details (API calls only)."""
        if response.request.resource_type not in ["xhr", "fetch", "document"]:
            return

        response_data: Dict[str, Any] = {
            "timestamp": datetime.now().isoformat(),
            "type": "response",
            "status": response.status,
            "status_text": response.status_text,
            "url": response.url,
            "headers": dict(response.headers),
        }

        try:
            if response.headers.get("content-type", "").startswith("application/json"):
                response_data["body"] = response.json()
        except Exception:
            pass

        self.captured_requests.append(response_data)
        print(f"  <- {response.status} {response.url}")

    def _save_network_data(self, output_file: Path):
        """Save captured network data to file for analysis."""
        api_calls = [
            r
            for r in self.captured_requests
            if r.get("resource_type") in ["xhr", "fetch"] or r.get("type") == "response"
        ]

        analysis = {
            "capture_timestamp": datetime.now().isoformat(),
            "total_requests": len(self.captured_requests),
            "api_calls": len(api_calls),
            "login_flow": {
                "description": "Login process network requests",
                "requests": api_calls,
            },
            "all_requests": self.captured_requests,
        }

        with open(output_file, "w") as f:
            json.dump(analysis, f, indent=2)

        print(f"\nNetwork data saved to {output_file}")
        print(
            f"Captured {len(api_calls)} API calls out of "
            f"{len(self.captured_requests)} total requests"
        )


def main():
    parser = argparse.ArgumentParser(
        description="Record and replay eforsyning.dk login (with optional network capture)"
    )
    parser.add_argument(
        "action",
        choices=["record", "replay"],
        help="record: save credentials to config; replay: perform the login",
    )
    parser.add_argument(
        "--consumer-number", "-n", help="Consumer number (Forbrugernummer)"
    )
    parser.add_argument("--code", "-c", help="4-digit code")
    parser.add_argument(
        "--remember", "-r", action="store_true", help="Check 'Husk mig'"
    )
    parser.add_argument(
        "--email", "-e", action="store_true", help="Use email tab instead"
    )
    parser.add_argument("--headless", action="store_true", help="Run browser headless")
    parser.add_argument(
        "--slow-mo", type=int, default=500, help="Slow down by N milliseconds"
    )
    parser.add_argument(
        "--capture-network",
        action="store_true",
        help="Capture network requests/responses for API analysis",
    )
    parser.add_argument(
        "--capture-file",
        type=Path,
        default=DEFAULT_CAPTURE,
        help="Output file for the network capture (default: scripts/network_capture.json)",
    )
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_CONFIG, help="Config file path"
    )

    args = parser.parse_args()
    recorder = EforsyningLoginRecorder(args.config)

    if args.action == "record":
        if not args.consumer_number or not args.code:
            parser.error("--consumer-number and --code required for record action")
        recorder.record_login(
            consumer_number=args.consumer_number,
            code=args.code,
            remember_me=args.remember,
            use_email=args.email,
        )
    elif args.action == "replay":
        recorder.replay_login(
            headless=args.headless,
            slow_mo=args.slow_mo,
            capture_network=args.capture_network,
            capture_file=args.capture_file,
        )


if __name__ == "__main__":
    main()