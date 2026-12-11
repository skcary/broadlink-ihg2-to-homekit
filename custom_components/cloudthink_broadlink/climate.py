"""Air conditioners and heaters exposed through the CloudThink bridge."""

from __future__ import annotations

import json
from math import isfinite

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .entity import CloudThinkEntity

_TO_CLOUD = {
    HVACMode.COOL: "COOL",
    HVACMode.HEAT: "HEAT",
    HVACMode.FAN_ONLY: "FAN",
    HVACMode.DRY: "DEHUMIDIFICATION",
    HVACMode.AUTO: "AUTO",
}
_FROM_CLOUD = {value: key for key, value in _TO_CLOUD.items()}

# 云端风速档位：1=自动 2=低 3=中 4=高（与微信小程序显示一致）
_FAN_TO_CLOUD = {"自动": 1, "低": 2, "中": 3, "高": 4}
_FAN_FROM_CLOUD = {value: key for key, value in _FAN_TO_CLOUD.items()}
_POWER_FEATURES = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF


def _heater_temperature_limits(device):
    """Read the target temperature range supplied by device discovery."""
    limits = device["additionalApplianceDetails"].get("range")
    if isinstance(limits, str):
        try:
            limits = json.loads(limits)
        except ValueError:
            return None
    if not isinstance(limits, dict):
        return None
    bounds = limits.get("fixedTargetTemperature")
    if not isinstance(bounds, dict):
        return None
    low, high = bounds.get("min"), bounds.get("max")
    if (
        type(low) in (int, float)
        and type(high) in (int, float)
        and isfinite(low)
        and isfinite(high)
        and low < high
    ):
        return low, high
    return None


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    entities = []
    for item in coordinator.devices:
        types = item.get("applianceTypes") or []
        if "AIR_CONDITION" in types:
            entities.append(CloudThinkClimate(coordinator, item))
        elif "HEATER" in types:
            entities.append(CloudThinkHeater(coordinator, item))
    async_add_entities(entities)


class CloudThinkThermostat(CloudThinkEntity, ClimateEntity):
    """Shared cloud commands and temperature readback."""

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    @property
    def native_current_temperature(self):
        return self.state_data.get("temperature")

    @property
    def native_target_temperature(self):
        return self.state_data.get("targetTemperature")

    # Keep compatibility with Home Assistant versions predating the native API.
    if not hasattr(ClimateEntity, "native_temperature_unit"):
        _attr_temperature_unit = UnitOfTemperature.CELSIUS
        current_temperature = native_current_temperature
        target_temperature = native_target_temperature

    async def async_turn_on(self):
        await self.coordinator.command(self.device, "TurnOnRequest")

    async def async_turn_off(self):
        await self.coordinator.command(self.device, "TurnOffRequest")

    async def _async_set_target_temperature(self, value):
        await self.coordinator.command(
            self.device, "SetTemperatureRequest",
            {"targetTemperature": {"value": value, "scale": "CELSIUS"}},
        )


class CloudThinkClimate(CloudThinkThermostat):
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | _POWER_FEATURES
    )
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL, HVACMode.HEAT, HVACMode.FAN_ONLY, HVACMode.DRY, HVACMode.AUTO]
    _attr_fan_modes = ["自动", "低", "中", "高"]
    _attr_min_temp = 16
    _attr_max_temp = 30
    _attr_target_temperature_step = 1

    @property
    def hvac_mode(self):
        if self.state_data.get("turnOnState") != "ON":
            return HVACMode.OFF
        return _FROM_CLOUD.get(self.state_data.get("mode"), HVACMode.AUTO)

    @property
    def fan_mode(self):
        value = self.state_data.get("fanSpeed")
        if value is None:
            return None
        return _FAN_FROM_CLOUD.get(int(value), str(value))

    async def async_set_hvac_mode(self, hvac_mode):
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
            return
        if self.state_data.get("turnOnState") != "ON":
            await self.async_turn_on()
        await self.coordinator.command(
            self.device, "SetModeRequest",
            {"mode": {"deviceType": "AIR_CONDITION", "value": _TO_CLOUD[hvac_mode]}},
        )

    async def async_set_temperature(self, **kwargs):
        value = int(kwargs[ATTR_TEMPERATURE])
        if not 16 <= value <= 30:
            raise ValueError("Target temperature must be 16–30°C")
        await self._async_set_target_temperature(value)

    async def async_set_fan_mode(self, fan_mode):
        if fan_mode not in _FAN_TO_CLOUD:
            raise ValueError(f"Unknown fan mode: {fan_mode}")
        await self.coordinator.command(
            self.device, "SetFanSpeedRequest", {"fanSpeed": {"value": _FAN_TO_CLOUD[fan_mode]}}
        )


class CloudThinkHeater(CloudThinkThermostat):
    """A heater with power control and a single temperature setpoint."""

    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_supported_features = _POWER_FEATURES

    def __init__(self, coordinator, device):
        super().__init__(coordinator, device)
        if limits := _heater_temperature_limits(device):
            self._attr_min_temp, self._attr_max_temp = limits
            self._attr_supported_features |= ClimateEntityFeature.TARGET_TEMPERATURE

    @property
    def hvac_mode(self):
        power = self.state_data.get("turnOnState")
        if power == "ON":
            return HVACMode.HEAT
        if power == "OFF":
            return HVACMode.OFF
        return None

    async def async_set_hvac_mode(self, hvac_mode):
        if hvac_mode == HVACMode.HEAT:
            await self.async_turn_on()
        elif hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        else:
            raise ServiceValidationError("Heater only supports heat and off")

    async def async_set_temperature(self, **kwargs):
        value = kwargs.get(ATTR_TEMPERATURE)
        if ClimateEntityFeature.TARGET_TEMPERATURE not in self._attr_supported_features:
            raise ServiceValidationError("Heater target temperature range is unknown")
        if (
            type(value) not in (int, float)
            or not self._attr_min_temp <= value <= self._attr_max_temp
        ):
            raise ServiceValidationError(
                f"Heater target temperature must be {self._attr_min_temp}–{self._attr_max_temp}°C"
            )
        await self._async_set_target_temperature(value)

