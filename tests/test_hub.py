"""Tests for TorqueHub (routing, merging, announcements) without Home Assistant.

All phone ids, emails, vehicle names and sensor names below are synthetic examples,
not data from a real home.
"""

import asyncio

import ha_stubs
import pytest

from custom_components.torque_pro.const import (
    CONF_DRIVING_TIMEOUT,
    CONF_EMAIL,
    DOMAIN,
    SIGNAL_NEW_SENSORS,
    SIGNAL_NEW_VEHICLE,
    SIGNAL_TRIP_ENDED,
    SIGNAL_UPDATE,
    TRIP_NOTICE,
    TRIP_RESUMED,
    TRIP_STARTED,
    TRIP_TIMEOUT,
)
from custom_components.torque_pro.hub import MAX_SESSIONS, TorqueHub, async_remove_store
from custom_components.torque_pro.protocol import Upload

PHONE1 = "a1b2c3d4e5f6g7h8"
PHONE2 = "ffffffffffff1111"
TRUCK = "Family Truck"
TRUCK_VID = "a1b2c3d4e5f6_family_truck"
VAN = "Work Van"
VAN_VID = "a1b2c3d4e5f6_work_van"


def handle(hub, phone_id=PHONE1, session="s1", **kwargs):
    """Feed one upload to the hub and return its answer."""
    kwargs.setdefault("email", None)
    upload = Upload(phone_id=phone_id, session=session, **kwargs)
    return hub.async_handle_upload(upload)


def restart(hub):
    """What Home Assistant does on a reload: flush the hub, then load it into a new one."""
    asyncio.run(hub.async_flush())
    fresh = TorqueHub(ha_stubs.FakeHomeAssistant(), ha_stubs.FakeConfigEntry())
    asyncio.run(fresh.async_load())
    return fresh


# --- 1. e-mail filter ---------------------------------------------------------


def test_email_filter_accepts_everything_when_unset(hub):
    assert handle(hub, phone_id=PHONE1, profile={"Name": TRUCK})
    assert handle(hub, phone_id=PHONE2, profile={"Name": TRUCK})
    assert len(hub.vehicles) == 2


def test_email_filter_from_entry_data(hub):
    hub.entry.data[CONF_EMAIL] = "fleet@example.com"
    assert handle(hub, profile={"Name": TRUCK}, email="fleet@example.com")
    assert not handle(hub, profile={"Name": VAN}, email="other@example.com")
    assert set(hub.vehicles) == {TRUCK_VID}


def test_email_filter_options_win_over_data(hub):
    hub.entry.data[CONF_EMAIL] = "old@example.com"
    hub.entry.options[CONF_EMAIL] = "new@example.com"
    assert not handle(hub, profile={"Name": TRUCK}, email="old@example.com")
    assert handle(hub, profile={"Name": TRUCK}, email="new@example.com")


def test_email_filter_ignores_case_and_surrounding_spaces(hub):
    hub.entry.options[CONF_EMAIL] = "  Fleet@Example.COM  "
    assert handle(hub, values={"5": 90.0}, email="fleet@example.com")
    assert handle(hub, values={"5": 91.0}, email="  FLEET@EXAMPLE.com ")


def test_filtered_upload_changes_nothing(hub):
    hub.entry.options[CONF_EMAIL] = "fleet@example.com"
    handle(hub, profile={"Name": TRUCK}, email="fleet@example.com")
    vehicle = hub.vehicles[TRUCK_VID]

    assert not handle(hub, values={"5": 99.0}, email="other@example.com")
    assert vehicle.values == {}
    assert not handle(hub, profile={"Name": VAN}, email="x@example.com")
    assert set(hub.vehicles) == {TRUCK_VID}
    assert ha_stubs.sent(SIGNAL_NEW_VEHICLE) == [(hub.entry.entry_id, TRUCK_VID)]


# --- 2. profile uploads create vehicles ---------------------------------------


