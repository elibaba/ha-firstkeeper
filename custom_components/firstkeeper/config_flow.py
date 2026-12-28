"""Config flow for ThinMoo FirstKeeper."""

from __future__ import annotations

from typing import Any
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FirstKeeperApiClient, FirstKeeperAuthError, FirstKeeperError
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_ALLOW_AUTO_LOGIN,
    CONF_EMAIL,
    CONF_HISTORY_DAYS,
    CONF_LOG_INTERVAL,
    CONF_PASSWORD,
    CONF_RING_INTERVAL,
    DEFAULT_ALLOW_AUTO_LOGIN,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_LOG_INTERVAL,
    DEFAULT_RING_INTERVAL,
    DOMAIN,
)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ACCESS_TOKEN): str,
        vol.Optional(CONF_EMAIL, default=""): str,
        vol.Optional(CONF_HISTORY_DAYS, default=DEFAULT_HISTORY_DAYS): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=14)
        ),
        vol.Optional(CONF_LOG_INTERVAL, default=DEFAULT_LOG_INTERVAL): vol.All(
            vol.Coerce(int), vol.Range(min=5, max=120)
        ),
        vol.Optional(CONF_RING_INTERVAL, default=DEFAULT_RING_INTERVAL): vol.All(
            vol.Coerce(int), vol.Range(min=4, max=60)
        ),
    }
)


class FirstKeeperConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for ThinMoo FirstKeeper."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            token = user_input[CONF_ACCESS_TOKEN].strip()
            email = user_input.get(CONF_EMAIL, "").strip()
            session = async_get_clientsession(self.hass)
            api = FirstKeeperApiClient(
                session=session,
                email=email,
                access_token=token,
                allow_auto_login=False,
            )
            try:
                communities = await api.async_get_communities()
                doors = await api.async_get_doors()
            except FirstKeeperAuthError:
                errors["base"] = "invalid_auth"
            except FirstKeeperError:
                errors["base"] = "cannot_connect"
            else:
                if not communities or not doors:
                    errors["base"] = "no_doors"
                else:
                    entry_data = {
                        CONF_ACCESS_TOKEN: token,
                        CONF_EMAIL: email,
                        CONF_PASSWORD: "",
                        CONF_ALLOW_AUTO_LOGIN: DEFAULT_ALLOW_AUTO_LOGIN,
                        CONF_HISTORY_DAYS: user_input[CONF_HISTORY_DAYS],
                        CONF_LOG_INTERVAL: user_input[CONF_LOG_INTERVAL],
                        CONF_RING_INTERVAL: user_input[CONF_RING_INTERVAL],
                    }
                    title = communities[0].get("name") or email or "FirstKeeper"
                    return self.async_create_entry(title=title, data=entry_data)

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            token = user_input[CONF_ACCESS_TOKEN].strip()
            session = async_get_clientsession(self.hass)
            api = FirstKeeperApiClient(
                session=session,
                email=entry.data.get(CONF_EMAIL, ""),
                access_token=token,
                allow_auto_login=False,
            )
            try:
                await api.async_get_communities()
            except FirstKeeperAuthError:
                errors["base"] = "invalid_auth"
            except FirstKeeperError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data={**entry.data, CONF_ACCESS_TOKEN: token},
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({vol.Required(CONF_ACCESS_TOKEN): str}),
            errors=errors,
        )
