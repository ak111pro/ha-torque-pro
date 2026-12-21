"""Keeps vehicles, their sensor metadata and the latest values for one config entry."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DRIVING_TIMEOUT,
    CONF_EMAIL,
    DEFAULT_DRIVING_TIMEOUT,
    DOMAIN,
    SAVE_DELAY,
    SIGNAL_NEW_SENSORS,
    SIGNAL_NEW_VEHICLE,
    SIGNAL_TRIP_ENDED,
    SIGNAL_UPDATE,
    STORAGE_VERSION,
    TRIP_NOTICE,
    TRIP_RESUMED,
    TRIP_STARTED,
    TRIP_TIMEOUT,
)
from .pids import KNOWN_PIDS
from .protocol import Upload

_LOGGER = logging.getLogger(__name__)
MAX_SESSIONS = 50


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "vehicle"


# Torque's own trip counters keep counting across a short stop ("Trip resumed"), so a trip's
# figures are the difference between its first and last value.
TRIP_DISTANCE = "ff1204"  # km
TRIP_FUEL = "ff1271"  # L
TRIP_COST = "ff125c"  # currency of the app
TRIP_COUNTERS = (TRIP_DISTANCE, TRIP_FUEL, TRIP_COST)
SPEED_PIDS = ("d", "ff1001")  # OBD speed, GPS speed (km/h)


@dataclass(slots=True)
class Trip:
    """What happened since the car became active (runtime only, not persisted)."""

    started: datetime
    first: dict[str, float] = field(default_factory=dict)
    last: dict[str, float] = field(default_factory=dict)
    top: dict[str, float] = field(default_factory=dict)  # highest value since the last reset
    done: dict[str, float] = field(default_factory=dict)  # counted before the last reset
    max_speed: float | None = None
    start_odometer: float | None = None

    def add(self, values: dict[str, float]) -> None:
        for pid in TRIP_COUNTERS:
            if pid in values:
                self.first.setdefault(pid, values[pid])
                # Two uploads in a row far below the highest value: the app reset the counter
                # mid-trip. Keep what was counted and go on from zero. A single low value can be
                # a late upload.
                top = self.top.setdefault(pid, values[pid])
                if max(values[pid], self.last.get(pid, top)) < top / 2:
                    self.done[pid] = self.done.get(pid, 0.0) + top - self.first[pid]
                    self.first[pid] = 0.0
                    self.top[pid] = values[pid]
                self.top[pid] = max(self.top[pid], values[pid])
                self.last[pid] = values[pid]
        for pid in SPEED_PIDS:
            if pid in values and (self.max_speed is None or values[pid] > self.max_speed):
                self.max_speed = values[pid]

    def delta(self, pid: str) -> float | None:
        if pid not in self.last:
            return None
        first, last = self.first[pid], self.last[pid]
        return self.done.get(pid, 0.0) + (last - first if last >= first else last)


@dataclass(slots=True)
class Vehicle:
    """One vehicle profile on one phone."""

    vehicle_id: str
    name: str
    phone_id: str
    profile: dict[str, str] = field(default_factory=dict)
    # pid -> {"full_name", "short_name", "user_unit", "default_unit"}
    sensors: dict[str, dict[str, str]] = field(default_factory=dict)
    values: dict[str, float] = field(default_factory=dict)
    last_upload: datetime | None = None
    # Last upload in which an OBD value (not GPS/phone, "ff…") changed. Torque keeps sending the
    # last OBD values after the ignition is off, so arriving uploads alone do not mean driving.
    last_obd_change: datetime | None = None
    last_notice: tuple[str, str] | None = None  # (event type, message)
    # Kilometres added to Torque's own odometer so it matches the car's dashboard (0 = none).
    odometer_correction: float = 0.0
    trip: Trip | None = None

    @property
    def odometer(self) -> float | None:
        """Torque's odometer from the profile plus the correction, or None."""
        try:
            return float(self.profile["Odometer"]) + self.odometer_correction
        except (KeyError, TypeError, ValueError):
            return None

    def as_store(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "phone_id": self.phone_id,
            "profile": self.profile,
            "sensors": self.sensors,
            "odometer_correction": self.odometer_correction,
        }