def test_profile_creates_vehicle_and_signals_new_vehicle_once(hub):
    assert handle(hub, session="s1", profile={"Name": TRUCK, "FuelType": "Petrol"})
    vehicle = hub.vehicles[TRUCK_VID]
    assert vehicle.vehicle_id == TRUCK_VID
    assert vehicle.name == TRUCK
    assert vehicle.phone_id == PHONE1
    assert vehicle.profile["FuelType"] == "Petrol"
    assert ha_stubs.sent(SIGNAL_NEW_VEHICLE) == [(hub.entry.entry_id, TRUCK_VID)]

    # the app sends its profile with every request: no re-signal, name stays as it was
    assert handle(hub, session="s2", profile={"Name": TRUCK})
    assert set(hub.vehicles) == {TRUCK_VID}
    assert vehicle.name == TRUCK
    assert len(ha_stubs.sent(SIGNAL_NEW_VEHICLE)) == 1


def test_new_vehicle_has_its_profile_when_it_is_announced(hub):
    announced = []

    def listener(_hass, signal, *payload):
        if signal == SIGNAL_NEW_VEHICLE:
            announced.append(dict(hub.vehicles[payload[1]].profile))

    ha_stubs.dispatcher_send.side_effect = listener
    handle(hub, profile={"Name": TRUCK, "Weight": "1500"})
    assert announced == [{"Name": TRUCK, "Weight": "1500"}]


def test_renamed_profile_creates_a_second_vehicle(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, session="s2", profile={"Name": VAN})
    assert set(hub.vehicles) == {TRUCK_VID, VAN_VID}
    assert len(ha_stubs.sent(SIGNAL_NEW_VEHICLE)) == 2


def test_same_profile_name_on_two_phones_gives_two_vehicles(hub):
    handle(hub, phone_id=PHONE1, profile={"Name": TRUCK})
    handle(hub, phone_id=PHONE2, profile={"Name": TRUCK})
    assert set(hub.vehicles) == {TRUCK_VID, "ffffffffffff_family_truck"}


# --- 3. value uploads are routed by session, else by last vehicle -------------


def test_value_uploads_follow_their_session(hub):
    handle(hub, session="s1", profile={"Name": TRUCK})
    handle(hub, session="s2", profile={"Name": VAN})
    handle(hub, session="s1", values={"5": 91.0})
    handle(hub, session="s2", values={"5": 92.0})
    assert hub.vehicles[TRUCK_VID].values == {"5": 91.0}
    assert hub.vehicles[VAN_VID].values == {"5": 92.0}


def test_value_upload_without_session_goes_to_the_last_vehicle(hub):
    handle(hub, session="s1", profile={"Name": TRUCK})
    handle(hub, session="s2", profile={"Name": VAN})
    assert handle(hub, session=None, values={"5": 93.0})
    assert hub.vehicles[VAN_VID].values["5"] == 93.0  # the van profile was the last one seen
    assert hub.vehicles[TRUCK_VID].values == {}


def test_upload_before_any_vehicle_is_accepted_but_not_routed(hub):
    # nothing to route to yet: the values are dropped, but the upload was not filtered out
    assert handle(hub, values={"5": 1.0}) is True
    assert hub.vehicles == {}


def test_restart_during_a_trip_keeps_both_uploads_routed(hub):
    handle(hub, session="s1", profile={"Name": TRUCK})
    handle(hub, session="s1", values={"5": 90.0})
    hub2 = restart(hub)
    assert set(hub2.vehicles) == {TRUCK_VID}
    assert hub2._last_vehicle_of_phone == {PHONE1: TRUCK_VID}

    # the known session keeps routing, and a brand-new session (Torque restarted too)
    # or a session-less upload still lands on the phone's last vehicle
    assert handle(hub2, session="s1", values={"5": 91.0})
    assert handle(hub2, session="s3", values={"d": 60.0})
    assert handle(hub2, session=None, values={"d": 61.0})
    assert hub2.vehicles[TRUCK_VID].values == {"5": 91.0, "d": 61.0}


def test_last_vehicle_of_phone_follows_profiles_only(hub):
    handle(hub, session="s1", profile={"Name": TRUCK})
    handle(hub, session="s2", profile={"Name": VAN})
    handle(hub, session="s1", values={"5": 91.0})
    assert hub._last_vehicle_of_phone[PHONE1] == VAN_VID  # value uploads do not move it
    handle(hub, session="s1", profile={"Name": TRUCK})
    assert hub._last_vehicle_of_phone[PHONE1] == TRUCK_VID


