"""User-initiated, cancellable HA-side fresh air timer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from homeassistant.components.select import SelectEntity
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN
from .entity import CloudThinkEntity
from .fresh_air import is_controller, telemetry_available

CANCEL = "未开启"
DURATIONS = {f"{minutes} 分钟": minutes for minutes in (15, 30, 60, 120)}


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        FreshAirTimer(coordinator, item)
        for item in coordinator.devices if is_controller(item)
    )


class FreshAirTimer(CloudThinkEntity, SelectEntity):
    _attr_options = [CANCEL, *DURATIONS]
    _attr_icon = "mdi:timer-outline"

    def __init__(self, coordinator, device):
        super().__init__(coordinator, device, "off_timer")
        self._attr_name = "延迟关闭"
        self._cancel = None
        self._deadline = None
        self._attr_current_option = CANCEL

    @property
    def extra_state_attributes(self):
        return {"off_at": self._deadline.isoformat()} if self._deadline else {}

    @callback
    def _clear(self):
        if self._cancel:
            self._cancel()
        self._cancel = self._deadline = None
        self._attr_current_option = CANCEL

    def _running(self):
        return (self.available and self.state_data.get("turnOnState") == "ON"
                and telemetry_available(self.state_data) is True)

    @callback
    def _on_update(self):
        if self._deadline and not self._running():
            self._clear()
            self.async_write_ha_state()

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self._on_update))
        self.async_on_remove(self._clear)

    async def async_select_option(self, option):
        if option == CANCEL:
            self._clear()
            self.async_write_ha_state()
            return
        if option not in DURATIONS or not self._running():
            raise ServiceValidationError("请确认新风已开启且在线，并选择有效时长")
        self._clear()
        delay = DURATIONS[option] * 60
        deadline = datetime.now(timezone.utc) + timedelta(seconds=delay)

        async def expire(_now):
            if self._deadline is not deadline:
                return
            self._cancel = self._deadline = None
            self._attr_current_option = CANCEL
            self.async_write_ha_state()
            if self._running():
                await self.coordinator.command(self.device, "TurnOffRequest")

        self._deadline = deadline
        self._attr_current_option = option
        self._cancel = async_call_later(self.hass, delay, expire)
        self.async_write_ha_state()
