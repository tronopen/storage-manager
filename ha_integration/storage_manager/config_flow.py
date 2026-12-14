"""Config flow de Storage Manager."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_URL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_URL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=10)


async def _validate(hass: HomeAssistant, url: str, token: str | None) -> None:
    """Comprueba conectividad y credenciales; lanza excepciones propias."""
    headers = {"X-API-Key": token} if token else {}
    base = url.rstrip("/")
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.get(f"{base}/health", headers=headers) as response:
                if response.status != 200:
                    raise CannotConnect(f"/health devolvió {response.status}")
            async with session.get(f"{base}/api/boxes", headers=headers) as response:
                if response.status == 401:
                    raise InvalidAuth("API token rechazado")
                if response.status != 200:
                    raise CannotConnect(f"/api/boxes devolvió {response.status}")
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnect(str(err)) from err


class CannotConnect(Exception):
    """No se puede alcanzar la API."""


class InvalidAuth(Exception):
    """El token no es válido."""


class StorageManagerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Alta por interfaz, más importación desde configuration.yaml."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            token = user_input.get(CONF_TOKEN) or None
            await self.async_set_unique_id(url)
            self._abort_if_unique_id_configured()

            try:
                await _validate(self.hass, url, token)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001 - el usuario necesita ver algo
                _LOGGER.exception("Error inesperado validando Storage Manager")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title=f"Storage Manager ({url})",
                    data={
                        CONF_URL: url,
                        CONF_TOKEN: token,
                        CONF_SCAN_INTERVAL: user_input.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                        ),
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=DEFAULT_URL): cv.url,
                    vol.Optional(CONF_TOKEN, default=""): cv.string,
                    vol.Optional(
                        CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                    ): cv.positive_int,
                }
            ),
            errors=errors,
        )

    async def async_step_import(self, import_config: dict[str, Any]) -> FlowResult:
        """Crea la entrada a partir del bloque YAML de configuration.yaml."""
        url = str(import_config[CONF_URL]).rstrip("/")
        token = import_config.get(CONF_TOKEN) or None
        await self.async_set_unique_id(url)
        self._abort_if_unique_id_configured()

        try:
            await _validate(self.hass, url, token)
        except CannotConnect:
            return self.async_abort(reason="cannot_connect")
        except InvalidAuth:
            return self.async_abort(reason="invalid_auth")

        return self.async_create_entry(
            title=f"Storage Manager ({url})",
            data={
                CONF_URL: url,
                CONF_TOKEN: token,
                CONF_SCAN_INTERVAL: import_config.get(
                    CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                ),
            },
        )