# --- 4. metadata that arrives before the profile ------------------------------


def test_meta_before_the_profile_is_kept_and_merged(hub):
    meta = {"abc": {"full_name": "Custom sensor", "user_unit": "kPa"}}
    assert handle(hub, values={"abc": 111.0}, meta=meta)  # no vehicle yet, values dropped
    assert hub.vehicles == {}
    assert hub._pending_meta["s1"]["abc"]["full_name"] == "Custom sensor"

    assert handle(hub, profile={"Name": TRUCK})  # the profile names the session's vehicle
    vehicle = hub.vehicles[TRUCK_VID]
    assert vehicle.sensors["abc"]["full_name"] == "Custom sensor"
    assert vehicle.sensors["abc"]["user_unit"] == "kPa"
    assert "s1" not in hub._pending_meta

    assert handle(hub, values={"abc": 112.0})
    assert vehicle.values["abc"] == 112.0


def test_only_five_pending_sessions_are_kept(hub):
    for i in range(1, 7):
        handle(
            hub, session=f"s{i}", values={"abc": float(i)}, meta={"abc": {"full_name": f"Name {i}"}}
        )
    assert list(hub._pending_meta) == ["s2", "s3", "s4", "s5", "s6"]  # the oldest was dropped

    handle(hub, session="s1", profile={"Name": TRUCK})
    assert hub.vehicles[TRUCK_VID].sensors == {}
    handle(hub, session="s6", profile={"Name": VAN})
    assert hub.vehicles[VAN_VID].sensors["abc"]["full_name"] == "Name 6"


# --- 5. merging sensor metadata ------------------------------------------------


def test_merge_never_overwrites_with_empty_values_and_adds_new_keys(hub):
    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]
    hub._merge_meta(vehicle, {"5": {"full_name": "Coolant", "user_unit": "C"}})
    hub._merge_meta(
        vehicle, {"5": {"full_name": "", "short_name": "ECT"}, "d": {"full_name": "Speed"}}
    )
    assert vehicle.sensors["5"]["full_name"] == "Coolant"  # empty value did not overwrite
    assert vehicle.sensors["5"]["user_unit"] == "C"
    assert vehicle.sensors["5"]["short_name"] == "ECT"  # new key added
    assert vehicle.sensors["d"]["full_name"] == "Speed"


def test_merge_replaces_outdated_names_with_real_values(hub):
    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]
    hub._merge_meta(vehicle, {"5": {"full_name": "old name"}})
    hub._merge_meta(vehicle, {"5": {"full_name": "Engine Coolant Temperature"}})
    assert vehicle.sensors["5"]["full_name"] == "Engine Coolant Temperature"


# --- 6. a sensor is announced once it has a value and a name -------------------


def test_known_pid_is_announced_once_when_it_gets_a_value(hub):
    handle(hub, profile={"Name": TRUCK})
    signal = SIGNAL_NEW_SENSORS.format(TRUCK_VID)

    handle(hub, values={"5": 90.0})  # "5" is in KNOWN_PIDS: value alone is enough
    assert ha_stubs.sent(signal) == [(["5"],)]

    handle(hub, values={"5": 91.0})  # value change: still announced only once
    assert ha_stubs.sent(signal) == [(["5"],)]


def test_unknown_pid_is_announced_when_its_name_arrives(hub):
    handle(hub, profile={"Name": TRUCK})
    signal = SIGNAL_NEW_SENSORS.format(TRUCK_VID)

    handle(hub, values={"abc": 1.0})  # value without name: no entity yet
    assert ha_stubs.sent(signal) == []

    handle(hub, meta={"abc": {"full_name": "Custom sensor"}})  # now it has both
    assert ha_stubs.sent(signal) == [(["abc"],)]

    handle(hub, values={"abc": 2.0}, meta={"abc": {"full_name": "Custom sensor renamed"}})
    assert len(ha_stubs.sent(signal)) == 1  # never announced twice


