"""Offline contract tests. Only the HA interfaces used by the integration are stubbed."""
import importlib
import sys
import types
import unittest
from enum import IntFlag
from unittest.mock import AsyncMock, MagicMock, patch

DOMAIN = "cloudthink_broadlink"
PKG = "custom_components." + DOMAIN


def module(name, **attrs):
    m = types.ModuleType(name)
    vars(m).update(attrs)
    return m


class Features(IntFlag):
    TURN_ON = 1
    TURN_OFF = 2
    SET_SPEED = 4
    PRESET_MODE = 8


class FakeEntity:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__()

    def async_on_remove(self, callback):
        pass

    def async_write_ha_state(self):
        pass


class Invalid(Exception):
    pass


def load_integration():
    stubs = {
        "config_entries": module("config_entries", ConfigEntry=object),
        "core": module("core", HomeAssistant=object, callback=lambda f: f),
        "exceptions": module("exceptions", ServiceValidationError=Invalid, HomeAssistantError=RuntimeError),
        "helpers.update_coordinator": module("coordinator", DataUpdateCoordinator=dict, UpdateFailed=RuntimeError),
        "helpers.entity": module("entity", DeviceInfo=dict, Entity=FakeEntity, EntityCategory=MagicMock()),
        "helpers.event": module("event", async_call_later=MagicMock()),
        "const": module("const", EntityCategory=MagicMock()),
        "components.light": module("light", LightEntity=type("Light", (FakeEntity,), {}),
                                  ColorMode=types.SimpleNamespace(ONOFF="onoff", BRIGHTNESS="brightness", COLOR_TEMP="color_temp")),
        "components.fan": module("fan", FanEntity=type("Fan", (FakeEntity,), {}), FanEntityFeature=Features),
        "components.sensor": module("sensor", SensorEntity=type("Sensor", (FakeEntity,), {}),
                                   SensorDeviceClass=MagicMock(), SensorStateClass=MagicMock()),
        "components.select": module("select", SelectEntity=type("Select", (FakeEntity,), {})),
        "components.binary_sensor": module("binary_sensor", BinarySensorEntity=type("Binary", (FakeEntity,), {}),
                                          BinarySensorDeviceClass=MagicMock()),
    }
    with patch.dict(sys.modules, {"homeassistant."+k: v for k, v in stubs.items()}):
        return {name: importlib.import_module(PKG + ("." + name if name else ""))
                for name in ("", "light", "fan", "sensor", "binary_sensor", "select")}


mods = load_integration()


def make_device(name="顶灯", types=("SWITCH", "LIGHT"), actions=("turnOn", "turnOff"), **options):
    return dict(applianceId=name, friendlyName=name, roomName="客厅", applianceTypes=list(types),
                actions=list(actions), **options)


def coordinator(devices, **state):
    c = MagicMock(devices=devices, failed_ids=set(), last_update_success=True)
    c.data = {d["applianceId"]: dict(state) for d in devices}
    c.command = AsyncMock()
    return c


async def setup(platform, c):
    entities = []
    h = types.SimpleNamespace(data={DOMAIN: {"local": c}})
    await mods[platform].async_setup_entry(h, types.SimpleNamespace(entry_id="local"), entities.extend)
    return entities


