"""Read-only panel backlight and controller connectivity."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory

from .const import DOMAIN
from .entity import CloudThinkEntity
from .fresh_air import is_controller, telemetry_available


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    entities = []
    for item in coordinator.devices:
        if item.get("_monitor_backlight"):
            entities.append(Backlight(coordinator, item, "backlight"))
        if is_controller(item):
            entities.append(Connectivity(coordinator, item, "connectivity"))
    async_add_entities(entities)


class Backlight(CloudThinkEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.LIGHT

    def __init__(self, coordinator, device, suffix):
        super().__init__(coordinator, device, suffix)
        self._attr_name = "背光"

    @property
    def is_on(self):
        return {"ON": True, "OFF": False}.get(self.state_data.get("turnOnState"))


class Connectivity(CloudThinkEntity, BinarySensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator, device, suffix):
        super().__init__(coordinator, device, suffix)
        self._attr_name = "连接"

    @property
    def is_on(self):
        return telemetry_available(self.state_data)

    @property
    def extra_state_attributes(self):
        return {"source": "connectivity" if self.state_data.get("connectivity") is not None else "state_report"}