def test_name_without_value_is_not_announced(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, meta={"abc": {"full_name": "Custom sensor"}})
    assert ha_stubs.sent(SIGNAL_NEW_SENSORS.format(TRUCK_VID)) == []


def test_gps_pid_announced_like_any_other(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"ff1001": 55.0})  # "ff1001" is in KNOWN_PIDS
    assert ha_stubs.sent(SIGNAL_NEW_SENSORS.format(TRUCK_VID)) == [(["ff1001"],)]


# --- 7. last_obd_change only moves on changed OBD values -----------------------


def test_last_obd_change_ignores_gps_and_unchanged_values(hub):
    handle(hub, profile={"Name": TRUCK}, values={"5": 90.0})
    vehicle = hub.vehicles[TRUCK_VID]
    obd_time = vehicle.last_obd_change
    assert obd_time is not None

    handle(hub, values={"ff1001": 50.0, "ff1005": 9.99999})  # GPS/phone values: ignored
    assert vehicle.last_obd_change == obd_time
    handle(hub, values={"5": 90.0})  # Torque keeps resending the last OBD values: ignored
    assert vehicle.last_obd_change == obd_time

    handle(hub, values={"5": 91.0})  # a real OBD change: the trip clock moves
    assert vehicle.last_obd_change > obd_time
    assert vehicle.last_upload == ha_stubs.clock.last


# --- 8. trip notices ------------------------------------------------------------


def test_trip_notices_are_classified_and_cleared_by_the_next_upload(hub):
    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]

    handle(hub, notice="Trip started at 8:15 AM")
    assert vehicle.last_notice == (TRIP_STARTED, "Trip started at 8:15 AM")
    handle(hub, notice="trip resumed after refueling")
    assert vehicle.last_notice == (TRIP_RESUMED, "trip resumed after refueling")
    handle(hub, notice="Check engine light on")
    assert vehicle.last_notice == (TRIP_NOTICE, "Check engine light on")

    handle(hub, values={"5": 92.0})
    assert vehicle.last_notice is None


# --- 9. session bookkeeping is capped -------------------------------------------


def test_sessions_are_capped_at_max_sessions(hub):
    for i in range(MAX_SESSIONS + 1):
        handle(hub, session=f"s{i}", profile={"Name": TRUCK})
    assert len(hub._sessions) == MAX_SESSIONS
    assert "s0" not in hub._sessions  # the oldest was dropped
    assert hub._sessions[f"s{MAX_SESSIONS}"] == TRUCK_VID


# --- every routed upload ends with an update signal for its vehicle -------------


def test_routed_upload_dispatches_one_update_signal(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"5": 90.0})
    signal = SIGNAL_UPDATE.format(TRUCK_VID)
    assert ha_stubs.sent(signal) == [(), ()]  # one dispatch per routed upload, no payload


def test_uploads_schedule_a_debounced_save(hub):
    handle(hub, profile={"Name": TRUCK})
    assert any(store is hub._store for store, _data in hub._store.delayed)

    ha_stubs.FakeStore.flush_delayed()  # the debounced timer fires
    hub2 = TorqueHub(ha_stubs.FakeHomeAssistant(), ha_stubs.FakeConfigEntry())
    asyncio.run(hub2.async_load())
    assert set(hub2.vehicles) == {TRUCK_VID}


# --- 10. store round trip: what the Store keeps survives a restart ---------------


def test_round_trip_keeps_name_phone_profile_sensors_correction_and_session(hub):
    handle(
        hub,
        session="trip1",
        profile={"Name": TRUCK, "FuelType": "Petrol"},
        meta={"abc": {"full_name": "Custom sensor", "user_unit": "kPa"}},
        values={"abc": 111.0},
    )
    hub.async_set_odometer_correction(hub.vehicles[TRUCK_VID], 12.5)

    hub2 = restart(hub)
    vehicle = hub2.vehicles[TRUCK_VID]
    assert vehicle.name == TRUCK
    assert vehicle.phone_id == PHONE1
    assert vehicle.profile == {"Name": TRUCK, "FuelType": "Petrol"}
    assert vehicle.sensors["abc"]["full_name"] == "Custom sensor"
    assert vehicle.sensors["abc"]["created"] is True
    assert vehicle.odometer_correction == 12.5

    # the session survived too: a profile-less value upload is still routed through it
    assert handle(hub2, session="trip1", values={"abc": 112.0})
    assert hub2.vehicles[TRUCK_VID].values["abc"] == 112.0


