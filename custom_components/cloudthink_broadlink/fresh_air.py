"""Capabilities reported by the multifunction fresh-air controller."""

from __future__ import annotations

from math import isfinite


def is_controller(device: dict) -> bool:
    # 温控面板也会导出同名的新风条目，不能仅凭名称给这些条目创建控制实体。
    return "AIR_FRESHER" in (device.get("applianceTypes") or []) and {
        "turnOn", "turnOff", "setMode", "getEnvtemp1", "getHumidity"
    }.issubset(device.get("actions") or [])


def reading(state: dict, key: str):
    value = state.get(key)
    if key in ("temperature", "envtemp1", "humidity"):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        low, high = (0, 100) if key == "humidity" else (-20, 60)
        if type(value) is bool or not isfinite(number) or not low <= number <= high:
            return None
        return number
    if type(value) not in (int, str) or not str(value).strip():
        return None
    return str(value)[:64]


def telemetry_available(state: dict) -> bool | None:
    """A successful live report may omit the discovery connectivity flag."""
    link = state.get("connectivity")
    if link == "REACHABLE":
        return True
    if link == "UNREACHABLE":
        return False
    if link is None and state.get("turnOnState") in ("ON", "OFF"):
        return True
    return None


def panel_backlights(devices: list[dict], room: str) -> list[dict]:
    """Only monitor a single unambiguous four-key panel in the controller room."""
    local = [d for d in devices if d.get("roomName") == room]
    if not any(is_controller(d) for d in local):
        return []
    candidates = [d for d in local if d.get("friendlyName") == "defaultbglight"
                  and "SWITCH" in (d.get("applianceTypes") or [])]
    if len(candidates) != 1:
        return []
    sub = candidates[0].get("additionalApplianceDetails", {}).get("sdid")
    if not sub:
        return []
    keys = [d for d in local if "SCENE_PANEL" in (d.get("applianceTypes") or [])
            and d.get("additionalApplianceDetails", {}).get("sdid") == sub]
    if len(keys) != 4:
        return []
    return [{**candidates[0], "friendlyName": "四键面板", "_monitor_backlight": True}]
