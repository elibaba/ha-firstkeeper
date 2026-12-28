"""Config flow for ThinMoo FirstKeeper."""

from __future__ import annotations

from typing import Any
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import FirstKeeperApiClient, FirstKeeperAuthError, FirstKeeperError
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_ALLOW_AUTO_LOGIN,
    CONF_EMAIL,
    CONF_FORCE_LOGIN,
    CONF_HISTORY_DAYS,
    CONF_LOG_INTERVAL,
    CONF_PASSWORD,
    CONF_RING_INTERVAL,
    CONF_USER_ID,
    DEFAULT_ALLOW_AUTO_LOGIN,
    DEFAULT_FORCE_LOGIN,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_LOG_INTERVAL,
    DEFAULT_RING_INTERVAL,
    DOMAIN,
)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
        vol.Optional(CONF_FORCE_LOGIN, default=DEFAULT_FORCE_LOGIN): bool,
        vol.Optional(CONF_ALLOW_AUTO_LOGIN, default=DEFAULT_ALLOW_AUTO_LOGIN): bool,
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

    async def _async_login(
        self, email: str, password: str, force_login: bool, errors: dict[str, str]
    ) -> FirstKeeperApiClient | None:
        """Log in with email and password; return a client holding a fresh token.

        ThinMoo allows one session per account, so this signs the mobile app out.
        """
        api = FirstKeeperApiClient(
            session=async_get_clientsession(self.hass),
            email=email,
            password=password,
            allow_auto_login=False,
            force_login=force_login,
        )
        try:
            await api.async_login()
        except FirstKeeperAuthError:
            errors["base"] = "invalid_auth"
        except FirstKeeperError:
            errors["base"] = "cannot_connect"
        else:
            return api
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            force_login = user_input.get(CONF_FORCE_LOGIN, DEFAULT_FORCE_LOGIN)
            api = await self._async_login(email, password, force_login, errors)
            if api is not None:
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
                            CONF_EMAIL: email,
                            CONF_PASSWORD: password,
                            CONF_ACCESS_TOKEN: api.access_token,
                            CONF_USER_ID: api.user_id,
                            CONF_FORCE_LOGIN: force_login,
                            CONF_ALLOW_AUTO_LOGIN: user_input.get(
                                CONF_ALLOW_AUTO_LOGIN, DEFAULT_ALLOW_AUTO_LOGIN
                            ),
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
        """Log in again to renew the access token."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            force_login = user_input.get(
                CONF_FORCE_LOGIN, entry.data.get(CONF_FORCE_LOGIN, DEFAULT_FORCE_LOGIN)
            )
            api = await self._async_login(email, password, force_login, errors)
            if api is not None:
                return self.async_update_reload_and_abort(
                    entry,
                    data={
                        **entry.data,
                        CONF_EMAIL: email,
                        CONF_PASSWORD: password,
                        CONF_ACCESS_TOKEN: api.access_token,
                        CONF_USER_ID: api.user_id,
                        CONF_FORCE_LOGIN: force_login,
                        CONF_ALLOW_AUTO_LOGIN: user_input.get(
                            CONF_ALLOW_AUTO_LOGIN,
                            entry.data.get(
                                CONF_ALLOW_AUTO_LOGIN, DEFAULT_ALLOW_AUTO_LOGIN
                            ),
                        ),
                    },
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_EMAIL, default=entry.data.get(CONF_EMAIL, "")
                    ): str,
                    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                    vol.Optional(
                        CONF_FORCE_LOGIN,
                        default=entry.data.get(CONF_FORCE_LOGIN, DEFAULT_FORCE_LOGIN),
                    ): bool,
                    vol.Optional(
                        CONF_ALLOW_AUTO_LOGIN,
                        default=entry.data.get(
                            CONF_ALLOW_AUTO_LOGIN, DEFAULT_ALLOW_AUTO_LOGIN
                        ),
                    ): bool,
                }
            ),
            errors=errors,
        )