def test_runtime_values_and_trip_clocks_are_not_persisted(hub):
    handle(hub, session="trip1", profile={"Name": TRUCK}, values={"5": 90.0})
    assert hub.vehicles[TRUCK_VID].last_upload is not None
    assert hub.vehicles[TRUCK_VID].last_obd_change is not None

    hub2 = restart(hub)
    vehicle = hub2.vehicles[TRUCK_VID]
    # the vehicle and its created sensor entries survive…
    assert vehicle.name == TRUCK
    assert vehicle.sensors["5"]["created"] is True
    # …but values and timestamps are runtime state: empty again until the next upload
    assert vehicle.values == {}
    assert vehicle.last_upload is None
    assert vehicle.last_obd_change is None


def test_session_without_a_profile_upload_is_never_stored(hub):
    # meta and values arrive on a session whose profile request never shows up
    handle(hub, session="orphan", meta={"abc": {"full_name": "Custom sensor"}})
    assert handle(hub, session="orphan", values={"abc": 1.0}) is True  # dropped, not filtered

    hub2 = restart(hub)
    assert hub2.vehicles == {}
    assert "orphan" not in hub2._sessions


# --- 10. trip summary (trip_ended event) ---------------------------------------


def test_trip_starts_with_the_first_obd_change_not_with_gps(hub):
    handle(hub, profile={"Name": TRUCK, "Odometer": "1000"})
    vehicle = hub.vehicles[TRUCK_VID]
    handle(hub, values={"ff1001": 30.0, "ff1204": 0.0})  # GPS only: no trip yet
    assert vehicle.trip is None
    handle(hub, values={"5": 80.0, "ff1204": 0.1})
    assert vehicle.trip is not None
    assert vehicle.trip.start_odometer == 1000.0


def test_trip_summary_uses_the_trips_own_counter_differences(hub):
    handle(hub, profile={"Name": TRUCK, "Odometer": "1000"})
    vehicle = hub.vehicles[TRUCK_VID]
    # The app's trip counters already stand at a resumed trip's values.
    handle(hub, values={"5": 80.0, "d": 0.0, "ff1204": 12.0, "ff1271": 1.0, "ff125c": 2.0})
    handle(hub, values={"5": 85.0, "d": 96.0, "ff1001": 99.0, "ff1204": 20.0})
    handle(hub, values={"5": 86.0, "d": 40.0, "ff1204": 32.0, "ff1271": 2.6, "ff125c": 5.2})

    summary = hub.async_end_trip(vehicle)
    assert summary["distance_km"] == 20.0
    assert summary["fuel_used_l"] == 1.6
    assert summary["fuel_l_per_100km"] == 8.0
    assert summary["fuel_cost"] == 3.2
    assert summary["max_speed_kmh"] == 99  # GPS speed counts too
    assert summary["start_odometer_km"] == 1000.0
    assert summary["end_odometer_km"] == 1020.0
    assert summary["duration_minutes"] > 0
    assert summary["average_speed_kmh"] == round(20.0 / summary["duration_minutes"] * 60, 1)
    assert vehicle.trip is None  # closed


def test_next_trip_after_a_stop_counts_only_its_own_part(hub):
    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]
    handle(hub, values={"5": 80.0, "ff1204": 0.0})
    handle(hub, values={"5": 81.0, "ff1204": 15.0})
    assert hub.async_end_trip(vehicle)["distance_km"] == 15.0
    # Refuelling stop, then "Trip resumed": the app keeps counting from 15 km.
    handle(hub, values={"5": 70.0, "ff1204": 15.0}, notice="Trip resumed after 5 minutes")
    handle(hub, values={"5": 71.0, "ff1204": 22.5})
    assert hub.async_end_trip(vehicle)["distance_km"] == 7.5


