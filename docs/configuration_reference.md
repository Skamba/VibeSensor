# Configuration Reference

The keys the YAML runtime configuration accepts. Defaults live in
`apps/server/vibesensor/app/config_defaults.py`, validation in `config_schema.py` beside it.

```bash
vibesensor-config-preflight --dump-defaults                  # the defaults
vibesensor-config-preflight /etc/vibesensor/config.yaml      # check a file
```

The file overrides the defaults, then the result is validated. Only what differs between
deployments, or what the operator owns, is configurable; fixed values are constants beside
the code that uses them. An unknown key is ignored with a warning, so a config written for
another release keeps loading.

Start a Pi config from `apps/server/config.pi.yaml`; `config.dev.yaml` and
`config.docker.yaml` beside it are the development examples.

## `ap`

| Key | Default | Notes |
|-----|---------|-------|
| `ap.ssid` | `VibeSensor` | Hotspot name. Change it before a real deployment. |
| `ap.psk` | `""` | Empty means an open network. Set one for anything but a prototype. |

After changing either one:

1. Restart the Pi.
2. Re-flash every sensor from *Settings → Advanced → ESP Flash*. The flasher writes the
   current name and key into the sensor; a sensor flashed elsewhere only knows the open
   `VibeSensor` network.
3. Print a new [hotspot card](../hardware/README.md#hotspot-card).

The address (`10.4.0.1/24`), channel (`7`), interface (`wlan0`, else a detected device) and
NetworkManager profile name (`VibeSensor-AP`) are fixed in
`apps/server/root-helpers/vibesensor_hotspot.py`.

The hotspot is a captive portal, with no setting: its own DNS sends the phones'
connectivity-probe hosts to `10.4.0.1`, and the server redirects those requests to the UI, so
a phone offers to "sign in" and opens it. Other names, and the Pi's own resolver, are
untouched.

## `server`

| Key | Default | Notes |
|-----|---------|-------|
| `server.host` | `0.0.0.0` | Bind address. |
| `server.port` | `80` | `1`-`65535`. Development configs use `8000`. There is no fallback port: the server exits when it cannot bind. |

### Local mutation safety

The server always applies this; there is no switch. Reads are open. A `POST`, `PUT`, `PATCH`
or `DELETE` from a browser is rejected when:

- its `Origin` or `Referer` names another host than the request's `Host`, or
- it addresses the device by anything other than an IP address, `localhost`, `*.localhost`,
  a `*.local` name or a captive-portal probe host. This stops DNS rebinding, where an
  attacker's page points its own domain at the Pi so that both headers match.

Clients that send neither header, such as `curl`, are allowed. This guards against hostile web
pages; it is not a login. Set `ap.psk` and control who can join the network.

## `udp`

| Key | Default | Notes |
|-----|---------|-------|
| `udp.data_host` | `0.0.0.0` | Bind address for sensor data. |
| `udp.data_port` | `9000` | `1`-`65535`. |
| `udp.control_host` | `0.0.0.0` | Bind address for control and ACK traffic. |
| `udp.control_port` | `9001` | `1`-`65535`. |

## `storage`

| Key | Default | Notes |
|-----|---------|-------|
| `storage.history_db_path` | `data/history.db` | Database of runs and settings. On the Pi `/var/lib/vibesensor/history.db`. |
| `storage.app_log_path` | `app.log` | JSON application log. A relative path is taken from the database's folder. `null` turns file logging off. |

A config with only the old section name `logging` is rejected at start-up, because ignoring it
would open a new, empty database. See "Renamed `logging` config section" in
[operational-runbooks.md](operational-runbooks.md).

Runs are kept however old. Only when the data disk has less than 1 GiB free does start-up
delete the oldest finished runs ([history_db_schema.md](history_db_schema.md)).

## `gps`

| Key | Default | Notes |
|-----|---------|-------|
| `gps.gps_enabled` | `true` | Read GPS speed from gpsd on `127.0.0.1`. Turn it off without GPS hardware. |
| `gps.gpsd_port` | `2947` | Only isolated tests change it (`vibesensor-sim --gps-port`). |

A receiver counts as present only when gpsd lists it. The server asks again every few seconds,
so a receiver plugged in later shows up within about 3 s.

Debian leaves the PL2303 and CP210x USB-serial chips out of gpsd's hot-plug rules;
`apps/server/systemd/61-vibesensor-gps.rules` enables them. The ATOM Lite's FTDI chip stays out,
so gpsd never grabs a sensor being flashed. It would grab a CP210x-based ESP32 board: flash
those from another machine. ESP flash auto-detect skips the chips that rule lists
(`GPSD_USB_IDS`), so it never erases a GPS receiver, but a port you select yourself is
flashed.

## `recording`

| Key | Default | Notes |
|-----|---------|-------|
| `recording.max_duration_s` | `1800` | A recording stops by itself after this long, which keeps post-analysis within the Pi's memory. Only isolated tests shorten it. |
