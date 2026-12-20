"""Five-speed fresh air controller with the existing power switch kept intact."""

from __future__ import annotations

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import DOMAIN
from .entity import CloudThinkEntity
from .fresh_air import is_controller, telemetry_available

# 小程序逐档切换并与实时回报对照，QUITE 是设备实际返回的拼写。
SPEEDS = (2, 7, 3, 8, 4)
PRESETS = {"新风": "FAN", "睡眠": "QUITE"}


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        FreshAirFan(coordinator, item)
        for item in coordinator.devices if is_controller(item)
    )


class FreshAirFan(CloudThinkEntity, FanEntity):
    _attr_preset_modes = list(PRESETS)
    _attr_speed_count = len(SPEEDS)

    def __init__(self, coordinator, device):
        super().__init__(coordinator, device, "fan")
        self._attr_name = "风机"
        self._attr_supported_features = (
            FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF | FanEntityFeature.PRESET_MODE
        )
        if "setFanSpeed" in device["actions"]:
            self._attr_supported_features |= FanEntityFeature.SET_SPEED

    @property
    def is_on(self):
        return {"ON": True, "OFF": False}.get(self.state_data.get("turnOnState"))

    @property
    def preset_mode(self):
        code = self.state_data.get("mode")
        return next((name for name, value in PRESETS.items() if value == code), None)

    @property
    def percentage(self):
        if self.is_on is False:
            return 0
        if self.is_on is None:
            return None
        code = str(self.state_data.get("fanSpeed"))
        return next((i * 20 for i, speed in enumerate(SPEEDS, 1) if str(speed) == code), None)

    def _validate_speed(self, percentage):
        if ("setFanSpeed" not in self.device["actions"] or type(percentage) is not int
                or not 0 <= percentage <= 100):
            raise ServiceValidationError("新风档位无效")

    def _check_running(self):
        if not self.available or not self.is_on or telemetry_available(self.state_data) is not True:
            raise ServiceValidationError("请确认新风已开启且在线")

    async def async_set_percentage(self, percentage):
        self._validate_speed(percentage)
        if percentage == 0:
            await self.async_turn_off()
            return
        self._check_running()
        value = SPEEDS[(percentage - 1) // 20]
        await self.coordinator.command(self.device, "SetFanSpeedRequest", {"fanSpeed": {"value": value}})
        if str(self.state_data.get("fanSpeed")) != str(value):
            raise HomeAssistantError("新风风速尚未回读确认，请核对小程序")

    async def async_set_preset_mode(self, preset_mode):
        if preset_mode not in PRESETS:
            raise ServiceValidationError("新风模式无效")
        self._check_running()
        await self.coordinator.command(
            self.device, "SetModeRequest",
            {"mode": {"deviceType": "AIR_FRESHER", "value": PRESETS[preset_mode]}},
        )
        if self.preset_mode != preset_mode:
            raise HomeAssistantError("新风模式尚未回读确认，请核对小程序")

    async def async_turn_on(self, percentage=None, preset_mode=None, **kwargs):
        if preset_mode is not None and preset_mode not in PRESETS:
            raise ServiceValidationError("新风模式无效")
        if percentage is not None:
            self._validate_speed(percentage)
            if percentage == 0:
                await self.async_turn_off()
                return
        if not self.is_on:
            await self.coordinator.command(self.device, "TurnOnRequest")
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
        if percentage is not None:
            await self.async_set_percentage(percentage)

    async def async_turn_off(self, **kwargs):
        await self.coordinator.command(self.device, "TurnOffRequest")