def test_counter_reset_during_a_trip_counts_from_the_reset(hub):
    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]
    handle(hub, values={"5": 80.0, "ff1204": 40.0})
    handle(hub, values={"5": 81.0, "ff1204": 3.0})  # app started a new trip of its own
    assert hub.async_end_trip(vehicle)["distance_km"] == 3.0


@pytest.mark.parametrize(
    ("counter", "distance"),
    [
        ((40.0, 41.5, 45.0), 5.0),  # normal trip
        ((40.0, 3.0, 4.0, 45.0), 45.0),  # reset, then past the trip's first value again
        ((2.0, 12.0, 0.0, 0.5, 5.0), 15.0),  # new app trip after a short stop: both legs count
        ((40.0, 39.5, 45.0), 5.0),  # a late upload right after the first one is no reset
        ((40.0, 45.0, 0.0, 46.0), 6.0),  # nor is a single zero
        ((40.0, 45.0, 44.9, 46.0), 6.0),  # a late upload with a slightly older value is no reset
    ],
)
def test_trip_distance_with_resets_and_late_uploads(hub, counter, distance):
    handle(hub, profile={"Name": TRUCK})
    for number, value in enumerate(counter):
        handle(hub, values={"5": 80.0 + number, "ff1204": value})
    assert hub.async_end_trip(hub.vehicles[TRUCK_VID])["distance_km"] == distance


def test_trip_without_counters_or_profile_odometer_reports_none(hub):
    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]
    handle(hub, values={"5": 80.0})
    handle(hub, values={"5": 81.0})
    summary = hub.async_end_trip(vehicle)
    assert summary["distance_km"] is None
    assert summary["fuel_l_per_100km"] is None
    assert summary["average_speed_kmh"] is None
    assert summary["end_odometer_km"] is None
    assert hub.async_end_trip(vehicle) is None  # nothing left to end


def test_odometer_correction_is_part_of_the_trip_odometer(hub):
    handle(hub, profile={"Name": TRUCK, "Odometer": "1000"})
    vehicle = hub.vehicles[TRUCK_VID]
    hub.async_set_odometer_correction(vehicle, 250.0)
    handle(hub, values={"5": 80.0, "ff1204": 0.0})
    handle(hub, values={"5": 81.0, "ff1204": 4.0})
    summary = hub.async_end_trip(vehicle)
    assert (summary["start_odometer_km"], summary["end_odometer_km"]) == (1250.0, 1254.0)


def test_odometer_reading_sets_the_correction_and_counts_on(hub):
    handle(hub, profile={"Name": TRUCK, "Odometer": "10000"})
    vehicle = hub.vehicles[TRUCK_VID]
    hub.async_set_odometer_reading(vehicle, 150000)
    assert vehicle.odometer_correction == 150000 - 10000
    assert vehicle.odometer == 150000
    # Torque counts on: its next profile upload moves the dashboard value by the same distance.
    handle(hub, session="s2", profile={"Name": TRUCK, "Odometer": "10050"})
    assert vehicle.odometer == 150050


def test_odometer_reading_replaces_an_earlier_correction(hub):
    handle(hub, profile={"Name": TRUCK, "Odometer": "1000"})
    vehicle = hub.vehicles[TRUCK_VID]
    hub.async_set_odometer_correction(vehicle, 99999.0)
    hub.async_set_odometer_reading(vehicle, 1500)
    assert (vehicle.odometer_correction, vehicle.odometer) == (500.0, 1500.0)


def test_odometer_reading_does_not_repeat_the_last_trip_notice(hub):
    handle(hub, profile={"Name": TRUCK, "Odometer": "1000"}, notice="Trip started")
    vehicle = hub.vehicles[TRUCK_VID]
    assert vehicle.last_notice == (TRIP_STARTED, "Trip started")
    # The update signal makes the Trip entity fire whatever notice is still there.
    hub.async_set_odometer_reading(vehicle, 1500)
    assert vehicle.last_notice is None


