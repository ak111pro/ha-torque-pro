"""Checks on the Home Assistant facing modules, which need Home Assistant to import.

They are read as source (ast) instead: Home Assistant finds the entry hooks by name, and the
odometer's state class decides how long-term statistics treat a lower reading.
"""

import ast
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "torque_pro"


def _module(name: str) -> ast.Module:
    return ast.parse((PACKAGE_DIR / name).read_text(encoding="utf-8"))


def _class(module: ast.Module, name: str) -> ast.ClassDef:
    return next(n for n in module.body if isinstance(n, ast.ClassDef) and n.name == name)


def test_entry_hooks_exist_with_the_names_and_arguments_home_assistant_calls():
    functions = {
        node.name: [arg.arg for arg in node.args.args]
        for node in _module("__init__.py").body
        if isinstance(node, ast.AsyncFunctionDef)
    }
    assert functions["async_remove_config_entry_device"] == ["hass", "entry", "device_entry"]
    assert functions["async_remove_entry"] == ["hass", "entry"]


def test_odometer_uses_state_class_total_without_last_reset():
    profile_sensor = _class(_module("sensor.py"), "TorqueProfileSensor")
    assigned = {
        target.attr: ast.unparse(node.value)
        for node in ast.walk(profile_sensor)
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Attribute)
    }
    # total, not total_increasing: a lower "Odometer reading" correction must not count as a
    # meter reset. No last_reset, so the statistics sum simply follows the reading.
    assert assigned["_attr_state_class"] == "SensorStateClass.TOTAL"
    assert "_attr_last_reset" not in assigned


def test_trip_event_types_are_set_per_entity_not_shared_on_the_class():
    trip_event = _class(_module("event.py"), "TorqueTripEvent")
    class_attributes = {
        target.id
        for node in trip_event.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    assert "_attr_event_types" not in class_attributes


def test_trip_event_relays_the_hubs_trip_end_and_has_no_timer_of_its_own():
    source = (PACKAGE_DIR / "event.py").read_text(encoding="utf-8")
    assert "SIGNAL_TRIP_ENDED" in source
    assert "async_call_later" not in source


def test_unloading_the_entry_cancels_the_hubs_trip_checks():
    setup_entry = next(
        node
        for node in _module("__init__.py").body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "async_setup_entry"
    )
    assert "entry.async_on_unload(hub.async_cancel_trip_timers)" in ast.unparse(setup_entry)
