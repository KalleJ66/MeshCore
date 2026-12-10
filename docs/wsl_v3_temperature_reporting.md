# WSL3 DS18B20 Hourly Reporting

This guide covers the `Heltec_WSL3_ds18b20` sensor build, sending hourly
temperature reports to a LoRa gateway, and identifying the device in a
database.

## What the firmware does

Build the `Heltec_WSL3_ds18b20` PlatformIO environment. Up to three DS18B20
probes share GPIO4. The firmware sends their named readings in one low-priority
text alert to ACL clients allowed to receive low-priority alerts, then enters
ESP32 deep sleep for one hour after the alert queue finishes.
High-temperature and battery warnings use alerts as configured.

For example, after naming two probes, the report is:

```text
DS18B20: greenhouse=23.4 C, water=19.8 C; Battery: 3.91 V
```

If a configured probe is disconnected, it remains in the report as unavailable:

```text
DS18B20: greenhouse=unavailable, water=19.8 C; Battery: 3.91 V
```

The battery voltage is the sensor board's battery reading, formatted in volts
to two decimal places. The gateway collector stores one database record per
probe and the dashboard charts probes separately. For an existing deployment,
update the sensor firmware, Raspberry Pi collector, and Vultr service as
described in the
[application update instructions](../temperature_reporting/README.md#update-an-existing-sensor-deployment).

## Connect the DS18B20 to the WSL3

The `Heltec_WSL3_ds18b20` build configures **GPIO4** as the DS18B20 1-Wire data
pin. Connect the sensor as a powered, three-wire device:

```text
Heltec WSL3 3V3  -------------------- DS18B20 VDD
                     |
                    4.7 kOhm
                     |
Heltec WSL3 GPIO4 ------------------- DS18B20 DQ / DATA

Heltec WSL3 GND  -------------------- DS18B20 GND
```

Install one **4.7 kOhm pull-up resistor** between GPIO4/DQ and 3.3 V. Place it
near the WSL3 end of the cable. The GPIO is 3.3 V logic: power the sensor from
the board's **3V3** pin, never connect the data line to 5 V, and connect sensor
ground to board ground. Do not rely on the firmware's internal pull-up in place
of the external resistor.

Check the markings or datasheet for the specific probe before wiring it. Lead
colors are not standardized. Many waterproof probes use red for VDD, black for
ground, and yellow or white for data, but confirm rather than assuming. For a
bare TO-92 DS18B20, identify the pins from its datasheet and package orientation;
do not infer the pinout from a waterproof probe's wire colors.

### Test the sensor from the serial CLI

Use the sensor board's USB serial connection for these commands. Open its
serial port at **115200 baud**, select a line ending that sends a carriage
return (CR or CRLF), and make sure the sensor firmware is running.

The sensor stays awake for a **60-second CLI window after each boot or
scheduled wake**. If it is already asleep, press and release the board's
**RST/RESET** button (or reconnect its power) to reboot it and open another
CLI window. The serial port can remain visible on the computer while the
sensor is asleep, but commands sent during sleep are not processed. After the
window, the firmware continues its normal hourly report and deep-sleep cycle.
Connect all the probes you want to name, then send:

```text
scan ds18b20
```

`get ds18b20` is an alias for the same scan. The board converts the 1-Wire bus
and prints each detected probe's **ROM ID** and current temperature, for
example:

```text
1-Wire=2; 28FF641D8A1604A3=23.4C; 28FF641D8A1604B7=19.8C
```

To match each physical probe to its ROM ID:

1. Run `scan ds18b20` and note the IDs and temperatures.
2. Hold **one probe at a time** in your hand for several seconds, then scan
   again. Its temperature should rise; the ROM ID beside the rising value is
   that probe's ID. Repeat for each probe and write down the mapping.
3. Give each ID a short, unique name that describes where that probe is
   installed. Use 1-12 letters, digits, `_` or `-` (no spaces). Enter one
   command per probe, using the exact 16-character ROM ID from the scan. Use
   the full ID as printed; its first two characters do not have to be `28`:

   ```text
   set ds18b20 28FF641D8A1604A3 greenhouse
   set ds18b20 28FF641D8A1604B7 water
   ```

4. Check that the associations were saved:

   ```text
   get ds18b20 names
   ```

   The reply lists entries as `ROM=name`, for example:

   ```text
   28FF641D8A1604A3=greenhouse; 28FF641D8A1604B7=water
   ```

The ROM ID is the probe's persistent hardware ID; the name is your label for
that ID. The hourly report uses the assigned name even if the probes' order on
the bus changes. Names are saved on the sensor board and survive reboot.
Unassigned probes are called `probe1`, `probe2` or `probe3` according to their
current bus order, so assign names if you need labels that remain tied to
specific probes. To remove an assignment, send `clear ds18b20 <ROM>`.

Each scan makes a fresh temperature conversion, so allow about a second for
the reply. `No 1-Wire devices found on GPIO4` means no probes were detected. A
probe shown as `ERR` was detected but could not be read reliably.

The firmware supports up to three probes on the same 1-Wire data wire and
shared ground/power. Use one 4.7 kOhm pull-up resistor for the bus, not one per
probe.

### Cable length and routing

There is **no single guaranteed maximum cable length** for a DS18B20 1-Wire
connection. Reliable length depends on cable capacitance and resistance,
pull-up value, topology, connectors, electrical noise, and the timing margin of
the software and board. The sensor's theoretical communication limit is not a
promise that a particular long cable will work with this WSL3 wiring.

For this simple GPIO4 setup, use **5 m (about 16 ft) as a conservative
recommended maximum** for an uncomplicated installation, not as a hard
electrical limit. Longer leads may work, but are not guaranteed; test the
complete cable and installation before relying on them. Runs around 10 m or
more should be treated as a long-line design: use suitable twisted-pair cable,
keep the bus as a single trunk with short stubs rather than a star, place the
pull-up at the board end, and check signal integrity. If readings are
intermittent, shorten the lead or use a properly designed 1-Wire line driver
or remote sensor interface rather than arbitrarily lowering the pull-up value.

For longer runs, a practical starting point is a twisted pair for DATA and
GND, with another conductor or pair for 3V3 and its ground return. Keep the
cable away from switching supplies, motors, relay wiring, and the LoRa antenna
and feed line. Avoid loose breadboard connections and unterminated branches.
Outdoor cable runs need appropriate protection against moisture, ESD, and
surges; do not run an exposed sensor cable into the board without considering
those risks.

Before deploying, test the actual cable at its full installed length. Confirm
that the sensor is detected and returns plausible readings repeatedly, including
while the radio transmits and at the expected battery voltage. A sensor that
works on a short bench cable is not proof that a longer field cable is
reliable.

An alert is acknowledged by the recipient when possible. The low-priority
hourly report makes one attempt per eligible ACL client; if no acknowledgement
arrives, the alert timeout expires and the device still sleeps. Keep the
gateway online during the sensor's wake window.

If no low-priority alert-enabled ACL client exists, the sensor stays awake and
prints a warning over USB serial instead of sleeping. Configure the gateway
before deploying the sensor.

Deep sleep restarts the ESP32, so the sensor's in-memory time-series history
does not persist across hourly cycles. Store reports on the gateway or in the
database if historical data is required.

## Device ID, name, and ACL

These are separate values:

- **Sensor device ID:** the sensor's full public key, printed at boot as
  `Sensor ID`. Use this as the database `device_id`. It persists across
  reboots unless the filesystem is erased or the identity is changed.
- **Sensor name:** an advertised label, set separately from the public key.
- **ACL ID:** the public key of a client or gateway allowed to receive alerts
  from the sensor. ACL entries contain keys and permissions, not names.

Use the full 64-character hexadecimal public key as the database key. Store a
human-readable name separately, for example in a device table mapping
`device_id` to `greenhouse-01`.

## Provision the gateway

1. Change the sensor's admin password before pairing. The WSL3 configuration
   currently uses the example password `password`; replace it with a unique
   value in `variants/heltec_v3/platformio.ini` before deployment.
2. Keep the sensor awake and connect the gateway to the MeshCore network.
   Have the gateway log in to the sensor using the admin password. A successful
   login adds the gateway's public key to the sensor ACL and initially enables
   both alert priorities.
3. Connect to the sensor's USB serial port at **115200 baud**. Send commands
   with a carriage return (CR) or CRLF line ending:

   ```text
   set name greenhouse-01
   get name
   get acl
   ```

   `get acl` prints each active ACL entry as permission bits followed by the
   peer's full public key. Match the gateway's public key, not the sensor's
   `Sensor ID`.
4. Reduce the gateway from admin to read-only while keeping both alert
   priorities enabled:

   ```text
   setperm <gateway-public-key-64-hex> 193
   ```

   `193` (`0xC1`) is read-only permission plus low- and high-priority alert
   permissions. Use `65` (`0x41`) instead if the gateway should receive only
   the low-priority hourly report and not high-priority warnings.
5. Run `get acl` again to verify the gateway's entry. Only keep the intended
   gateway alert-enabled; the firmware sends an alert to **every** ACL client
   that has the corresponding alert permission. Other clients can remain
   read-only without alerts by setting their permission value to `1`.

The admin login grants admin permissions initially. Do not leave the example
password in use, and reduce the gateway's permissions after pairing.

## Receive reports with `simple_secure_chat`

The `simple_secure_chat` example can receive the sensor's hourly text alert and
print it to the gateway's USB serial port. Its output is human-readable, for
example:

```text
(DIRECT) MSG -> from greenhouse-01
   DS18B20: 23.4 C; Battery: 3.91 V
```

To receive reports:

1. Build `simple_secure_chat` for the gateway board, using LoRa settings
   compatible with the sensor.
2. Add the gateway's public key to the sensor ACL as described above. The
   sensor must be awake while pairing. Use permission `65` (`0x41`) for the
   hourly report only, or `193` (`0xC1`) to include high-priority warnings.
3. Ensure the gateway has discovered or added the sensor as a contact. The
   sensor's public key is its `Sensor ID`; having the gateway in the sensor's
   ACL does not by itself add the sensor to the gateway's contact list.
4. Open the gateway's USB serial port at **115200 baud** and leave it powered
   and listening during the sensor's wake window.

The example prints the sender's contact name, not its full public key, and
also writes other console output to serial. For database ingestion, maintain a
name-to-public-key mapping or extend the receive callback to include the
sender's public key; parse the report text rather than treating all serial
output as temperature data.

## Gateway-to-database path

The hourly report is sent over LoRa as a MeshCore text alert. The sensor's USB
serial port is a CLI and does not stream the temperature report to the database
host. The gateway side must receive the alert and forward it to the host over
USB serial (or another interface).

For database ingestion, use the sensor's public key as `device_id`, map that
key to the configured sensor name, parse both temperature and battery voltage
from the alert text, and record a receive timestamp. The
`simple_secure_chat` serial output does not include the sensor's original
report timestamp, so the included application uses the server's receive time.

The repository includes a Raspberry Pi serial collector and a Docker-deployed
Vultr API, PostgreSQL database, and dashboard. See the
[temperature reporting application guide](../temperature_reporting/README.md)
for installation, configuration, and operation.

## Related code

- [DS18B20 sensor, alert, and sleep logic](../examples/simple_sensor/main.cpp)
- [Sensor alert delivery and ACL handling](../examples/simple_sensor/SensorMesh.cpp)
- [`simple_secure_chat` gateway example](../examples/simple_secure_chat/main.cpp)
- [Sensor build configuration](../variants/heltec_v3/platformio.ini)