def test_odometer_reading_without_a_torque_odometer_is_refused(hub):
    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]
    with pytest.raises(ValueError):
        hub.async_set_odometer_reading(vehicle, 1500)
    assert vehicle.odometer_correction == 0.0


def test_open_trip_is_not_persisted(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"5": 80.0})
    assert restart(hub).vehicles[TRUCK_VID].trip is None


# --- the hub ends trips itself, whether or not the Trip entity listens ---------


def trip_ends(vehicle_id=TRUCK_VID):
    """Summaries the hub sent for one vehicle's ended trips."""
    return [summary for (summary,) in ha_stubs.sent(SIGNAL_TRIP_ENDED.format(vehicle_id))]


def test_trip_ends_after_the_timeout_even_with_nothing_listening(hub):
    # Nothing is connected to the hub's signals here, as with a disabled Trip event entity.
    handle(hub, profile={"Name": TRUCK, "Odometer": "1000"})
    vehicle = hub.vehicles[TRUCK_VID]
    handle(hub, values={"5": 80.0, "ff1204": 10.0})
    handle(hub, values={"5": 81.0, "ff1204": 14.5})
    [timer] = ha_stubs.timers.pending()
    assert timer.delay == TRIP_TIMEOUT + 1

    ha_stubs.timers.fire()  # no OBD change since: the trip is over
    assert vehicle.trip is None
    [summary] = trip_ends()
    assert summary["distance_km"] == 4.5
    assert (summary["start_odometer_km"], summary["end_odometer_km"]) == (1000.0, 1004.5)
    assert summary["ended"] == vehicle.last_obd_change.isoformat()
    assert ha_stubs.timers.pending() == []

    # The next OBD change starts the next trip, with its own check.
    handle(hub, values={"5": 82.0, "ff1204": 14.5})
    assert vehicle.trip is not None
    assert len(ha_stubs.timers.pending()) == 1


def test_no_check_without_an_open_trip(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"ff1001": 30.0})  # GPS only: no trip starts
    assert ha_stubs.timers.pending() == []


def test_only_an_obd_change_restarts_the_trip_end(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"5": 80.0})
    [first] = ha_stubs.timers.pending()
    handle(hub, values={"5": 80.0, "ff1001": 30.0})  # frozen OBD value, moving phone
    assert ha_stubs.timers.pending() == [first]
    handle(hub, values={"5": 81.0})
    [second] = ha_stubs.timers.pending()
    assert first.cancelled
    assert second.delay == TRIP_TIMEOUT + 1


def test_filtered_upload_leaves_the_check_alone(hub):
    hub.entry.options[CONF_EMAIL] = "fleet@example.com"
    handle(hub, profile={"Name": TRUCK}, email="fleet@example.com")
    handle(hub, values={"5": 80.0}, email="fleet@example.com")
    [timer] = ha_stubs.timers.pending()
    assert not handle(hub, values={"5": 81.0}, email="other@example.com")
    assert ha_stubs.timers.pending() == [timer]


def test_active_timeout_longer_than_the_trip_timeout_wins(hub):
    hub.entry.options[CONF_DRIVING_TIMEOUT] = 3600
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"5": 80.0})
    [timer] = ha_stubs.timers.pending()
    assert timer.delay == 3601


def test_single_obd_change_is_not_reported_as_a_trip(hub):
    # First upload of a parked car after a Home Assistant restart, then the same values again.
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"5": 80.0, "ff1204": 10.0})
    handle(hub, values={"5": 80.0, "ff1204": 10.0})
    ha_stubs.timers.fire()
    assert hub.vehicles[TRUCK_VID].trip is None
    assert trip_ends() == []


def test_each_vehicle_has_its_own_check(hub):
    handle(hub, session="s1", profile={"Name": TRUCK})
    handle(hub, session="s2", profile={"Name": VAN})
    handle(hub, session="s1", values={"5": 80.0})
    handle(hub, session="s2", values={"5": 70.0})
    handle(hub, session="s1", values={"5": 81.0})
    handle(hub, session="s2", values={"5": 71.0})
    assert len(ha_stubs.timers.pending()) == 2
    ha_stubs.timers.fire()
    assert len(trip_ends(TRUCK_VID)) == len(trip_ends(VAN_VID)) == 1


