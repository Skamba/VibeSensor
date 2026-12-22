# Operational Runbooks

What to do when a device misbehaves, and how to update, revert and migrate one. Access
defaults for the prebuilt image (hotspot address, SSH) are in
[infra/pi-image/pi-gen/README.md](../infra/pi-image/pi-gen/README.md).

| Symptom | Go to |
|---|---|
| Something is off; start here | [Quick health checks](#quick-health-checks) |
| No hotspot, or no web page | [Service or hotspot startup failures](#diagnose-service-or-hotspot-startup-failures) |
| The server restarts by itself | [The server restarted by itself](#the-server-restarted-by-itself) |
| Live view frozen or sensors missing | [Stale or missing live updates](#diagnose-stale-or-missing-live-updates) |
| "Frames dropped" | [High dropped frames](#diagnose-high-dropped-frames) |
| No speed | [GPS timeout or missing speed](#diagnose-gps-timeout-or-missing-speed) |
| Run times are wrong or "not verified" | [Wrong Pi clock](#diagnose-a-wrong-pi-clock-or-run-times) |
| History empty, damaged or not saving | [Storage and history DB](#diagnose-storage-or-history-db-write-problems) |
| Run marked with power or heat | [Power and heat](#check-power-and-heat-after-a-drive) |
| An update failed or was reverted | [Update and revert checks](#update-and-revert-checks) |
| "Root side outdated", or OBD pairing and hotspot repair fail | [Installing a release's root side](#installing-a-releases-root-side) |

## Quick health checks

```bash
curl -sf http://10.4.0.1/api/health          # Pi, on the hotspot
curl -sf http://10.4.0.1/api/sensors
curl -sf http://127.0.0.1:8000/api/health    # local or Docker (port 8000)
```

Read `/api/health` in this order:

1. `startup_state` must be `ready` and `background_task_failures` empty. Fix those before
   chasing later symptoms. `startup_warnings` lists what boot found, such as low disk space.
2. `status` and `degradation_reasons` give the overall verdict.
3. `subsystems` breaks it down, each `ready`, `degraded` or `unhealthy` with stable
   `reason_codes`. `root_side`, `power`, sensor firmware and a quarantined database show up
   here but never change `status`.
4. `recent_data_loss` covers the last 60 s and drives the data-loss warnings. `data_loss`
   keeps the totals since start, which never reset.
5. `tick_duration_s` (processing loop) and `db_last_write_duration_s` show load.

**Frame loss that is expected** stays out of the warnings and is counted as
`expected_frames_dropped`: what a sensor loses in the first 5 s of its stream (it buffers
while the server is down, and old frames age out), and what is lost while a Bluetooth scan or
pairing uses the Pi's shared radio. Send-queue overflows at those moments are treated the
same. A sensor warns only when it lost at least 1 % of its recent frames.

**A `403` on a settings, update or history action** comes from the
[same-origin guard](configuration_reference.md#local-mutation-safety). Compare the browser's
URL with the request's `Host` header. A browser that reaches the Pi through its own DNS name
must use the IP address instead.

## Read the logs

`journalctl -u vibesensor.service` (or `docker compose logs --tail 100`) shows one line per
event. With `storage.app_log_path` set (on the Pi `/var/lib/vibesensor/app.log`), the same
events are written as one JSON object per line. That file survives a power cut, and so does
the system journal (at most 32 MB): `journalctl -b -1` shows the boot before it, including the
kernel's `Undervoltage detected!`.

```bash
grep '"event": "post_analysis_step"' /var/lib/vibesensor/app.log | tail -n 20
```

| Event | What it tells |
|---|---|
| `http_request`, `http_request_failed` | method, path, status, duration. Mutations, `4xx`/`5xx` and anything slower than 1 s are at info; routine reads at debug |
| `settings_change` | `before` and `after` of a setting |
| `run_lifecycle`, `run_finalize_stage_result` | a recording started or stopped, and each step of closing it |
| `post_analysis_step`, `post_analysis_failed`, `post_analysis_retryable_failure` | each analysis step with its timing, and why it failed |
| `power_undervoltage`, `power_undervoltage_cleared`, `power_temperature` | supply dips and heat |

A request's `request_id` is in its `X-Request-ID` response header, so you can find the log
line of one failing call.

## Diagnose service or hotspot startup failures

1. Look at the units and their logs:

   ```bash
   sudo systemctl status vibesensor.service vibesensor-hotspot.service --no-pager
   sudo systemctl status vibesensor-hotspot-self-heal.timer --no-pager
   sudo journalctl -u vibesensor.service -u vibesensor-hotspot.service -n 200 --no-pager
   ```

2. Check the config before restarting anything:

   ```bash
   /opt/VibeSensor/apps/server/.venv/current/bin/vibesensor-config-preflight /etc/vibesensor/config.yaml
   ```

3. If the server exits before `/api/health` answers, the journal has the reason. The server
   listens only on `server.port` and exits when it cannot bind it; systemd retries. Check that
   its Python still loads the web server: `.venv/current/bin/python -c "import granian, uvloop"`.
4. Restart only the part that failed: `sudo systemctl restart vibesensor-hotspot.service` or
   `sudo systemctl restart vibesensor.service`.

**The hotspot repairs itself.** A timer runs a watchdog every 2 minutes. When `VibeSensor-AP`
is down and nothing else (such as the updater's Wi-Fi uplink) uses `wlan0`, it brings the
connection up, and if that keeps failing it restarts `vibesensor-hotspot.service`. Its log:
`journalctl -t vibesensor-hotspot-selfheal`.

For hotspot or DHCP failures, look in `/var/log/wifi/`:

- `hotspot.log`: everything the hotspot script did, in UTC. The same lines are in the journal,
  which is all there is when `/var/log` is full or read-only.
- `summary.txt`: last result, interface, name and address, and whether the stored profile was
  kept or recreated.
- `*_nm_dev.txt`, `*_nm_conn_active.txt`, `*_rfkill.txt`: radio diagnostics, written only when
  the script creates the profile or fails. A boot that finds the profile matching the config
  writes none.

## The server restarted by itself

The server ends its own process in two cases, and systemd starts a fresh one 2 s later. A
recording in progress is cut off and recovered at that start, as after a power cut.

- **A critical task keeps failing.** Sensor ingest (`udp-data-consumer`), the processing loop
  (`processing-loop`) and sample storage (`metrics-log`) are restarted in place with a growing
  delay. After three restarts in a row the journal logs `Critical task <name> keeps failing`,
  with the tracebacks above it at `Managed task <name> failed`. Other tasks (GPS, OBD, clock,
  power, live view) are retried every 60 s and never end the process.
- **The server hung.** When the event loop or the processing loop stands still for 120 s the
  journal logs `Liveness watchdog: ... made no progress for 120 s`, preceded by the stack of
  every thread, which shows where it was stuck.

```bash
sudo journalctl -u vibesensor.service --no-pager | grep -E "keeps failing|Liveness watchdog"
systemctl show vibesensor.service -p NRestarts
```

A server that loops right after an update is reverted by the boot check on its third start. A
Pi that hangs as a whole is restarted by its hardware watchdog.

## Diagnose stale or missing live updates

1. Check that `/api/health` and `/api/sensors` answer.
2. Check the WebSocket itself:
   `vibesensor-ws-smoke --uri ws://127.0.0.1:8000/ws --min-sensors 1 --timeout 20`.
3. Reproduce with simulated sensors, to tell a sensor or Wi-Fi problem from a server or UI one:
   `vibesensor-sim --count 3 --duration 20 --server-host 127.0.0.1 --no-auto-server`.
4. If the server is fine and the page is stale, look in the browser console and reload.

## Diagnose high dropped frames

1. Compare `recent_data_loss.frames_dropped` (last minute) with `data_loss.frames_dropped`
   (since start) to tell ongoing loss from a past burst. Subtract each sensor's
   `expected_frames_dropped`; `last_expected_loss_reason` names the cause.
2. See whether it is one sensor (distance, battery, mounting place) or all of them (Wi-Fi
   congestion, a busy Pi).
3. Move the Pi or the sensors closer and away from other 2.4 GHz devices.
4. Try simulated sensors. If those lose nothing, the radio link is the problem.

## Diagnose GPS timeout or missing speed

1. Is `gps.gps_enabled` true, and is GPS the chosen speed source in Settings?
2. Is the daemon running, and does the receiver have a fix?

   ```bash
   sudo systemctl status gpsd --no-pager
   cgps -s        # from gpsd-clients
   ```

3. `/api/health` good but no speed: the receiver has no lock. It needs a view of the sky.
4. Indoors, use OBD-II or a hand-entered speed.

## Diagnose a wrong Pi clock or run times

The Pi has no clock battery. Without internet it starts from the last saved time, which can be
days behind. The browser fixes it: whenever the UI connects, and around each recording, it
sends its clock and time zone, and the server steps the system clock when all of these hold:

- the clock is not NTP-synchronised;
- it is more than 10 s off;
- no run is recording (then the report after Stop sets it);
- it has not been stepped yet since this boot.

```bash
timedatectl show --property=NTPSynchronized --value
journalctl -u vibesensor --no-pager | grep -E 'system clock|CAP_SYS_TIME'
```

- `Stepped the unsynchronised system clock` means it worked. `no CAP_SYS_TIME` means
  `vibesensor.service` lacks the capability its unit grants:
  [reinstall the root side](#installing-a-releases-root-side).
- What the browser reported is kept in `clock_state.json` next to the database for this boot. A
  server restart keeps the clock trusted; a reboot without internet needs a UI connection again.
- A run started on an untrusted clock (for example by a script before any browser connected) is
  recorded normally but marked "not verified". Its duration and data are right. Once the clock
  is trusted, runs from the same boot get their true times (journal: `Corrected the start and
  end times of N run(s)`). Runs from an earlier boot can never be corrected.
- Report times use the time zone the browser reported, History the zone of the browser you are
  looking in. Server logs are in UTC. The Pi's own time zone is not used for anything you see.

The details are in [run_lifecycle.md](run_lifecycle.md).

## Check power and heat after a drive

A Pi on a car USB port can brown out, and a hot car can make it slow down. The server checks
the undervoltage alarm and the temperature once a second.

- `/api/health` `power` shows both now and since boot. `warm` is above the 60 °C soft limit
  (clock lowered), `hot` above 80 °C (throttled).
- `grep '"event": "power_' /var/lib/vibesensor/app.log` lists every transition.
- A run during which either happened says so in its report and in History, because its results
  may be affected.

Undervoltage: use a better supply or a shorter cable. Heat: move the Pi out of the sun.

## Diagnose storage or history DB write problems

1. Look in `/api/health` for `persistence_write_error`, `persistence_samples_dropped` or
   `last_analysis_failed`.
2. Check free space: `df -h /var/lib/vibesensor /var/log/vibesensor`.
3. Read the journal, and `post_analysis_step` and `post_analysis_failed` in the app log.
4. Before any repair, copy `/var/lib/vibesensor/history.db` off the device (with its `-wal` and
   `-shm` files), or image the card.
5. After a power cut, sort out free space and database damage before recording again.

Runs are kept however old. Only when the data disk has less than 1 GiB free does startup delete
the oldest finished runs until it has; the journal names them (`Disk below 1024 MiB free: deleted
...`). Runs still recording or analysing are never deleted.

### The history is empty and `history_db_quarantined` lists an entry

The server could not open `history.db`, moved it aside and started empty so that the UI stays
reachable. The journal has two `CRITICAL` lines naming the reason and the folder. Each entry of
`/var/lib/vibesensor/history-db-backups/` holds one database with its raw captures. Only the
newest two are kept.

- Reason `unreadable`: not a usable SQLite file. Copy the entry off the device if the runs
  matter; `sqlite3 history.db ".recover"` on another machine may save part of it.
- Reason `newer-schema-vN` or `unsupported-schema-vN`: the database belongs to another release.
  Install that release (or revert to it), then put the files back:

  ```bash
  sudo systemctl stop vibesensor.service
  cd /var/lib/vibesensor
  sudo mkdir -p set-aside && sudo mv history.db* raw-runs set-aside/ 2>/dev/null
  sudo mv history-db-backups/<entry>/* .
  sudo rmdir history-db-backups/<entry>
  sudo systemctl start vibesensor.service
  ```

- To discard it: `sudo rm -r /var/lib/vibesensor/history-db-backups`.

### The history DB is corrupt (`db_corruption_detected`)

`history.db` opened, but its startup check found damage (a `CRITICAL` line "History DB
quick_check reported corruption"). The server goes on read-only: History still lists the runs,
but **a recording started now stores nothing**. Nothing repairs the file by itself, and updating
or reverting does not help, because every version opens the same file.

1. Copy `history.db`, `-wal` and `-shm` off the device, and `raw-runs/` if the waveforms matter.
2. Set it aside, so the server starts empty. Car and sensor settings start empty too. The files
   stay on the card until you delete them:

   ```bash
   sudo systemctl stop vibesensor.service
   cd /var/lib/vibesensor
   aside=corrupt-$(date -u +%Y%m%dT%H%M%SZ)
   sudo mkdir "$aside" && sudo mv history.db* raw-runs "$aside"/ 2>/dev/null
   sudo systemctl start vibesensor.service
   ```

3. Optionally recover what is left, on another machine with the `sqlite3` tool (the image has
   none): `sqlite3 history.db ".recover" | sqlite3 recovered.db`.
   - Use the result only if `sqlite3 recovered.db "PRAGMA quick_check"` prints `ok`, and set
     `PRAGMA user_version` to the original's value if it differs.
   - To put it back, stop the service, copy it to `/var/lib/vibesensor/history.db` (owned by the
     service user) with the set-aside `raw-runs/` beside it, start the service, and check that
     `db_corruption_detected` is gone.
4. Delete the `corrupt-*` folder when you no longer need it. The free-space cleanup does not
   count it.

## Update and revert checks

**How an update works.** The release is downloaded, checked against its SHA-256, and installed
offline into a fresh folder: `/opt/VibeSensor/apps/server/.venv/slots/<version>`. That slot is
tried out on port 18082 with the device's own config. Only then does `.venv/current` switch to
it and the service restart. If anything fails before that, the device keeps running the old
version unchanged. An update needs about 600 MiB free.

**How a revert works.** After the restart a boot check goes back to the previous slot when the
new version exits twice, or does not work within 150 s (longer for a large database; the update
log names the deadline). The next start reports "Version X did not start healthy; reverted to Y".

- "Works" means `/api/health` answers with `startup_state: ready`, no failed startup tasks,
  `processing_state: ok`, and no database corruption the old version had not already reported.
- The overall `status` does not count. A missing GPS receiver or dropped frames would not be
  fixed by the previous version.
- The rules are those of the release that installed the update, so an old one may be stricter.
- While a check is pending, new updates are refused with "The previous update is still being
  verified".

**Inspect the slots:**

```bash
ls -l /opt/VibeSensor/apps/server/.venv/            # current -> slots/<version>
ls /opt/VibeSensor/apps/server/.venv/slots/         # active and previous
cat /opt/VibeSensor/apps/server/.venv/boot-pending.json 2>/dev/null
sudo journalctl -u vibesensor.service | grep boot-check
```

**Revert by hand,** as the service user:

```bash
cd /opt/VibeSensor/apps/server/.venv
ln -sfn slots/<previous> current.tmp && mv -T current.tmp current
sudo systemctl restart vibesensor.service
```

**What the Update page shows.** `runtime.commit` in `GET /api/update/status` is the commit the
release was built from, and `assets_verified` means the packaged UI still matches its build
record. Degraded health is shown as a warning and never blocks an update.

**After an emergency patch on the device,** land the fix in the repository and run a normal
update, so the device runs a released version again.

### Renamed `logging` config section

The section that holds `history_db_path` and `app_log_path` is called `storage`; older releases
called it `logging`. An update never rewrites `/etc/vibesensor/config.yaml`, so on a device from
an older image it fails before switching, with "config section 'logging' is now called
'storage'". Add a `storage` section and keep the old one, so the running release and a revert
still find the database:

```yaml
logging:
  history_db_path: /var/lib/vibesensor/history.db
storage:
  history_db_path: /var/lib/vibesensor/history.db
```

Then update again. Drop `logging` once you no longer expect to revert.

## Root runs only root-owned code

The service user (`pi`) owns the server's venv, and on a manual install usually the git clone
too. Anything root ran from there would let a compromised server become root. So:

- Every root-side helper is in `apps/server/root-helpers/`. They use the standard library (plus
  Debian's `python3-yaml` for the hotspot) and never import `vibesensor`.
- `apps/server/scripts/install_systemd_units.sh` copies them to `/usr/local/lib/vibesensor`,
  owned by root. The root units run only those copies, with the system `/usr/bin/python3 -I`, so
  neither the venv nor `PYTHONPATH` can inject code.
- The server never uses sudo: `NoNewPrivileges=true` makes sudo refuse. It connects to
  `/run/vibesensor-privileged.sock`, and systemd starts `vibesensor-privileged@.service` as root
  for that one request. It passes the request only to one of two allowlist wrappers,
  `vibesensor_update_allowlist.sh` or `vibesensor_obd_admin.py`.
- Wi-Fi passwords never appear on a command line, where any local user could read them. They go
  through a pipe or an unnamed 0600 file in RAM, and the allowlist accepts no other password
  file.

Check a device:

```bash
ls -l /usr/local/lib/vibesensor     # all root root, no group or world write
systemctl cat vibesensor-privileged@.service vibesensor-hotspot.service \
  vibesensor-hotspot-self-heal.service | grep Exec
systemctl status vibesensor-privileged.socket
journalctl -t vibesensor-privileged
```

- "Privileged helper socket ... is unavailable" in the update log or OBD status: the socket units
  are missing. See the [migration](#one-time-migration-to-the-privileged-helper).
- "Bluetooth OBD pair timed out after 120s" is not a helper problem: the adapter is out of range,
  or `bluetoothd` hangs.

### Installing a release's root side

The root side is `apps/server/root-helpers/`, `scripts/` and `systemd/`. In-app updates run as
the service user and replace only the venv, so a release that changes the root side takes effect
only when you install it by hand from that release's files. It works offline.

**How you notice.** `/api/health` reports `root_side.state: "outdated"`, and the System Update
page shows the fix with the release tag. Until you do it, hotspot repair and Bluetooth OBD
pairing can fail. It neither blocks updates nor causes a revert.

The installer leaves a manifest at `/usr/local/lib/vibesensor/root-side.sha256`, and each release
carries the digest of its own (`ROOT_SIDE_DIGEST`). To compare by hand:
`sha256sum < /usr/local/lib/vibesensor/root-side.sha256` against `expected_digest` in
`/api/health`. A device without the manifest shows as outdated until you install once.

**Prebuilt image.** On a computer joined to the hotspot, from a checkout of
`server-v<version>`:

```bash
apps/server/scripts/push_root_side.sh pi@10.4.0.1
```

It asks for the `pi` password and the `sudo` password. Reflashing works too.

**Git install (`install_pi.sh`).** In the clone on the Pi:

```bash
git fetch --tags && git checkout server-v<version>
git status && git log -3        # this run is the point where root trusts the tree
sudo ./apps/server/scripts/install_systemd_units.sh
```

The service user can write to that clone, so check it before `sudo`, or use a fresh one.

`push_root_side.sh` computes the digest of your checkout first. The files travel through a folder
`pi` can write, so root copies them to a private one, checks that copy against your digest, and
only then installs from it. Neither way protects a device whose `pi` account is already
compromised, because that account sees your `sudo` password. Reflash such a device.

On a device flashed from an older image the installer also turns cloud-init off and stops the
server waiting for the network, from the next boot. Check that `systemd-analyze critical-chain
vibesensor.service` names neither `network-online.target` nor a `cloud-init` unit.

**Why it is manual.** Letting the updater install these files would mean root trusting a download
the service user fetched, which reopens the hole. Signing releases would close it, at the cost of
key management for a few files that rarely change.

**When you change the root side:** keep the socket request format and the allowlist arguments
backward-compatible, because old helpers keep running with the new server. Update
`ROOT_SIDE_DIGEST` (`tests/hygiene/test_root_side.py` fails until you do), and tell operators in
the release notes to reinstall the root side.

## One-time migration to the privileged helper

For devices installed before the privileged helper existed. Their service cannot use sudo, so
in-app updates, hotspot recovery and OBD pairing all fail, and the updater cannot install the fix
itself. You need SSH and the `pi` password. Pick one:

- **Manual install (git clone):** `git pull`, then `sudo ./apps/server/scripts/install_pi.sh`
  (needs internet).
- **Prebuilt image, reflash:** back up `/var/lib/vibesensor/` and `/etc/vibesensor/config.yaml`,
  flash a current image, restore both.
- **Prebuilt image, in place:**
  1. Lift the hardening until the next reboot, so the old updater can work:

     ```bash
     ssh -t pi@10.4.0.1
     sudo mkdir -p /run/systemd/system/vibesensor.service.d
     printf '[Service]\nNoNewPrivileges=no\nCapabilityBoundingSet=~\n' |
       sudo tee /run/systemd/system/vibesensor.service.d/migrate.conf
     sudo systemctl daemon-reload && sudo systemctl restart vibesensor.service
     ```

  2. In the UI, update to a release that has the privileged helper (Wi-Fi or USB). Wait until the
     server is back on the new version.
  3. From a checkout of that release on a computer joined to the hotspot, run
     `apps/server/scripts/push_root_side.sh pi@10.4.0.1`. It installs the helpers and units,
     removes the old sudoers entry, the old helper copies and the step-1 drop-in, and restarts
     the server. A release from before this script does not ship it: use a newer checkout only if
     that release's root side is the same, else reflash.

A device that already has the privileged helper, but from a release before root-owned helpers,
needs only step 3. Do not skip it: after an in-app update its old units point at files the new
venv no longer has, so hotspot repair and OBD pairing fail. The saved hotspot still comes up and
updates still work, so the device stays reachable.

Afterwards:

- `systemctl is-active vibesensor-privileged.socket` prints `active`;
- `/etc/sudoers.d/vibesensor-update` is gone;
- `sudo systemctl start vibesensor-hotspot-self-heal.service` succeeds;
- `/api/health` reports `root_side.state: "current"`.

## Before shipping a release

```bash
make ci-full
make coverage
docker compose up -d --build
vibesensor-sim --count 5 --duration 10 --no-interactive
```

[testing.md](testing.md) says what each covers. The release itself is complete when the `release`
job of `main-release.yml` is green: it builds the wheel, the Pi dependency wheelhouse and the
firmware, runs the smoke validation and publishes them.

If `build-wheelhouse` fails because a dependency has no ARM wheel yet, pin that dependency to the
last version piwheels has built, or wait for piwheels. It takes a package's own manylinux wheel
from PyPI where there is one, else the piwheels build (`PI_PLATFORMS` in
`tools/release/main_release.py`).

## CI failure triage

1. Reproduce the job locally with its `make` target ([CI job
   reference](testing.md#ci-job-reference)).
2. For an e2e failure, read the server and app log tails in the test report, then rerun just that
   test: `pytest -q -n 0 apps/server/tests_e2e/<file>::<test>`.
3. For a workflow or packaging failure, build the wheel or Docker image locally before changing
   application code.
