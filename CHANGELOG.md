# Changelog

## Unreleased

### Changed

- Requires Home Assistant 2026.12.0 or newer. On an older version, stay on the current release.
- A trip now ends 5 minutes after the last changed OBD value (or after the *Active timeout* if that
  is longer), even while the app keeps uploading the last values of a parked car. Before, `trip_ended`
  waited until the uploads stopped, and then for the *Active timeout* (60 s by default). Shorter stops
  belong to the trip. The *Active* sensor is unchanged.
- A trip in which the OBD values changed only once no longer fires `trip_ended`. After a Home
  Assistant restart, a parked car whose app was still uploading was reported as an empty trip.

### Fixed

- Trip summary: when the app resets its trip counters during a drive, distance, fuel and cost
  are now counted from the reset even if the counter later passes its old value again. Before,
  such a trip was reported far too short.
- Entering an *Odometer reading* (or correction) no longer fires the last trip notice, e.g.
  `trip_started`, a second time.
- A new vehicle's device shows the right model from the start instead of "Vehicle profile".
- The setup dialog no longer offers the old `/api/torque` address while the core `torque`
  platform is loaded and still uses it.

## 0.4.2 – 2026-12-01

### Fixed

- Trips now end even while the *Trip* event entity is disabled. The end of a trip used to be
  detected inside that entity, so with the entity disabled a trip never closed and the following
  drives were added to it. The integration now ends trips itself, with the same *Driving*
  timeout as before; the *Trip* entity only reports the end. With the entity enabled nothing
  changes: `trip_ended` fires at the same moment with the same summary.

## 0.4.1 – 2026-12-01

### Fixed

- *Odometer* statistics no longer jump after a correction. Lowering the *Odometer reading* (or
  the correction) used to look like a meter reset to Home Assistant's long-term statistics,
  which then added the whole reading again. The sensor now uses state class `total`, so the
  statistics follow the reading down and up.

### Added

- Vehicle devices can be deleted in Home Assistant (device page, ⋮ menu, *Delete*), e.g. an old
  or renamed vehicle profile. The integration forgets the vehicle; if the app sends that
  profile again, it comes back as a new device.
- Deleting the integration now also deletes its stored vehicles instead of leaving the file
  behind.

## 0.4.0 – 2026-11-18

### Added

- *Odometer reading* number: type in the reading from the car's dashboard and the odometer
  continues from it. The integration works out the correction itself, so you no longer need to
  set the correction to 0, read the app's odometer and subtract. Refused with a clear message
  while the app has not sent its own odometer yet.

### Changed

- *Odometer correction* is disabled by default for new vehicles; *Odometer reading* sets it.
  Existing installs keep the entity as it is.

## 0.3.1 – 2026-11-02

### Changed

- Torque Pro is now in the HACS default list. The README's install section leads with searching
  for **Torque Pro** in HACS; adding the custom repository stays as a fallback. No code changes.

## 0.3.0 – 2026-11-01

### Added

- *Trip ended* event: the *Trip* event entity now also fires `trip_ended` when the car stops
  being active (no OBD value changed for the *Driving* timeout, the same rule as the *Driving*
  sensor). Its attributes summarise the trip: start and end, duration, distance, fuel used,
  L/100 km, fuel cost, average and top speed, and the odometer at start and end (with your
  correction). Handy for a trip log or a "how was the drive" notification.

### Notes

- The app keeps its trip counters running across a short stop ("Trip resumed"), so each
  summary only counts its own part: a refuelling stop does not add the first leg twice.
- The open trip is kept in memory only. After a Home Assistant restart during a drive, the
  next summary covers the part after the restart.

## 0.2.0 – 2026-10-20

### Added

- *Odometer correction*: a number per vehicle with the kilometres between the app's own
  odometer and the car's dashboard. The *Odometer* sensor adds it (0 leaves it unchanged) and
  shows both parts as attributes. The correction is kept with the vehicle.
- Icons for every known value without a device class, such as `mdi:latitude` and
  `mdi:longitude` for the GPS position, `mdi:gauge` for RPM and `mdi:highway` for the share of
  highway driving.

### Changed

- *Odometer* is no longer a diagnostic entity and has state class `total_increasing`, so it
  has long-term statistics.

### Notes

- The *Trip* event entity only keeps a history if the `event` domain is recorded: a
  `recorder:` configuration with an `include:` list must name `event`.

## 0.1.0 – 2026-10-14

First release. In daily use on a Home Assistant 2026.9.4 installation since 2026-10-14,
replacing the core `torque` integration.

### Added

- UI setup (no YAML), one device per vehicle profile of the app.
- A sensor for every value the app sends, created automatically with the app's name and
  unit, kept with its last value across restarts.
- GPS device tracker, *Last upload* sensor, odometer and tank capacity from the vehicle
  profile.
- *Active* binary sensor with a configurable timeout (option *Active timeout*, 60 s by
  default).
- *Trip* event entity for the app's trip notices (started, resumed, other).
- Optional e-mail filter for the app's "User Email Address".
- The legacy address `/api/torque` is served while the core `torque` platform is not
  configured, so an existing app setup keeps working; entity ids stay those of the core
  integration.
- English and German translations, diagnostics download, brand icon.

### Fixed during the first live run

- *Active* follows changing OBD values instead of arriving uploads: after the ignition is off
  the app keeps uploading the last values unchanged together with GPS data, which kept the
  sensor on.
- *Fuel cost (trip)* is a monetary sensor in Home Assistant's currency (the app only sends
  "cost"), state class `total` with `last_reset` at the start of each trip.
- The device model shows engine size, fuel type and weight from the vehicle profile
  ("3.0 l petrol, 2120 kg") instead of "Vehicle profile (3.0 l)".