def test_cancelling_the_checks_on_unload_ends_no_trip(hub):
    handle(hub, session="s1", profile={"Name": TRUCK})
    handle(hub, session="s2", profile={"Name": VAN})
    handle(hub, session="s1", values={"5": 80.0})
    handle(hub, session="s2", values={"5": 70.0})
    timers = ha_stubs.timers.pending()

    hub.async_cancel_trip_timers()
    assert all(timer.cancelled for timer in timers)
    ha_stubs.timers.fire()
    assert trip_ends(TRUCK_VID) == trip_ends(VAN_VID) == []
    # The open trips are runtime state: a reloaded hub starts without them, as before.
    assert restart(hub).vehicles[TRUCK_VID].trip is None


def test_deleting_a_vehicle_cancels_its_check(hub):
    handle(hub, profile={"Name": TRUCK})
    handle(hub, values={"5": 80.0})
    [timer] = ha_stubs.timers.pending()
    hub.async_remove_device({(DOMAIN, TRUCK_VID)})
    assert timer.cancelled
    assert hub._trip_timers == {}


# --- removing a vehicle device and the config entry ---------------------------


def test_removing_a_vehicle_device_forgets_the_vehicle_and_its_sessions(hub):
    handle(hub, session="s2", profile={"Name": VAN})
    handle(hub, session="s1", profile={"Name": TRUCK})  # the phone's last vehicle

    assert hub.async_remove_device({(DOMAIN, TRUCK_VID)}) is True
    assert set(hub.vehicles) == {VAN_VID}

    # neither the truck's session nor "last vehicle of this phone" leads anywhere any more
    assert handle(hub, session="s1", values={"5": 90.0}) is True  # accepted, dropped
    assert hub.vehicles[VAN_VID].values == {}
    # and the removal is saved
    assert set(restart(hub).vehicles) == {VAN_VID}


def test_removed_vehicle_comes_back_with_its_next_profile_upload(hub):
    handle(hub, profile={"Name": TRUCK}, meta={"abc": {"full_name": "Custom sensor"}})
    hub.async_set_odometer_correction(hub.vehicles[TRUCK_VID], 12.5)
    hub.async_remove_device({(DOMAIN, TRUCK_VID)})
    ha_stubs.reset_dispatcher()

    handle(hub, profile={"Name": TRUCK})
    vehicle = hub.vehicles[TRUCK_VID]
    assert ha_stubs.sent(SIGNAL_NEW_VEHICLE) == [("test", TRUCK_VID)]
    # a fresh start: no old sensor metadata, no old correction
    assert vehicle.sensors == {}
    assert vehicle.odometer_correction == 0.0


def test_stale_vehicle_device_without_a_stored_vehicle_can_be_removed(hub):
    assert hub.async_remove_device({(DOMAIN, "gone_vehicle")}) is True


def test_device_without_our_identifier_is_not_removed(hub):
    handle(hub, profile={"Name": TRUCK})
    assert hub.async_remove_device({("other_domain", TRUCK_VID)}) is False
    assert set(hub.vehicles) == {TRUCK_VID}


def test_removing_the_entry_deletes_its_stored_vehicles(hub):
    handle(hub, profile={"Name": TRUCK})
    asyncio.run(hub.async_flush())
    other = TorqueHub(ha_stubs.FakeHomeAssistant(), ha_stubs.FakeConfigEntry(entry_id="other"))
    handle(other, profile={"Name": VAN})
    asyncio.run(other.async_flush())

    asyncio.run(async_remove_store(hub.hass, hub.entry))

    fresh = TorqueHub(ha_stubs.FakeHomeAssistant(), ha_stubs.FakeConfigEntry())
    asyncio.run(fresh.async_load())
    assert fresh.vehicles == {}
    # another entry's file is left alone
    kept = TorqueHub(ha_stubs.FakeHomeAssistant(), ha_stubs.FakeConfigEntry(entry_id="other"))
    asyncio.run(kept.async_load())
    assert set(kept.vehicles) == {VAN_VID}
