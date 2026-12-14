# Eforsyning.dk Debug Scripts

Scripts for debugging and developing the `eforsyning` Home Assistant integration.
They cover two workflows:

1. **Browser-based login replay** with network traffic capture (`login_replay.py`)
2. **Direct REST API testing** against the real eforsyning endpoints (`eforsyning_api.py`, `test_api.py`)

## Setup

The scripts run from the project's virtual environment:

```bash
.venv/bin/pip install -r requirements_dev.txt
.venv/bin/playwright install chromium   # only needed for the browser replay
```

## Credentials

Both workflows read credentials from `scripts/login_config.json`, which is
**gitignored** (it contains your personal credentials). The committed template
is `scripts/login_config.json_tmpl`.

The easiest way to create the config is the interactive `init` action, which
lists the available suppliers from the central plant list
(`GetVaerkerMedEforsyningerForTekniker`) and writes the config for the
supplier you pick:

```bash
# Interactive: list suppliers, pick one, enter credentials
./scripts/login.sh init

# Non-interactive supplier selection
./scripts/login.sh init --supplier <supplier-route>

# Only list the available suppliers
./scripts/login.sh init --list
```

Alternatively, copy the template and fill in your values manually:

```bash
cp scripts/login_config.json_tmpl scripts/login_config.json
```

```json
{
  "url": "https://eforsyning.dk/login/<supplier-route>/forside",
  "supplier_id": "<supplier-route-or-forsyningId>",
  "consumer_number": "YOUR_CONSUMER_NUMBER",
  "code": "YOUR_4DIGIT_CODE",
  "remember_me": false,
  "use_email_tab": false
}
```

- `url` - your supplier's login page (the `<supplier-route>` is the slug in
  the login URL, e.g. `https://eforsyning.dk/login/<route>/forside`)
- `supplier_id` - supplier identifier used to resolve the API server; matched
  against `forsyningId`, route slug or company name in the plant list
- `consumer_number` - your Forbrugernummer
- `code` - the 4-digit login code
- `use_email_tab` - set `true` if you log in with e-mail instead of consumer number

Alternatively, pass a different config file with `--config <path>`.

## 1. Browser-based login replay (network capture)

Replays the website login with Playwright. With `--capture-network` it records
all XHR/fetch requests and JSON responses to `scripts/network_capture.json`,
which is the primary tool for debugging API changes (e.g. when the supplier
moves endpoints or changes the auth flow).

```bash
# Save credentials to the config (optional - or edit login_config.json directly)
./scripts/login.sh record -n YOUR_CONSUMER_NUMBER -c YOUR_CODE

# Replay the login with a visible browser
./scripts/login.sh replay

# Replay headless and capture the network traffic for analysis
./scripts/login.sh replay --headless --capture-network

# Custom capture output file
.venv/bin/python scripts/login_replay.py replay --headless \
    --capture-network --capture-file /tmp/capture.json
```

The capture file contains every request (method, URL, headers, POST body) and
every API response (status, headers, JSON body), timestamped, so you can diff
captures across time or compare against the integration's implementation in
`custom_components/eforsyning/pyeforsyning/eforsyning.py`.

## 2. Direct REST API testing

`test_api.py` walks through the full endpoint sequence used by the integration
and reports pass/fail per step:

1. Resolve the API server from the central plant list
   (`GetVaerkerMedEforsyningerForTekniker` on `umbraco.eforsyning.dk`)
2. `getsecuritytoken` - fetch the security token
3. Calculate the access token: `MD5(MD5(code) + security_token)`
4. `system/login` - authenticate (expects `{"Result": 1}`)
5. `getebrugerinfo`, `FindInstallationer`, `getaktuelaarsmaerke`,
   `getforbrug`, `getberegnregnskab`

```bash
# Run the full endpoint test with the credentials from login_config.json
./scripts/login.sh test

# Or directly
.venv/bin/python scripts/test_api.py

# Different supplier / explicit API server
.venv/bin/python scripts/test_api.py --supplier-id otherplant --api-server https://apiapp.example.dk/plant/
```

`eforsyning_api.py` is the reusable client; it can also fetch data:

```bash
# Authenticate and fetch user info, installations, year marker
./scripts/login.sh fetch

# Fetch everything (incl. consumption + billing) and save to a file
./scripts/login.sh fetch --all -o /tmp/eforsyning_data.json
```

Or use it as a library:

```python
import sys
sys.path.insert(0, "scripts")
from eforsyning_api import EforsyningAPI

api = EforsyningAPI("YOUR_CONSUMER_NUMBER", "YOUR_CODE")
api.authenticate()
user_info = api.get_user_info()
installations = api.find_installations()
forbrug = api.get_forbrug(year=2026)
billing = api.get_billing_details()
```

## Authentication flow (reference)

The API is stateless and token-based - no cookies are required:

1. `GET {api}/system/getsecuritytoken/project/app/consumer/{unr}` -> `{"Token": "..."}`
2. `access_token = MD5(MD5(code) + Token)`
3. `GET {api}/system/login/project/app/consumer/{unr}/installation/1/id/{access_token}` -> `{"Result": 1}`
4. All data endpoints take the access token as `?id={access_token}`

The API server URL is resolved per supplier from
`https://umbraco.eforsyning.dk/umbraco/dff/dffapi/GetVaerkerMedEforsyningerForTekniker`
(match on `forsyningId`, use `appServerUri`).

## Troubleshooting

- **Login replay fails / selectors not found** - the website markup changed.
  Re-run with `--slow-mo 1000` to watch what happens, then update the
  selectors in `login_replay.py::_perform_login`.
- **API test fails at login** - verify the credentials in `login_config.json`,
  and check whether the token algorithm changed by comparing a fresh
  `--capture-network` trace against `eforsyning_api.py`.
- **`playwright` import error** - run `.venv/bin/playwright install chromium`.