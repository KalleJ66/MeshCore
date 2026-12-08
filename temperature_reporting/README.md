# MeshCore temperature reporting

This project collects DS18B20 text alerts from a MeshCore gateway and forwards
them to a web service. The web service stores readings in PostgreSQL and
provides a temperature dashboard.

## Data flow

```text
WSL3 sensor --LoRa--> simple_secure_chat gateway --USB serial--> Raspberry Pi
  --HTTPS + bearer token--> Vultr API --> PostgreSQL --> dashboard
```

The Raspberry Pi collector recognizes serial output of the form:

```text
(DIRECT) MSG -> from greenhouse-01
   DS18B20: greenhouse=23.4 C, water=19.8 C; Battery: 3.91 V
```

It maps the gateway's contact name to the sensor's full 64-character public
key, stores each report in a local SQLite spool, and forwards queued reports
over HTTPS. Reports remain queued on the Pi until the server accepts them, so
a temporary Internet outage does not discard readings. Each report has an
idempotency ID, so retrying after a lost HTTP response does not create a
duplicate database row. The server timestamps each report when it is received;
`simple_secure_chat` does not print the sensor's original report timestamp.
The application stores each named probe reading separately, alongside battery
voltage, and plots each probe on its own chart. Reports from older sensor
firmware are still accepted as the `DS18B20` probe, with battery voltage left
blank.

## Update an existing sensor deployment

The hourly alert format now includes named probe readings and battery voltage,
for example `DS18B20: greenhouse=23.4 C, water=19.8 C; Battery: 3.91 V`.
Update all three pieces so the collector stores one row per named probe:

1. Rebuild and flash `Heltec_WSL3_ds18b20` to the sensor.
2. Copy the updated `collector.py` to `/opt/meshcore-temperature/collector.py`
   on the Pi, then restart it with
   `sudo systemctl restart meshcore-temperature`.
3. Copy the updated server files to Vultr and run
   `docker compose up -d --build`.

The server adds the `probe_name` column and any missing battery-voltage column
during startup. Existing readings remain intact; older single-probe reports
continue to be accepted as the `DS18B20` probe, including reports without
battery voltage.

## Deploy the web service on Vultr

1. Point a DNS name (for example, `temperatures.example.com`) at the Vultr
   server. Allow inbound TCP ports **80** and **443** in the Vultr firewall.
2. Install Docker Engine and the Docker Compose plugin on the server.
3. Copy the `temperature_reporting/server` directory to the server and enter
   it. Create a private `.env` file:

   ```sh
   cp .env.example .env
   ```

   Set `DOMAIN` to the DNS name and replace both `API_TOKEN` and
   `POSTGRES_PASSWORD` with strong random values. Generate them, for example,
   with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`.
   Keep `.env` private; it contains the database password and ingestion token.
4. Start the stack:

   ```sh
   docker compose up -d --build
   docker compose logs -f
   ```

   Caddy obtains and renews the HTTPS certificate automatically. The web
   dashboard is at `https://<DOMAIN>/`; the ingestion endpoint is
   `https://<DOMAIN>/api/readings`. PostgreSQL is not published to the
   Internet. The dashboard and read-only API are public by default; put them
   behind your site's authentication or restrict access if the readings
   should not be public.

This standalone deployment binds host ports 80 and 443 for Caddy. If another
website already uses those ports, configure its existing HTTPS reverse proxy
to route a subdomain to the `api` container on port 8000 instead of starting
the included Caddy service; do not expose the API directly to the Internet.

### Use an existing host Nginx reverse proxy

For the Vultr host's Nginx installation, use the included
[`temperature.kallej.com.conf`](./server/temperature.kallej.com.conf) as a
starting configuration. It proxies the dedicated `temperature.kallej.com`
hostname to the API on localhost; it does not change the existing `kallej.com`
or Node-RED site.

In `compose.yml`, remove the `caddy` service and its `caddy_data` and
`caddy_config` volumes. Add this to the `api` service so the API is reachable
only from the Vultr host, not directly from the Internet:

```yaml
    ports:
      - "127.0.0.1:8000:8000"
```

Then start the stack and test the local API:

```sh
sudo docker compose up -d --build
curl http://127.0.0.1:8000/api/health
```

After confirming DNS for `temperature.kallej.com` points to this server, copy
the Nginx config into place and reload Nginx:

```sh
sudo install -m 0644 temperature.kallej.com.conf /etc/nginx/conf.d/temperature.kallej.com.conf
sudo nginx -t
sudo systemctl reload nginx
```

The included config initially listens on HTTP so Certbot can add HTTPS for the
new subdomain without disturbing the existing site's certificate:

```sh
sudo certbot --nginx -d temperature.kallej.com
```

Once Certbot succeeds, open `https://temperature.kallej.com/`. The dashboard
and read-only API are public by default; only ingestion requires the API
token.

The API requires `Authorization: Bearer <API_TOKEN>` for report ingestion.
`GET /api/health` checks service/database availability. `GET /api/readings`
returns recent records and `GET /api/devices` lists sensors seen by the
service.

## Install the collector on Raspberry Pi

The Pi needs network access and a USB serial connection to the board running
`simple_secure_chat`. Use the board's USB serial port, not the WSL3 sensor's
USB port. The collector owns the serial port while running, so close any
serial monitor application first.

1. Find the gateway's stable serial device name:

   ```sh
   ls -l /dev/serial/by-id/
   ```

   Prefer a `/dev/serial/by-id/...` path over `/dev/ttyACM0`, which may change
   after a reboot.
2. Install Python and create the collector environment:

   ```sh
   sudo apt update
   sudo apt install -y python3 python3-venv
   sudo useradd --system --create-home --groups dialout meshcore-temperature
   sudo install -d -o meshcore-temperature -g dialout /opt/meshcore-temperature
   sudo install -m 0644 collector.py /opt/meshcore-temperature/collector.py
   sudo python3 -m venv /opt/meshcore-temperature/venv
   sudo /opt/meshcore-temperature/venv/bin/pip install -r requirements.txt
   ```

   Run the `install` commands from the `temperature_reporting/collector`
   directory. The `dialout` group gives the service account access to the
   serial device; log out and back in if testing serial access as your own
   account.
3. Create `/etc/meshcore-temperature.env`, replacing the example values:

   ```ini
   SERIAL_PORT=/dev/serial/by-id/REPLACE_WITH_GATEWAY_DEVICE
   SERIAL_BAUD=115200
   API_URL=https://temperatures.example.com/api/readings
   API_TOKEN=PASTE_THE_SAME_API_TOKEN_AS_ON_VULTR
   SENSOR_DEVICE_MAP=greenhouse-01=PASTE_SENSOR_PUBLIC_KEY
   ```

   Set the sensor name to exactly the contact name shown in the gateway's
   serial output. Map it to the sensor's full 64-character `Sensor ID` public
   key. For multiple sensors, separate `name=public-key` pairs with commas.
   Restrict the file to root:

   ```sh
   sudo chown root:root /etc/meshcore-temperature.env
   sudo chmod 600 /etc/meshcore-temperature.env
   ```

4. Install and start the systemd service:

   ```sh
   sudo install -m 0644 meshcore-temperature.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now meshcore-temperature
   sudo journalctl -u meshcore-temperature -f
   ```

   Run these commands from `temperature_reporting/collector`. The local spool
   is stored under `/var/lib/meshcore-temperature/` and is retained across
   service restarts.

## Local development and tests

Run the collector parser and spool tests from `temperature_reporting/collector`:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest -v
```

The API and dashboard run with Docker Compose as described above. Keep the
Vultr `.env` and Raspberry Pi environment file out of source control.
