"""Coordinador de datos de Storage Manager."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)


class StorageManagerCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Pide periódicamente el estado a la API de Storage Manager."""

    def __init__(
        self,
        hass: HomeAssistant,
        session: aiohttp.ClientSession,
        url: str,
        token: str | None,
        update_interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Storage Manager",
            update_interval=update_interval,
        )
        self._session = session
        self._url = url.rstrip("/")
        self._token = token

    @property
    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self._token} if self._token else {}

    async def _get(self, path: str, params: dict[str, Any] | None = None):
        try:
            async with self._session.get(
                f"{self._url}{path}",
                params=params,
                headers=self._headers,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status == 401:
                    raise ConfigEntryAuthFailed(
                        "API token rejected by Storage Manager"
                    )
                if response.status != 200:
                    raise UpdateFailed(
                        f"{path} respondió HTTP {response.status}"
                    )
                return await response.json()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise UpdateFailed(f"Error de comunicación con {self._url}: {err}") from err

    async def _async_update_data(self) -> dict[str, Any]:
        boxes = await self._get(
            "/api/boxes", {"include_inactive": "false"}
        )
        items = await self._get(
            "/api/items", {"limit": 500, "include_inactive": "false"}
        )

        since = dt_util.start_of_local_day().isoformat()
        movements = await self._get(
            "/api/movements", {"since": since, "limit": 200}
        )

        def created_at(movement: dict[str, Any]):
            parsed = dt_util.parse_datetime(movement.get("created_at") or "")
            return parsed or dt_util.utcnow()

        last_movement = max(movements, key=created_at) if movements else None

        # Contenido de cada caja (para el panel). Una petición por caja y refresco.
        contents: dict[str, Any] = {}
        for box in boxes[:50]:
            data = await self._get(f"/api/boxes/{box['id']}/contents")
            contents[box["code"]] = {
                "total_units": data["total_units"],
                "items": [
                    {
                        "name": row["name"],
                        "quantity": row["quantity"],
                        "unit": row["unit"],
                    }
                    for row in data["items"]
                ],
            }

        return {
            "boxes": boxes,
            "items": items,
            "movements": movements,
            "contents": contents,
            "active_boxes_count": len(boxes),
            "active_items_count": len(items),
            "movements_today_count": len(movements),
            "boxes_without_tag_count": sum(
                1 for box in boxes if not box.get("nfc_tag")
            ),
            "last_movement": last_movement,
        }
