#!/bin/bash
# Wrapper script for eforsyning.dk login replay and API testing.
# Usage: ./login.sh [init|record|replay|test|fetch] [options]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="${SCRIPT_DIR}/login_config.json"
VENV_PYTHON="${SCRIPT_DIR}/../.venv/bin/python"

# Fall back to system python if the venv is missing
if [ ! -x "$VENV_PYTHON" ]; then
    VENV_PYTHON="python3"
fi

show_help() {
    echo "Eforsyning.dk Login & API Scripts"
    echo ""
    echo "Usage: $0 <action> [options]"
    echo ""
    echo "Actions:"
    echo "  init      Create login_config.json (pick supplier from the plant list)"
    echo "  record    Record login credentials and save to config"
    echo "  replay    Replay the recorded login process (browser)"
    echo "  test      Test the REST API endpoints with real credentials"
    echo "  fetch     Fetch data via the REST API (no browser)"
    echo ""
    echo "Options for 'init':"
    echo "  --supplier NAME             Supplier route or name (skips the picker)"
    echo "  --list                      Only list available suppliers and exit"
    echo "  --force                     Overwrite an existing config file"
    echo ""
    echo "Options for 'record':"
    echo "  -n, --consumer-number NUM   Consumer number (Forbrugernummer)"
    echo "  -c, --code CODE             4-digit code"
    echo "  -r, --remember              Check 'Husk mig' (remember me)"
    echo "  -e, --email                 Use email tab instead of consumer number"
    echo ""
    echo "Options for 'replay':"
    echo "  --headless                  Run browser in headless mode"
    echo "  --slow-mo MS                Slow down operations (default: 500ms)"
    echo "  --capture-network           Capture network traffic to scripts/network_capture.json"
    echo ""
    echo "Options for 'test' / 'fetch':"
    echo "  --supplier-id ID            Supplier forsyningId/route (or 'supplier_id' in config)"
    echo "  --api-server URL            Explicit API server URL (skips lookup)"
    echo "  -o, --output FILE           Write fetched data to FILE (fetch only)"
    echo "  --all                       Fetch all data incl. forbrug and billing (fetch only)"
    echo ""
    echo "Examples:"
    echo "  $0 init"
    echo "  $0 init --supplier mysupplier --force"
    echo "  $0 record -n YOUR_CONSUMER_NUMBER -c YOUR_CODE"
    echo "  $0 replay --capture-network"
    echo "  $0 test"
    echo "  $0 fetch --all -o data.json"
}

case "$1" in
    init)
        shift
        "$VENV_PYTHON" "${SCRIPT_DIR}/init_config.py" --config "$CONFIG_FILE" "$@"
        ;;
    record)
        shift
        "$VENV_PYTHON" "${SCRIPT_DIR}/login_replay.py" record --config "$CONFIG_FILE" "$@"
        ;;
    replay)
        shift
        "$VENV_PYTHON" "${SCRIPT_DIR}/login_replay.py" replay --config "$CONFIG_FILE" "$@"
        ;;
    test)
        shift
        "$VENV_PYTHON" "${SCRIPT_DIR}/test_api.py" --config "$CONFIG_FILE" "$@"
        ;;
    fetch)
        shift
        "$VENV_PYTHON" "${SCRIPT_DIR}/eforsyning_api.py" --config "$CONFIG_FILE" "$@"
        ;;
    help|--help|-h)
        show_help
        ;;
    *)
        echo "Error: Unknown action '$1'"
        show_help
        exit 1
        ;;
esac