def _entry_store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")


async def async_remove_store(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the entry's stored vehicles (the config entry itself is being deleted)."""
    await _entry_store(hass, entry).async_remove()


class TorqueHub:
    """Routes uploads to vehicles, ends their trips and tells the platforms what changed."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.vehicles: dict[str, Vehicle] = {}
        self._sessions: dict[str, str] = {}  # session -> vehicle id
        self._last_vehicle_of_phone: dict[str, str] = {}
        # Metadata that arrived before the profile request of its session (order varies).
        self._pending_meta: dict[str, dict[str, dict[str, str]]] = {}
        self._store = _entry_store(hass, entry)
        # vehicle id -> cancels the pending trip end of that vehicle's open trip
        self._trip_timers: dict[str, Callable[[], None]] = {}

    @property
    def email_filter(self) -> str | None:
        if CONF_EMAIL in self.entry.options:
            return self.entry.options[CONF_EMAIL].strip() or None
        return (self.entry.data.get(CONF_EMAIL) or "").strip() or None

    @property
    def driving_timeout(self) -> timedelta:
        """How long without a changed OBD value before the car counts as no longer active."""
        seconds = self.entry.options.get(CONF_DRIVING_TIMEOUT, DEFAULT_DRIVING_TIMEOUT)
        return timedelta(seconds=seconds)

    async def async_load(self) -> None:
        stored = await self._store.async_load() or {}
        for vehicle_id, data in stored.get("vehicles", {}).items():
            self.vehicles[vehicle_id] = Vehicle(
                vehicle_id=vehicle_id,
                name=data["name"],
                phone_id=data["phone_id"],
                profile=data.get("profile", {}),
                sensors=data.get("sensors", {}),
                odometer_correction=float(data.get("odometer_correction") or 0.0),
            )
        self._sessions = stored.get("sessions", {})
        self._last_vehicle_of_phone = stored.get("last_vehicle_of_phone", {})

    def _data(self) -> dict[str, Any]:
        return {
            "vehicles": {vid: v.as_store() for vid, v in self.vehicles.items()},
            "sessions": self._sessions,
            "last_vehicle_of_phone": self._last_vehicle_of_phone,
        }

    @callback
    def _schedule_save(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)

    @callback
    def async_set_odometer_correction(self, vehicle: Vehicle, kilometres: float) -> None:
        """Store a new correction and let the odometer show it right away."""
        vehicle.odometer_correction = kilometres
        vehicle.last_notice = None  # already reported; this update is not an upload
        self._schedule_save()
        async_dispatcher_send(self.hass, SIGNAL_UPDATE.format(vehicle.vehicle_id))

    @callback
    def async_set_odometer_reading(self, vehicle: Vehicle, kilometres: float) -> None:
        """Make the odometer show the dashboard reading; Torque keeps counting from there.

        Raises ValueError when Torque has not sent its own odometer yet (nothing to count from).
        """
        try:
            torque = float(vehicle.profile["Odometer"])
        except (KeyError, TypeError, ValueError) as err:
            raise ValueError("Torque has not sent an odometer for this vehicle yet") from err
        self.async_set_odometer_correction(vehicle, kilometres - torque)

    @callback
    def async_remove_vehicle(self, vehicle_id: str) -> None:
        """Forget a vehicle and its sessions. Its next profile upload adds it again."""
        self._cancel_trip_timer(vehicle_id)
        self.vehicles.pop(vehicle_id, None)
        self._sessions = {s: v for s, v in self._sessions.items() if v != vehicle_id}
        self._last_vehicle_of_phone = {
            phone: v for phone, v in self._last_vehicle_of_phone.items() if v != vehicle_id
        }
        self._schedule_save()

    @callback
    def async_remove_device(self, identifiers: set[tuple[str, str]]) -> bool:
        """Whether a device may be deleted from the UI; forgets the vehicle if so.

        Every device of this integration is a vehicle, so any device with our identifier may go.
        """
        vehicle_ids = [vehicle_id for domain, vehicle_id in identifiers if domain == DOMAIN]
        for vehicle_id in vehicle_ids:
            self.async_remove_vehicle(vehicle_id)
        return bool(vehicle_ids)

    async def async_flush(self) -> None:
        """Write pending changes now (on unload/reload, so a reload never loads stale data)."""
        await self._store.async_save(self._data())

    # ------------------------------------------------------------------ routing

    @callback
    def _vehicle_for(self, upload: Upload) -> Vehicle | None:
        phone = upload.phone_id or "unknown"
        if upload.profile_name:
            vehicle_id = f"{phone[:12]}_{_slug(upload.profile_name)}"
            vehicle = self.vehicles.get(vehicle_id)
            if vehicle is None:
                # With its profile: the new entities build the device's model from it at once.
                vehicle = Vehicle(
                    vehicle_id=vehicle_id,
                    name=upload.profile_name,
                    phone_id=phone,
                    profile=dict(upload.profile),
                )
                self.vehicles[vehicle_id] = vehicle
                async_dispatcher_send(
                    self.hass, SIGNAL_NEW_VEHICLE, self.entry.entry_id, vehicle_id
                )
            vehicle.profile = dict(upload.profile)
            if upload.session:
                self._sessions[upload.session] = vehicle_id
                while len(self._sessions) > MAX_SESSIONS:
                    self._sessions.pop(next(iter(self._sessions)))
            self._last_vehicle_of_phone[phone] = vehicle_id
            self._schedule_save()
            return vehicle
        # Value and metadata requests carry no profile name: use the session, else the
        # vehicle this phone used last (e.g. Home Assistant restarted during a trip).
        vehicle_id = self._sessions.get(upload.session or "") or self._last_vehicle_of_phone.get(
            phone
        )
        return self.vehicles.get(vehicle_id) if vehicle_id else None

    @callback
    def _merge_meta(self, vehicle: Vehicle, meta: dict[str, dict[str, str]]) -> None:
        for pid, values in meta.items():
            current = vehicle.sensors.setdefault(pid, {})
            current.update(
                {key: value for key, value in values.items() if value or key not in current}
            )
        self._schedule_save()

    @callback
    def async_handle_upload(self, upload: Upload) -> bool:
        """Apply one upload. Returns False if it was filtered out."""
        if self.email_filter and (upload.email or "").strip().lower() != self.email_filter.lower():
            _LOGGER.debug("Ignoring upload with a different e-mail address")
            return False

        session_known = bool(upload.session and upload.session in self._sessions)
        vehicle = self._vehicle_for(upload)
        if upload.meta and not upload.profile_name and not session_known and upload.session:
            # Names/units came before this session's profile request: keep them until the
            # profile tells us which vehicle they belong to.
            pending = self._pending_meta.setdefault(upload.session, {})
            for pid, meta in upload.meta.items():
                pending.setdefault(pid, {}).update(meta)
            while len(self._pending_meta) > 5:
                self._pending_meta.pop(next(iter(self._pending_meta)))
            upload.meta = {}
        if vehicle is None:
            _LOGGER.debug("Upload before any vehicle profile was received, values dropped")
            return True

        new_pids: list[str] = []
        if upload.session and upload.session in self._pending_meta and upload.profile_name:
            self._merge_meta(vehicle, self._pending_meta.pop(upload.session))
        if upload.meta:
            self._merge_meta(vehicle, upload.meta)

        if any(
            not pid.startswith("ff") and vehicle.values.get(pid) != value
            for pid, value in upload.values.items()
        ):
            vehicle.last_obd_change = dt_util.utcnow()
            if vehicle.trip is None:
                vehicle.trip = Trip(
                    started=vehicle.last_obd_change, start_odometer=vehicle.odometer
                )
            self._schedule_trip_end(vehicle)
        if vehicle.trip is not None:
            vehicle.trip.add(upload.values)
        vehicle.values.update(upload.values)
        # Create an entity once a PID has a value and a name (from the app or the built-in
        # table). Waiting for the name keeps entity ids stable when values come first.
        for pid in vehicle.values:
            sensor = vehicle.sensors.setdefault(pid, {})
            if not sensor.get("created") and (sensor.get("full_name") or pid in KNOWN_PIDS):
                sensor["created"] = True
                new_pids.append(pid)
        if new_pids:
            self._schedule_save()
            async_dispatcher_send(
                self.hass, SIGNAL_NEW_SENSORS.format(vehicle.vehicle_id), new_pids
            )

        vehicle.last_upload = dt_util.utcnow()
        vehicle.last_notice = None
        if upload.notice:
            message = upload.notice
            if message.lower().startswith("trip started"):
                vehicle.last_notice = (TRIP_STARTED, message)
            elif message.lower().startswith("trip resumed"):
                vehicle.last_notice = (TRIP_RESUMED, message)
            else:
                vehicle.last_notice = (TRIP_NOTICE, message)
        async_dispatcher_send(self.hass, SIGNAL_UPDATE.format(vehicle.vehicle_id))
        return True

    # ------------------------------------------------------------------ trip end

    @callback
    def _schedule_trip_end(self, vehicle: Vehicle) -> None:
        """(Re)start the timer that ends the trip, one timeout after this OBD change.

        Uploads that only repeat the last values do not restart it: the app keeps sending them
        after the ignition is off.
        """
        self._cancel_trip_timer(vehicle.vehicle_id)

        @callback
        def _end(_now: datetime) -> None:
            self._trip_timers.pop(vehicle.vehicle_id, None)
            self._trip_timed_out(vehicle)

        self._trip_timers[vehicle.vehicle_id] = async_call_later(
            self.hass, max(TRIP_TIMEOUT, self.driving_timeout.total_seconds()) + 1, _end
        )

    @callback
    def _trip_timed_out(self, vehicle: Vehicle) -> None:
        """End the trip: no OBD value changed for the timeout. Tell the Trip entity."""
        if self.vehicles.get(vehicle.vehicle_id) is not vehicle:
            return  # the vehicle was deleted meanwhile
        summary = self.async_end_trip(vehicle)
        if summary is not None:
            async_dispatcher_send(self.hass, SIGNAL_TRIP_ENDED.format(vehicle.vehicle_id), summary)

    @callback
    def _cancel_trip_timer(self, vehicle_id: str) -> None:
        if (cancel := self._trip_timers.pop(vehicle_id, None)) is not None:
            cancel()

    @callback
    def async_cancel_trip_timers(self) -> None:
        """Stop all trip-end timers (entry unload). Open trips are runtime only, as before."""
        for vehicle_id in list(self._trip_timers):
            self._cancel_trip_timer(vehicle_id)

    @callback
    def async_end_trip(self, vehicle: Vehicle) -> dict[str, Any] | None:
        """Close the vehicle's trip and return its summary.

        None without a trip, and for a trip with a single OBD change: after a Home Assistant
        restart the first upload of a parked car looks like one.
        """
        trip, vehicle.trip = vehicle.trip, None
        ended = vehicle.last_obd_change
        if trip is None or ended is None or ended == trip.started:
            return None
        minutes = (ended - trip.started).total_seconds() / 60
        distance = trip.delta(TRIP_DISTANCE)
        fuel = trip.delta(TRIP_FUEL)
        cost = trip.delta(TRIP_COST)
        summary: dict[str, Any] = {
            "started": trip.started.isoformat(),
            "ended": ended.isoformat(),
            "duration_minutes": round(minutes, 1),
            "distance_km": None if distance is None else round(distance, 2),
            "fuel_used_l": None if fuel is None else round(fuel, 2),
            "fuel_l_per_100km": (
                round(fuel / distance * 100, 1) if fuel is not None and distance else None
            ),
            "fuel_cost": None if cost is None else round(cost, 2),
            "average_speed_kmh": (
                round(distance / minutes * 60, 1) if distance is not None and minutes > 0 else None
            ),
            "max_speed_kmh": None if trip.max_speed is None else round(trip.max_speed),
            "start_odometer_km": (
                None if trip.start_odometer is None else round(trip.start_odometer, 1)
            ),
            "end_odometer_km": (
                round(trip.start_odometer + distance, 1)
                if trip.start_odometer is not None and distance is not None
                else None
            ),
        }
        return summary
