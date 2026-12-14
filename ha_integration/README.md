# Home Assistant Integration - Storage Manager

Custom integration for Home Assistant (HA 2026.12+) to monitor and manage your Storage Manager API.

## Installation

1. Copy the `storage_manager` folder into your Home Assistant configuration directory:
   `/config/custom_components/storage_manager/`
2. Restart Home Assistant.
3. Go to **Settings** -> **Devices & Services** -> **Add Integration** and search for **Storage Manager**.
4. Enter your API URL (e.g., `http://localhost:8000`) and optional API Token (`API_TOKEN`).

## NFC Automation Note

Tags must be programmed **without an NDEF URL**: the Home Assistant companion app only fires the `tag_scanned` event for raw/tag UIDs or tags without URI records.

See `examples/tag_scanned.yaml` and `examples/dashboard_storage.yaml` for automation and Lovelace dashboard examples.