class Tests(unittest.IsolatedAsyncioTestCase):
    async def test_switch_only_light(self):
        c = coordinator([make_device(), make_device("一键断电")], turnOnState="ON", brightness=42)
        for lamp in await setup("light", c):
            self.assertEqual(lamp.color_mode, "onoff")
            self.assertEqual(lamp._attr_supported_color_modes, {"onoff"})
            self.assertIsNone(lamp.brightness)
            with self.assertRaises(Invalid):
                await lamp.async_turn_on(brightness=180)
            with self.assertRaises(Invalid):
                await lamp.async_turn_on(color_temp_kelvin=4000)
            c.command.assert_not_awaited()

    async def test_group_preserves_color(self):
        dev = make_device("灯组", ("LIGHT",), ["setColorTemperature", "setBrightnessPercentage"])
        c = coordinator([dev], turnOnState="ON", brightness=100, colorTemperatureInKelvin=0)
        lamp, = await setup("light", c)
        self.assertEqual((lamp.color_mode, lamp.brightness, lamp.color_temp_kelvin), ("color_temp", 255, 2700))
        await lamp.async_turn_on(brightness=255)
        c.command.assert_awaited_once_with(dev, "SetBrightnessPercentageRequest", {"brightness": {"value": 100}})

    def primary(self):
        return make_device("新风", ("AIR_FRESHER",),
                           ("turnOn", "turnOff", "setMode", "setFanSpeed", "getEnvtemp1", "getHumidity"))

    async def test_partition_and_backlight(self):
        sub = {"sdid": "panel"}
        bg = make_device("defaultbglight", additionalApplianceDetails=sub)
        keys = [make_device(f"键{n}", ("SCENE_PANEL",), additionalApplianceDetails=sub) for n in range(4)]
        get = mods[""].selected_devices
        devices = [self.primary(), bg, *keys]
        chosen = get(devices, "客厅")
        self.assertEqual(len(chosen), 2)
        c = coordinator(chosen, turnOnState="ON", connectivity="REACHABLE")
        self.assertEqual(await setup("light", c), [])
        self.assertEqual([x.is_on for x in await setup("binary_sensor", c)], [True, True])
        self.assertEqual(len(get(devices[:-1], "客厅")), 1)
        self.assertEqual(len(get(devices + [bg], "客厅")), 1)
        c.command.assert_not_awaited()

    async def test_no_extra_entities_for_secondary(self):
        c = coordinator([make_device("新风", ("AIR_FRESHER",), ("turnOn", "turnOff", "setFanSpeed"))])
        for platform in ("fan", "sensor", "binary_sensor", "select"):
            self.assertEqual(await setup(platform, c), [])

    async def test_sensors(self):
        c = coordinator([self.primary()], temperature="0", envtemp1=-3.5, humidity=0, mode="FAN",
                        fanSpeed=2, faultState="NORMAL", connectivity="REACHABLE")
        sensors = await setup("sensor", c)
        self.assertEqual({s.key: s.native_value for s in sensors},
                         dict(temperature=0, envtemp1=-3.5, humidity=0, mode="FAN", fanSpeed="2", faultState="NORMAL"))
        self.assertEqual(len({s._attr_unique_id for s in sensors}), 6)
        c.data["新风"] = {"humidity": 120, "envtemp1": "nan", "temperature": True}
        self.assertTrue(all(s.native_value is None for s in sensors))
        c.failed_ids.add("新风")
        self.assertTrue(all(not s.available for s in sensors))
        c.command.assert_not_awaited()

    async def test_fan(self):
        dev = self.primary()
        c = coordinator([dev], turnOnState="ON")
        fan, = await setup("fan", c)
        self.assertTrue(fan.is_on)
        with self.assertRaises(Invalid):
            await fan.async_turn_on(percentage=105)
        with self.assertRaises(Invalid):
            await fan.async_turn_on(preset_mode="unsupported")
        c.command.assert_not_awaited()
        await fan.async_turn_off()
        c.command.assert_awaited_once_with(dev, "TurnOffRequest")

    async def test_timer_cancel_and_reschedule(self):
        dev = self.primary()
        c = coordinator([dev], turnOnState="OFF", connectivity="REACHABLE")
        timer, = await setup("select", c)
        timer.hass = object()
        with self.assertRaises(Invalid):
            await timer.async_select_option("15 分钟")
        c.data["新风"]["turnOnState"] = "ON"
        with patch.object(mods["select"], "async_call_later") as schedule:
            await timer.async_select_option("15 分钟")
            self.assertEqual(schedule.call_args.args[1], 900)
            old = schedule.call_args.args[2]
            await timer.async_select_option("30 分钟")
            await old(None)
            self.assertIn("off_at", timer.extra_state_attributes)
            stop = schedule.call_args.args[2]
            await timer.async_select_option("未开启")
            await stop(None)
            await timer.async_select_option("60 分钟")
            c.failed_ids.add("新风")
            timer._on_update()
            c.failed_ids.clear()
            await schedule.call_args.args[2](None)
            c.command.assert_not_awaited()
            await timer.async_select_option("120 分钟")
            await schedule.call_args.args[2](None)
            await schedule.call_args.args[2](None)
            c.command.assert_awaited_once_with(dev, "TurnOffRequest")
            self.assertEqual(timer.extra_state_attributes, {})

    async def test_live_power_report_without_discovery_connectivity(self):
        c = coordinator([self.primary()], turnOnState="ON", mode="QUITE", fanSpeed=2, faultState="NORMAL")
        link, = await setup("binary_sensor", c)
        timer, = await setup("select", c)
        timer.hass = object()
        self.assertIs(link.is_on, True)
        with patch.object(mods["select"], "async_call_later"):
            await timer.async_select_option("15 分钟")
            self.assertIn("off_at", timer.extra_state_attributes)
        c.data["新风"] = {"turnOnState": "ON", "connectivity": "UNREACHABLE"}
        self.assertIs(link.is_on, False)
        timer._on_update()
        self.assertEqual(timer.extra_state_attributes, {})
        c.data["新风"] = {}
        self.assertIsNone(link.is_on)
        c.command.assert_not_awaited()

    async def test_five_speeds_and_presets(self):
        dev = self.primary()
        c = coordinator([dev], turnOnState="ON", fanSpeed=2, mode="QUITE")
        fan, = await setup("fan", c)
        self.assertEqual((fan.preset_mode, fan.percentage), ("睡眠", 20))
        async def reply(device, name, payload):
            if name == "SetFanSpeedRequest":
                c.data["新风"]["fanSpeed"] = payload["fanSpeed"]["value"]
            elif name == "SetModeRequest":
                c.data["新风"]["mode"] = payload["mode"]["value"]
        c.command.side_effect = reply
        for name, code in [("新风", "FAN"), ("睡眠", "QUITE")]:
            await fan.async_set_preset_mode(name)
            c.command.assert_awaited_with(dev, "SetModeRequest", {"mode": {"deviceType": "AIR_FRESHER", "value": code}})
            self.assertEqual(fan.preset_mode, name)
        for percent, code in [(20, 2), (40, 7), (60, 3), (80, 8), (100, 4)]:
            await fan.async_set_percentage(percent)
            c.command.assert_awaited_with(dev, "SetFanSpeedRequest", {"fanSpeed": {"value": code}})
            self.assertEqual(fan.percentage, percent)
        c.command.side_effect = None
        with self.assertRaises(RuntimeError):
            await fan.async_set_percentage(20)
        with self.assertRaises(RuntimeError):
            await fan.async_set_preset_mode("新风")
        c.data["新风"]["turnOnState"] = "OFF"
        with self.assertRaises(Invalid):
            await fan.async_set_percentage(60)
        self.assertEqual(fan.percentage, 0)
        await fan.async_set_percentage(0)
        c.command.assert_awaited_with(dev, "TurnOffRequest")
