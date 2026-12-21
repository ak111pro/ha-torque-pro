# Torque Pro for Home Assistant

[![Validate](https://github.com/ak111pro/ha-torque-pro/actions/workflows/validate.yml/badge.svg)](https://github.com/ak111pro/ha-torque-pro/actions/workflows/validate.yml)
[![Tests](https://github.com/ak111pro/ha-torque-pro/actions/workflows/tests.yml/badge.svg)](https://github.com/ak111pro/ha-torque-pro/actions/workflows/tests.yml)
[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz)

> [!NOTE]
> **AI-generated.** This integration was written by an AI assistant (Claude, by Anthropic) for
> its owner [@ak111pro](https://github.com/ak111pro). It is in daily use on a real Home
> Assistant installation since 2026-10-14, replacing the core `torque` integration. Please
> report problems as issues.

A Home Assistant integration that receives the live data the **Torque Pro** OBD-II app
(Android) uploads to a web server: engine, speed, fuel and battery values, GPS position
and trip notices of your car, as proper Home Assistant entities.

## Why

It replaces the legacy core `torque` integration, which has some long-standing limits:

- its sensors have **no unique ids**, so they cannot be renamed or assigned to areas in the UI
- it is **YAML only**
- its entities **vanish after every restart** until the next trip sends data again

This integration is set up in the UI, gives every vehicle a real device, and keeps the
sensors (and their last values) across restarts.

## Features

- Set up in the UI, no YAML
- One **device per vehicle**, named after the vehicle profile in the Torque app
- **Persistent sensors**: one per value the app sends, created automatically, restored with
  their last value after a restart
- **GPS device tracker** with the phone's position and accuracy
- **Active** binary sensor: on while the car's OBD values change, off after a configurable timeout (Torque keeps sending the last values after the ignition is off, so arriving uploads alone don't count)
- **Trip event** entity for the app's trip notices (started, resumed, other) and a **trip end with a summary** (distance, duration, fuel, speed, odometer)
- **Odometer** and **tank capacity** sensors taken from the vehicle profile; enter the
  **odometer reading** from the car's dashboard once and the odometer counts on from there
- Optional **e-mail filter** (the "User Email Address" set in the app) to ignore foreign uploads
- **Legacy URL alias** `/api/torque` is served when the core `torque` platform is not
  configured, so an existing app setup keeps working unchanged
- **Migration keeps entity ids** `sensor.<vehicle>_<sensor name>` the same as the core
  integration used
- English and German translations, diagnostics download

## Installation

### Marketplace

Search for **Torque Pro** in the Marketplace (formerly HACS), download it and restart Home Assistant.

If it does not show up, add it as a custom repository instead: in the Marketplace open
the three-dot menu, choose **Custom repositories**, add `https://github.com/ak111pro/ha-torque-pro`
with category **Integration**, then download **Torque Pro** and restart.

### Manual

Copy the folder `custom_components/torque_pro` of this repository into the
`custom_components` folder of your Home Assistant configuration and restart Home Assistant.

Requires Home Assistant 2026.12.0 or newer.

## Setup

1. In Home Assistant go to **Settings > Devices & services > Add integration** and search
   for **Torque Pro**. Optionally enter an e-mail filter. The dialog shows the URL to use.
2. Create a **long-lived access token** in your Home Assistant profile
   (profile > Security > Long-lived access tokens).
3. In the Torque Pro app open **Settings > Data Logging & Upload**:
   - **Webserver URL**: `https://<your-home-assistant>/api/torque_pro`
   - Enable **Send https: Bearer Token** and enter the long-lived token.
   - **HTTPS is required** for the bearer token; use a URL that is reachable from your phone
     (your external URL, a VPN or a reverse proxy).
   - Set the upload interval you like (for example a few seconds while driving).
   - Under **Select what to log** pick the values that should be uploaded.
   - Optionally set **User Email Address** to match the integration's e-mail filter.
4. Drive (or just start a trip). The vehicle and its entities appear with the first uploads.

The endpoint requires Home Assistant authentication, uploads without a valid token are
rejected before reaching the integration.

**Options** (integration card > Configure):

| Option | Default | Allowed | Description |
| --- | --- | --- | --- |
| E-mail filter | empty | any address | Only accept uploads whose app e-mail address matches; empty accepts all |
| Active timeout | 60 s | 15 to 3600 s | The Active sensor turns off after this long without a changed OBD value. A value above 300 s also delays the end of a trip |

## Migrating from the core `torque` integration

1. Comment out (or remove) the YAML `platform: torque` entry of the old integration
   under `sensor:`.
2. Restart Home Assistant.
3. Add the **Torque Pro** integration as described above. You do not have to change the
   URL in the app: while the core platform is not configured, the old `/api/torque`
   address is served by this integration too. The bearer token stays the same.
4. Start a trip. The vehicle device and its sensors are created. Entity ids follow the
   pattern `sensor.<vehicle>_<sensor name>`, the same as with the core integration, so
   dashboards and automations keep working. Old orphaned entities of the core integration
   can be removed in the entity list.

If the core platform is still configured, it owns `/api/torque`. In that case point the app
to `/api/torque_pro` instead.

## Entities

Everything belongs to one device per vehicle.

| Entity | Type | Description |
| --- | --- | --- |
| One sensor per reported value (for example *Engine RPM*, *Speed (GPS)*, *Voltage (Control Module)*) | sensor | Name and unit as the app sends them; keeps the last value across restarts. Attributes `pid` and `short_name` |
| Location | device tracker | GPS position and accuracy; ignores the 0/0 the app sends before it has a fix |
| Active | binary sensor (running) | On while OBD values change (engine data, not GPS) |
| Trip | event | Event types `trip_started`, `trip_resumed`, `trip_notice` (attribute `message`) and `trip_ended` (trip summary, see [Events](#events)) |
| Last upload | sensor (diagnostic) | Time of the last upload |
| Odometer | sensor | From the vehicle profile in the app plus the odometer correction, km; attributes `torque_odometer` and `correction` when a correction is set |
| Odometer reading | number (configuration) | Shows the odometer; type in the dashboard reading and the odometer continues from it (the difference to the app's odometer becomes the correction) |
| Odometer correction | number (configuration, disabled by default) | Kilometres added to the app's odometer (dashboard reading minus the app's value); set for you by *Odometer reading*, 0 leaves the app's value unchanged |
| Tank capacity | sensor (diagnostic) | From the vehicle profile in the app, L |

Some sensors get a device class from their unit (temperature, speed, pressure, voltage,
distance, duration, power, battery). *Fuel cost (trip)* is a monetary sensor in Home Assistant's
currency (Torque only sends "cost"), state class `total` with `last_reset` at the start of each
trip.

The device's model shows what the app's vehicle profile tells about the car: engine size, fuel
type and weight, for example "3.0 l petrol, 2120 kg". The app does not send make, model or VIN. Counters that restart with every trip, such as
*Fuel used (trip)*, are `total_increasing` volume sensors. GPS longitude and latitude are
not recorded for long-term statistics.

## Events

The app reports a notice at the start of a trip. The **Trip** event entity fires:

| Event type | When |
| --- | --- |
| `trip_started` | The notice starts with "Trip started" |
| `trip_resumed` | The notice starts with "Trip resumed" |
| `trip_notice` | Any other notice |
| `trip_ended` | No OBD value changed for 5 minutes, or for the *Active timeout* if that is longer. A shorter stop belongs to the trip |

The notice events carry the original text as `message`. `trip_ended` carries the trip summary:

| Attribute | Meaning |
| --- | --- |
| `started`, `ended` | First and last OBD change of the trip (UTC, ISO format) |
| `duration_minutes` | Time between them |
| `distance_km` | Distance of this trip, from the app's *Trip Distance* |
| `fuel_used_l`, `fuel_cost` | From the app's *Fuel used (trip)* and *Fuel cost (trip)* |
| `fuel_l_per_100km` | Fuel used per 100 km of this trip |
| `average_speed_kmh` | Distance / duration (including stops with the engine running) |
| `max_speed_kmh` | Highest OBD or GPS speed seen |
| `start_odometer_km`, `end_odometer_km` | The vehicle's odometer (with your correction) at the start, and start + distance |

The app keeps its trip counters running across a short stop ("Trip resumed"), so the summary
uses the difference between the first and last value of *this* trip; a counter that drops
(the app started a new trip of its own) goes on from zero, and both parts are added up. A value the app did not send
is `null`. The trip is kept in memory only: after a Home Assistant restart during a drive, the
next summary covers the part after the restart. A trip in which the OBD values changed only once
is not reported. Trips end even while the Trip entity is
disabled, so the next drive always starts a trip of its own.

The entity's state is the time of the last event, so trigger on the state and check the event
type in a condition (a trigger on the `event_type` attribute misses a second `trip_started` in a
row, because the attribute does not change). To see past events in the history and logbook,
the `event` domain has to be recorded: a `recorder:` configuration with an `include:` list must
name `event`.

Example automation:

```yaml
automation:
  - alias: Car trip started
    triggers:
      - trigger: state
        entity_id: event.my_car_trip
        not_to: [unavailable, unknown]
    conditions:
      - condition: state
        entity_id: event.my_car_trip
        attribute: event_type
        state: trip_started
    actions:
      - action: notify.notify
        data:
          message: "{{ trigger.to_state.attributes.message }}"
```

(Replace `event.my_car_trip` with the entity id of your vehicle's Trip entity.)

## Limitations

- **Only what Torque uploads.** Fault codes (DTCs) and readiness monitors are not part of
  the web upload, so they are not available.
- Sensor **names and units come from the app**. Values are in the **app's units**: if you
  change a unit in the app, the values change, too. No conversion is done.
- The **trip summary** is only verified with the app set to metric units. After changing a unit
  in the app, reload the integration.
- The app sends sensor **names only at the start of a trip**. Right after installing, before
  the first trip, sensors appear as soon as values with names this integration already knows
  arrive; other values wait for their name and show up after the next trip start.
- A new device is created per phone and vehicle profile name. Renaming a profile in the
  app creates a new vehicle.
- The upload interval, and therefore the freshness of the data, is whatever you set in the app.

## Privacy

Everything stays in your Home Assistant. The integration contacts no external service and
has no telemetry or analytics. The endpoint requires Home Assistant authentication, and the
diagnostics download redacts the e-mail address, phone id and odometer.

## Development

There are two test sets. The parser, PID and hub tests in `tests/` run without Home Assistant
(small stand-ins replace the few Home Assistant names the hub uses):

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

The tests in `tests_ha/` run against a real Home Assistant through
[pytest-homeassistant](https://pypi.org/project/pytest-homeassistant/):
config and options flow, setup and unload, the upload endpoint and the entities it creates, and
deleting a vehicle device. They need Python 3.14 and run in their own pytest process:

```bash
pip install -r requirements_test_ha.txt
pytest tests_ha
```

The tests use synthetic values only and contain no real vehicle or account data.

## Credits

Thank you to everyone whose work made this possible:

- the authors of the **core Home Assistant `torque` integration**, which this one replaces
  and stays entity-id compatible with
- **[JOHLC/Home-Assistant-Torque-OBDII](https://github.com/JOHLC/Home-Assistant-Torque-OBDII)**
- **[econpy/torque](https://github.com/econpy/torque)**
- the **community payload documentation** of the Torque upload protocol, which was used to
  understand the protocol
- the icon symbol comes from [Material Design Icons](https://pictogrammers.com/library/mdi/)
  (`mdi:car-connected`, Apache-2.0)

No code was copied from any of these projects.

## Disclaimer

This project is AI-generated (see the notice at the top). It is not
affiliated with, endorsed by or connected to Torque Pro, Ian Hawkins or the Torque
developers, nor to any vehicle manufacturer. Torque Pro and all vehicle brand names are
trademarks of their respective owners. Use at your own risk.

## License

[MIT](LICENSE)
