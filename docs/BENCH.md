# Bench install, soak and rollback runbook (M2, H1)

Every step in this runbook is Sean-only. No agent runs any of it, and no agent
ever handles the token. It installs the headless read-only shadow on the bench
Pi (D3) for the seven-day soak of PLAN.md 14.2 M2. The shadow is one more
WebSocket client on production Home Assistant; nothing on Home Assistant is
changed, and nothing here changes it.

## 1. Install (Sean-only)

Run the steps in this order. The address drop-in comes before the config url,
and both come before the token and enable.

1. Add the apt repository once. After CI passes on a push to `main`,
   `.github/workflows/apt.yml` checks the build provenance of that run's `.deb`
   and publishes it to a signed apt repository on GitHub Pages, at
   `https://trooperthorn.github.io/ha_native_panel/`. Fetch the signing key,
   compare its fingerprint with the one you recorded when you created the key
   (also published as `KEY-FINGERPRINT.txt`), then add the source:

   ```
   curl -fsSLo /tmp/hapanel.asc https://trooperthorn.github.io/ha_native_panel/hapanel-archive-keyring.asc
   gpg --show-keys /tmp/hapanel.asc
   sudo gpg --dearmor -o /usr/share/keyrings/hapanel-archive-keyring.gpg /tmp/hapanel.asc
   printf 'Types: deb\nURIs: https://trooperthorn.github.io/ha_native_panel/\nSuites: trixie\nComponents: main\nArchitectures: arm64\nSigned-By: /usr/share/keyrings/hapanel-archive-keyring.gpg\n' | sudo tee /etc/apt/sources.list.d/hapanel.sources
   ```

   Stop if the fingerprint differs. apt checks every later update against
   this key.
2. Install it: `sudo apt update && sudo apt install hapanel`. The unit is
   installed but neither enabled nor started, and the `hapanel` user is
   created. To install one CI artifact by hand instead, verify it first with
   `gh attestation verify hapanel_*.deb --repo trooperthorn/ha_native_panel`,
   then `sudo apt install ./hapanel_*.deb`.
3. Copy the address drop-in and reload. The unit ships `IPAddressDeny=any` with
   no allow, so it cannot reach anything until this exists:
   `sudo mkdir -p /etc/systemd/system/hapanel-shadow.service.d`, then
   `sudo cp /etc/hapanel/ha-address.conf.example /etc/systemd/system/hapanel-shadow.service.d/ha-address.conf`,
   then edit that file and replace the `<ha-ip>` placeholder with the Home
   Assistant IP, then `sudo systemctl daemon-reload`.
4. Edit `/etc/hapanel/config.toml` and set `url` under `[ha]` to
   `ws://<ha-ip>:8123/api/websocket`, using the same IP literal as the
   `IPAddressAllow=` address in the drop-in from step 3. Use an IP literal and
   not a host name: `IPAddressDeny=any` also blocks DNS to any server that is
   not allowed, so a host name would not resolve. A mismatch fails closed.
5. Mint the token. In Home Assistant, as the dedicated non-admin `local_only`
   panel user (H1), create a long-lived access token with a distinct,
   date-stamped client name. Run `sudo hapanel-set-token` and paste the token
   at its hidden prompt. Do not pipe it from echo or printf on the command
   line, which records it in shell history. If you must pipe, redirect from a
   root-only 0600 file and delete it afterwards. It checks the token
   shape and reports only the days to expiry. Neither `hapanel-shadow.service`
   nor `hapanel.service` is enabled yet, so it does not restart anything and
   tells you how to enable either one. Later it restarts whichever of the two
   is enabled, and refuses (exit 1, nothing written) if both are enabled:
   disable one first. Only `enabled` counts, so a panel started by hand but
   not enabled is stopped by `Conflicts=` when the enabled shadow restarts.
6. Enable and start: `sudo systemctl enable --now hapanel-shadow`. Confirm
   with `systemctl status hapanel-shadow` and `journalctl -u hapanel-shadow -b`.
7. Record the hardening score:
   `systemd-analyze security hapanel-shadow.service`. Save the full output
   with the soak notes. The `PrivateDevices`, `MemoryDenyWriteExecute` and
   `AF_NETLINK` settings in the unit stay UNVERIFIED until this run (PLAN.md
   12.4, pi-platform.md 12).

### Updating

Nothing updates on its own. To take the newest build from `main`:
`sudo apt update && sudo apt upgrade`. An upgrade restarts the shadow, which
resets its counters and `memory_peak`, so note it in the soak notes or wait
until the soak ends. The version shows the CI run and the commit, for example
`0.0.1+ci812.g6b07b99`. The repository keeps the last 10 versions; to go back
to one, `apt list -a hapanel`, then `sudo apt install hapanel=<version>`.

Card colours: the panel draws every card on the page colour. Only a room
button (bubble-card) that is off is grey and only an unavailable card is dark
red. There is no switch for it. Manual step: none, the upgrade brings it.
Undo: install the version before it, as above. The look on the panel is
UNVERIFIED.

## 2. Soak evidence (D21, D37)

The journal on Raspberry Pi OS is in RAM, so a reset would lose the seven days.
On the bench Pi only, Sean applies a drop-in that keeps a 64 MB persistent
journal. Create `/etc/systemd/journald.conf.d/hapanel.conf` with this content:

```
[Journal]
Storage=persistent
SystemMaxUse=64M
```

Then run `sudo mkdir -p /var/log/journal` and
`sudo systemctl restart systemd-journald`. Do this before step 6 above so the
whole soak is kept.

Reading the health lines. The shadow logs one line at start, every 1800 s and
at exit: `journalctl -u hapanel-shadow | grep "health event="`. Each line is
`health event=start|report|stop rss= memory_current= memory_peak=
memory_target= uptime= connects= reconnects= latched_events= auth_failures=
bans= admin_refused= disconnects=reason:count,...`. Values are numbers and
fixed reason codes only; `none` means unreadable or no disconnects.

- Memory: `memory_peak` is the cgroup peak in bytes. Compare it with
  `memory_target`, the proposed 600 MB target (UNVERIFIED, U42). The slope of
  `memory_current` across the seven days must stay under 5 MB per day. There
  is no `MemoryMax` in M2; the report only logs the peak against the target.
- Auth: `auth_failures`, `bans`, `latched_events` and `admin_refused` must all
  stay at zero for the whole soak.
- Disconnects: every entry in `disconnects=` needs an explanation, for example
  a Home Assistant restart that Sean performed.

Store equals Home Assistant, 20 spot checks. Run these after the seven-day
memory and disconnect evidence above has been recorded: the last health report
before the restart is the soak's `memory_peak`. Each digest restart resets
`memory_peak`, uptime and the counters, and its disconnect and reconnect are
expected, so note them in the soak notes.

Start the shadow with the opt-in `--digest` option on the bench only, listing
up to 20 entity ids. Create the drop-in
`/etc/systemd/system/hapanel-shadow.service.d/digest.conf`. The empty
`ExecStart=` line clears the packaged command first; systemd rejects a second
`ExecStart` on a `Type=notify` unit:

```
[Service]
ExecStart=
ExecStart=/usr/bin/hapanel shadow --config /etc/hapanel/config.toml --digest ENTITY_ID ...
```

Then `sudo systemctl daemon-reload && sudo systemctl restart hapanel-shadow`.
It logs `digest <entity_id> <prefix>` for each listed entity. For each of the
20, compute the prefix from what Home Assistant shows (state and
`last_changed`) with `hapanel digest ENTITY_ID STATE LAST_CHANGED` and compare
it with the latest logged prefix. All 20 must match. Remove the temporary
drop-in afterwards: `sudo rm /etc/systemd/system/hapanel-shadow.service.d/digest.conf`,
then `sudo systemctl daemon-reload && sudo systemctl restart hapanel-shadow`.

Also check, in the Home Assistant logbook and logs, that no warning is
attributable to the panel user.

## 3. Rollback (Sean-only)

1. `sudo systemctl disable --now hapanel-shadow`.
2. Optional: `sudo apt purge hapanel`, and remove the source with
   `sudo rm /etc/apt/sources.list.d/hapanel.sources /usr/share/keyrings/hapanel-archive-keyring.gpg`.
3. `sudo rm -f /etc/credstore/hapanel-ha-token`.
4. `sudo rm -rf /etc/systemd/system/hapanel-shadow.service.d && sudo systemctl daemon-reload`.
5. In Home Assistant, as the panel user, delete the long-lived access token by
   its date-stamped client name (or deactivate the user, H1).
6. Optional, after the purge: `sudo rm -rf /var/lib/hapanel`.

Nothing on Home Assistant changes in a rollback except step 5. If the panel
user is no longer wanted, deactivating it in Home Assistant is a separate
decision and revokes its token (H1). The persistent journal drop-in can stay
or be removed by deleting `/etc/systemd/journald.conf.d/hapanel.conf` and
restarting `systemd-journald`.

## 4. Panel units, install (Sean-only, UNVERIFIED until M0.9)

Every step here is Sean-only, like sections 1 to 3. This section is for the bench Pi,
and only after M0.9 has shown the labwc session design works: every sandbox line of
`hapanel.service`, the session unit and the labwc files is UNVERIFIED until then.
Nothing here touches Home Assistant, the boot command line or any boot file.

The package installs `hapanel.service` (the panel), `hapanel-session.service` (labwc as
user `hapanel` on tty1), the read-only labwc configuration under `/etc/hapanel/labwc` and
`/etc/pam.d/hapanel-session`, and it enables and starts none of them. An `apt upgrade`
therefore does not enable or start the panel and leaves `getty@tty1` alone. It does
restart a running `hapanel-shadow`, as section 1 "Updating" says, which resets its
counters and `memory_peak`: record the last health report before the upgrade.
Starting the panel stops the shadow (`Conflicts=`) and starts the session, which stops
`getty@tty1`. That takes tty1, so a keyboard on the Pi has no login prompt any more.
Check, from another machine, that SSH to the Pi works before step 6, and keep that
session open until the panel is proven. Do not start the session without it.

1. Refresh the package lists, then simulate the upgrade and read the list of new
   packages: `sudo apt update`, then `apt-get -s install hapanel`. Without the refresh
   apt simulates against stale lists and shows nothing new. Expect the packages that
   `Depends` names (`labwc`, `wlr-randr`, `qt6-wayland`, `fonts-roboto`, the
   `python3-pyside6.*` and `qml6-module-*` packages) and also their transitive
   dependencies and Recommends (Qt 6 libraries, wlroots, shiboken and similar), so a
   long list is normal. Stop and read any line that starts with `Remv`, which would be
   a package removed. Only then run
   `sudo apt install hapanel`, which changes only what the simulation listed
   (`sudo apt upgrade` would also upgrade every other pending package).
2. Check that nothing new was enabled or started. `systemctl is-enabled hapanel
   hapanel-session` must print `disabled` and `static` (the session unit has no
   `[Install]` section), `systemctl is-active hapanel hapanel-session` must print
   `inactive` twice, `systemctl is-active getty@tty1` must still print `active`, and the
   shadow must be running again after its restart, with fresh counters.
3. Copy the panel address drop-in and reload. The panel unit ships `IPAddressDeny=any`
   with no allow, exactly as the shadow does, so it reaches nothing until this exists:
   `sudo mkdir -p /etc/systemd/system/hapanel.service.d`, then
   `sudo cp /etc/hapanel/panel-ha-address.conf.example /etc/systemd/system/hapanel.service.d/ha-address.conf`,
   then edit that file and replace the placeholder with the Home Assistant IP, then
   `sudo systemctl daemon-reload`. The `[ha] url` in `/etc/hapanel/config.toml` must hold
   the same IP literal (section 1, step 4). The token in
   `/etc/credstore/hapanel-ha-token` is the shadow's; nothing new to mint.
4. Nothing to do here. The optional examples below are applied only after the by-hand
   start in step 6 showed one is needed. None of them starts the session.
5. Stop and disable the shadow before the panel is enabled:
   `sudo systemctl disable --now hapanel-shadow`. Both run the same engine on the same
   state directory and both hold a WebSocket to production, so only one may be enabled.
   `hapanel-set-token` refuses (exit 1, nothing written) while both are enabled.
6. Start the panel by hand first: `sudo systemctl start hapanel`. It starts the
   session, which stops `getty@tty1`. Do not enable anything yet.
7. Check it:
   - `loginctl list-sessions` lists a session for user `hapanel` on seat0 and tty1.
   - `journalctl -u hapanel -b` shows a `screen` line each time the screen changes.
     `screen main` is the full screen; `screen limited`, `screen locked` and
     `screen nodata` are the other layers. A panel that starts on the limited screen and
     stays there logs no `screen` line. Without `screen main` the panel did not reach
     the main view.
   - `journalctl -u hapanel-session -b` shows labwc starting.
   - `systemd-analyze security hapanel.service` and
     `systemd-analyze security hapanel-session.service`. Save both outputs with the
     soak notes. `DeviceAllow=char-drm`, `SystemCallFilter=@system-service` with Mesa and
     Qt, `AF_NETLINK` and the missing `MemoryDenyWriteExecute` stay UNVERIFIED until this
     run.
8. Enable it last, only after step 7 worked: `sudo systemctl enable hapanel`. The
   enabled panel then starts at boot and pulls the session in, and
   `sudo hapanel-set-token` restarts it instead of the shadow.

### Optional system-wide examples (manual, Sean-only, UNVERIFIED until M0.9)

These three files change the whole system, not only the panel. The package never
installs them as active files: they sit under `/usr/share/doc/hapanel/examples` and
nothing reads them there. Each one is one manual step with its undo. Do none of them
unless the by-hand start in step 6 showed it is needed, and never before step 6.

- `labwc-output.sh.example`, the output and rotation file. Manual step: copy
  `/usr/share/doc/hapanel/examples/labwc-output.sh.example` to
  `/etc/hapanel/labwc-output.sh`, set the connector name and the transform in it, and
  restart a running session with `sudo systemctl try-restart hapanel-session`
  (`restart` would start a stopped session, which takes tty1). The labwc
  autostart sources it only when it exists. Rotation comes from this file and not yet
  from `config.toml`. Transform `270` was right for the wall mounting on 2026-12-23.
  Touch follows the rotation because `/etc/hapanel/labwc/rc.xml` maps it to `HDMI-A-1`;
  on another connector, change `mapToOutput` there too. Undo:
  `sudo rm /etc/hapanel/labwc-output.sh`, then
  `sudo systemctl try-restart hapanel-session` if the session is running.
- `logind-hapanel.conf.example`, a logind drop-in that sets `NAutoVTs=0` and
  `ReserveVT=0` so logind starts no login prompt of its own on the virtual terminals.
  Manual step: copy `/usr/share/doc/hapanel/examples/logind-hapanel.conf.example` to
  `/etc/systemd/logind.conf.d/hapanel.conf` (create the directory if needed), then
  `sudo systemctl restart systemd-logind` from an SSH session you can leave. Undo:
  `sudo rm /etc/systemd/logind.conf.d/hapanel.conf` and restart `systemd-logind` the
  same way.
- `udev-touch.rules.example`, a udev rule that tags a touch controller for seat0.
  Manual step: copy `/usr/share/doc/hapanel/examples/udev-touch.rules.example` to
  `/etc/udev/rules.d/70-hapanel-touch.rules`, replace the zero vendor and product ids
  with the real ones from `udevadm info`, then
  `sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=input`.
  Undo: `sudo rm /etc/udev/rules.d/70-hapanel-touch.rules` and run the same two
  commands.

## 5. Panel rollback (Sean-only)

SSH access must work before the session is started, because tty1 is taken while the
session runs. Run these steps over SSH, in this order. The package enabled
nothing, and step 1 disables the panel if you enabled it, so after step 1 a reboot also
gives back the normal login.

1. `sudo systemctl disable --now hapanel`. This stops the panel.
2. `sudo systemctl stop hapanel-session`. This stops labwc.
3. `sudo systemctl start getty@tty1`. The login prompt does not return by itself:
   systemd stopped it when the session started and nothing starts it again until the next
   boot.
4. Remove the address drop-in and any example you copied:
   `sudo rm /etc/systemd/system/hapanel.service.d/ha-address.conf`, then, for each file you
   copied from the optional examples in section 4, its undo there, with one exception:
   for `/etc/hapanel/labwc-output.sh` only remove the file and do not restart the
   session, which is stopped (a restart would start it and stop `getty@tty1` again).
   The others are `/etc/systemd/logind.conf.d/hapanel.conf` with a restart of
   `systemd-logind`, and `/etc/udev/rules.d/70-hapanel-touch.rules` with the two
   `udevadm` commands. Then `sudo systemctl daemon-reload`.
5. If the shadow was in use before, enable it again:
   `sudo systemctl enable --now hapanel-shadow`, and read `journalctl -u hapanel-shadow -b`.
6. To go back to the previous version, finish steps 1 to 4 first, because the old package
   has no panel unit to stop. Then `apt list -a hapanel` and
   `sudo apt install hapanel=<version>`; the repository keeps the last 10 versions. The
   token, the config file and the shadow drop-in stay in place. So do the inactive files
   `/etc/pam.d/hapanel-session` and `/etc/hapanel/labwc`, and the Qt and labwc packages,
   until you review and run `sudo apt autoremove`.

Nothing on Home Assistant changes in this rollback. The token stays valid; section 3
says how to revoke it. Never edit the boot command line or any boot file for the panel,
in either direction.

## 6. M3 bench acceptance (Sean-only, UNVERIFIED until run)

Run this after section 4 works and `screen main` shows the real dashboard. Every step uses one
temporary drop-in, `/etc/systemd/system/hapanel.service.d/bench.conf`, which step 5 removes.
Targets come from GUI-DESIGN.md 6.4; if M0 measured a different value, use M0's.

### Reading the panel's health line

`journalctl -u hapanel | grep "health event="` shows one line at start, every 1800 s and at
stop, with the shadow's fields and then these. Each line covers only the time since the line
before it. `none` means nothing was measured.

| Field | Meaning |
|---|---|
| `frames`, `deltas` | frames applied, and card changes in them |
| `max_batch_ms` | the longest frame slot on the GUI thread, without full builds |
| `build_ms` | the longest slot that built the whole view (entering the main view) |
| `latency_ms`, `latency_samples` | the longest time from the engine's offer to the next drawn frame, one frame in 50 sampled; the WebSocket parse and the 16 ms batch window come before it and are not in it |
| `loop_lag_ms` | how late the engine's one-second tick woke at worst: a long history or statistics parse shows here |

### Steps

1. **Geometry.** Create the drop-in with this content (the empty `ExecStart=` line clears the
   packaged command first):

   ```
   [Service]
   ExecStart=
   ExecStart=/usr/bin/hapanel panel --config /etc/hapanel/config.toml --geometry-out /var/lib/hapanel/geometry.json
   ```

   Run `sudo systemctl daemon-reload && sudo systemctl restart hapanel`, wait for `screen main`
   and one more minute, then `sudo systemctl stop hapanel`. The journal says
   `geometry written`. Copy the file out with
   `sudo install -m 644 /var/lib/hapanel/geometry.json /tmp/panel-geometry.json` and `scp`, then
   remove both with `sudo rm`.
   On a desktop browser, open the same dashboard with the sidebar and header hidden as the
   kiosk does, and set the page to the `viewport_width` in that file with the developer tools'
   device toolbar. Paste `tools/geometry-dump/dump.js` into the console; it downloads
   `hapanel-browser-geometry.json`. Do both within a few minutes, so the same text is on screen.
   Then, in a checkout of this repository:
   `python tools/geometry-dump/compare.py panel-geometry.json hapanel-browser-geometry.json`.
   Exit code 0 is a pass. Fix the `size` lines first: they move every card below them. Keep both
   files in the bench notes, not in the repository.
2. **Idle and live cost.** Put the drop-in back to the plain command (remove
   `--geometry-out` and its file name) and add the line `Environment=QSG_RENDER_TIMING=1`. Run
   `sudo systemctl daemon-reload && sudo systemctl restart hapanel`, wait for `screen main` and
   five more minutes, then run `systemctl show -p CPUUsageNSec hapanel` twice, 600 s apart. The
   difference divided by 6000000000 is the percentage of one core. Read the frame times with
   `journalctl -u hapanel | grep -i "render"`, once with the wind rose on screen and once
   scrolled away from it.
3. **Load.** Get the real rate first, from the shadow's soak: the changes in one busy hour,
   `journalctl -u hapanel-shadow --since "DATE 18:00" --until "DATE 19:00" | grep -o "changed [0-9]*" | awk '{s+=$2} END {print s/3600}'`.
   In the checkout run `python tools/make_load_scenario.py --rate RATE load1` and again with ten
   times the rate into `load10`. Copy them to the Pi as `/opt/hapanel-bench/load1` and
   `/opt/hapanel-bench/load10`, readable by everyone. Make a configuration without the address:
   `sudo sh -c 'sed "/^url/d" /etc/hapanel/config.toml > /opt/hapanel-bench/config.toml'`.
   In the drop-in, change the `--config` path to that file and add the line
   `Environment=HAPANEL_FAKE=/opt/hapanel-bench/load1`. Reload and restart, leave it 10 minutes,
   stop the panel and read the `event=stop` health line. Repeat with `load10`. This run shows the
   synthetic scenario and never contacts Home Assistant.
4. **Memory.** After a day on the live source, read `rss` and `memory_peak` in the last health
   line. `memory_peak` also counts the page cache of the unit.
5. **Clean up.** `sudo rm /etc/systemd/system/hapanel.service.d/bench.conf`,
   `sudo rm -r /opt/hapanel-bench`, then
   `sudo systemctl daemon-reload && sudo systemctl restart hapanel`.

### Results

| Measurement | Where | Target | Result |
|---|---|---|---|
| Geometry | step 1 | exit code 0, 4 px | |
| Idle CPU | step 2 | under 2 percent of one core | |
| Frame time while a tile updates | step 2 | under 16 ms | |
| Frame time with the wind rose on screen | step 2 | recorded | |
| `loop_lag_ms`, first line after start (history parse) | step 2 | recorded | |
| `build_ms`, entering the main view | step 2 | recorded; decides Q6 | |
| `max_batch_ms` at the real rate | step 3 | under 2 ms | |
| `latency_ms` at the real rate | step 3 | under 100 ms | |
| `max_batch_ms`, `latency_ms` and frame time at 10 times the rate | step 3 | no frame over 16 ms from the slot | |
| `rss` and `memory_peak` | step 4 | under 600 MB | |
| Home view: tap to first picture | section 7, Home view | recorded | |
| Home view: frames while open and unchanged | section 7, Home view | recorded | |
| Home view: `rss` after the first open, less before | section 7, Home view | recorded | |

## 7. Turn features on (Sean-only, UNVERIFIED until run)

Do this after section 4 works. Turn on one feature at a time and use it for a day before the
next. The packaged unit stays as it is: every switch goes into a drop-in, so undoing one is
removing its file or line, then
`sudo systemctl daemon-reload && sudo systemctl restart hapanel`. Settings go into
`/etc/hapanel/config.toml`; a wrong key stops the start and the journal names it.

1. **Camera stills.** List the cameras, the doorbell and person-alert ones too:

   ```
   [cameras]
   allowlist = ["camera.<name>", "camera.<name>"]
   ```

   **Radar.** In Home Assistant add one Generic Camera for each radar card (Settings, Devices &
   services, Add integration, Generic Camera). The still image URL below is the public National
   Weather Service radar with county lines, state lines and warnings; put your own corners in
   `bbox` as west, south, east, north, about 1.2 times as wide as high on the ground:

   ```
   https://opengeo.ncep.noaa.gov/geoserver/ows?service=WMS&version=1.1.1&request=GetMap&srs=EPSG:4326&width=480&height=400&format=image/jpeg&bgcolor=0x1c1c1c&layers=nws:us_counties,nws:state_boundary,conus:conus_bref_qcd,wwa:warnings&styles=boundary_gray,boundary_gray,,&bbox=<west>,<south>,<east>,<north>
   ```

   Then name them in the order of the radar cards on the screen, in the allowlist too:

   ```
   [cameras]
   allowlist = ["camera.<name>", "camera.<state_radar>", "camera.<metro_radar>"]
   radar = ["camera.<state_radar>", "camera.<metro_radar>"]
   ```

   If an upgrade changed nothing on the screen, Qt may be drawing from its cache. It holds only
   compiled copies and is made again at the next start:

   ```
   sudo systemctl stop hapanel
   sudo rm -rf /var/cache/hapanel/qml
   sudo systemctl start hapanel
   ```

   If no radar picture appears, look for `cameras.radar ignored` in
   `sudo journalctl -u hapanel -b`: a mistake in the `radar` list turns the pictures off and
   says why. Keep one `[cameras]` section; a second one is not valid TOML and stops the panel.

   What a radar card says tells the two other causes apart:

   - `Radar not available on this display` on one card while another shows a picture: the
     `radar` list is shorter than the number of radar cards on that one screen (a view or a
     pop-up; each starts at the first camera of the list). The journal says so once for each
     start, with the counts only: `sudo journalctl -u hapanel -b | grep "cameras.radar has"`.
   - `Waiting for the radar picture`: the camera is listed, but Home Assistant gives no image
     for it. Open the camera in Home Assistant and check its still image URL.

   **A second camera for the metro radar card.** Manual step: in Home Assistant add another
   Generic Camera with the same still image URL and its own `bbox`,
   `<west>,<south>,<east>,<north>`: centre the box on the latitude and longitude of the metro
   card in the dashboard, and keep it 1.2 times as wide as high. Leave the stream source empty.
   Then add the id Home Assistant gave the camera to the end of both lists, as
   `camera.<metro_radar>` stands above, and restart hapanel. The card says
   `Waiting for the radar picture` and then shows the picture. Undo: take the id out of both
   lists, restart hapanel, and delete the Generic Camera in Home Assistant.

   **Forecast strip of the metro radar card.** The strip uses the weather entity of the first
   weather card on the screen. A weather station without hourly data gives one 12-hour outlook
   there. To use another weather entity, one with hourly data, add its id (`weather.hourly`
   stands for it here) and restart hapanel:

   ```
   [weather]
   forecast_entity = "weather.hourly"
   ```

   The weather cards keep their own entity. `No weather entity` on the radar card means that
   Home Assistant has no entity of that id, `Forecast not supported` that the entity has no
   forecast. A version of the panel without this setting does not start with a `[weather]`
   table in the file, so remove the table before you downgrade.

   **Map in the location pop-up.** A tap on a person, a device tracker or a zone that has a
   location opens a pop-up with the state, the distance from home and the time of the last
   change. This needs actions (step 2), not stills. To draw a map tile there too, Home Assistant
   must be 2026.9 or later and `HAPANEL_MEDIA` must be `stills` or `on`. Manual step: add this
   and restart hapanel:

   ```
   [map]
   tiles = true
   ```

   Tap a person who is away. Look for the tile, the pin on the right street, the circle, the
   line `(c) OpenStreetMap contributors` and a distance in your unit. The pop-up closes itself
   after 3 minutes. `Map not available` means the setting or stills are off. `Waiting for the
   map` that stays means the tile did not come: look for `stills:` lines in
   `sudo journalctl -u hapanel -b` (`tile_refused` is a 403 from Home Assistant). The journal
   never holds a place or a tile address. Home Assistant fetches the tile from OpenStreetMap, so
   that service sees which tile was asked for, as it does for the map in a browser. Undo: remove
   the `[map]` table and restart hapanel. A version of the panel without this setting does not
   start with a `[map]` table in the file, so remove the table before you downgrade.

   **Room pop-up.** A dashboard card that opens Homescape at a room in a browser opens a
   pop-up with that room's entities on the panel. It needs no setting and works read-only.
   Manual step, in the dashboard in Home Assistant: give a tile card, a heading card or a
   Bubble Card button this action, with the id of the area (Settings, Areas; `/homescape` is
   the integration's panel, the app has another sidebar path whose last part contains
   `homescape`). The core `button` card is not drawn on the panel and opens nothing there:

   ```
   type: tile
   entity: light.kitchen
   tap_action:
     action: navigate
     navigation_path: "/homescape?room=kitchen"
   ```

   On a Bubble Card button `tap_action` is the action of the icon only, on the panel and in a
   browser. The rest of the button runs `button_action`, so set both, or a tap on the name of
   a `button_type: name` button does nothing:

   ```
   type: custom:bubble-card
   card_type: button
   button_type: name
   name: 3D view
   icon: mdi:floor-plan
   tap_action:
     action: navigate
     navigation_path: "/homescape?room=kitchen"
   button_action:
     tap_action:
       action: navigate
       navigation_path: "/homescape?room=kitchen"
   ```

   Tap the card on the panel. Look for the area's name as the title, the floor, temperature
   and humidity when the area has them set, then its lights and other controls, and a binary
   sensor only while it is on. The pop-up closes itself after 3 minutes. At most 24 entities
   are listed. A line under the title that starts with `No Homescape plan`, `The Homescape
   plan has not been read` or `This room is not in` says why the list opened and not the
   house in 3D ("Home view" below). `room: entities cut to the bound` in `sudo journalctl -u hapanel -b` gives the
   count of the rest and never a name. A notice in place of the pop-up means that Home
   Assistant has no area of that id. All of this is UNVERIFIED on the Raspberry Pi, and so is the same card in a
   browser. Undo: remove the action from the card, on a Bubble Card button both of them.

   **Home view.** A dashboard card that opens Homescape in a browser opens the house in 3D
   on the panel. It needs no setting and works read-only. Two things must hold. The
   panel's user must be able to read a plan. Homescape keeps the plan per Home Assistant
   user, and the panel refuses an administrator's token, so do not make a token of the
   administrator who drew the plan. Sign in to Homescape as that administrator, open the
   home menu and turn on "Share these homes with every Home Assistant user" (it needs a
   Homescape version with that setting). Without it the view says
   `No Homescape plan that this panel can read`; it says so too when there is a plan the
   panel refuses, and the `plan: ` line in the journal tells which. And the upgrade installs one new
   package, `qml6-module-qtquick3d`, with its libraries: read the list that
   `apt-get -s install hapanel` prints before you install. Manual step, in the dashboard in
   Home Assistant: give a tile card, a heading card or a Bubble Card button this action
   (the path of the room pop-up above, without a room; a Bubble Card button needs it in
   `button_action` too, as shown there):

   ```
   type: tile
   entity: light.kitchen
   tap_action:
     action: navigate
     navigation_path: "/homescape"
   ```

   Wait for the panel to import the dashboard again, then tap the card. Look for: the title
   `Home`; the ground floor with coloured floors, low walls between rooms, tall walls at the
   back and the left, and gaps at the doors; edges that are stepped, not smoothed, and no
   shadow anywhere (both are off on purpose). Tap a room that is linked to an area: its
   pop-up opens, and closing it returns to the house. A room without an area takes no tap.
   Then switch a lamp that is placed in the plan and linked to its entity: the lamp and the
   floor around it light up in its colour, and the light on the floor fades as you dim it (the
   lamp itself stays as bright). Switch on a linked
   television: its screen lights up. A linked room shows its name, with a dot while a light is
   on and the temperature and humidity when it has them. Open a room by a room link and tap an
   icon: its information opens, and only the icon lights under the finger, not the room.
   The view closes itself after 3 minutes. A change made in Homescape shows within 15
   minutes, and a plan that is shared for the first time within about a minute, or either
   after `sudo systemctl restart hapanel`. A refresh of the dashboard does not read the plan
   again. `plan: ` lines in
   `sudo journalctl -u hapanel -b` say why a plan was refused and never hold a name. A card
   with press areas but no picture means the window does not draw with OpenGL.

   Measure it once, with the drop-in of section 6 step 2 (`QSG_RENDER_TIMING=1`): note the
   time from the tap to the first picture, the frame times in
   `journalctl -u hapanel | grep -i "render"` while the view is open and nothing changes
   (a picture that does not change should need none), the same while you dim a lamp, `rss` in the next health line
   against the one before the first open, and the idle CPU of section 6 step 2 with the
   view closed again. Write the
   numbers into the table of section 6. All of this is UNVERIFIED on the Raspberry Pi: no
   number exists yet, and none exists for the 2D panel to compare with. Undo: remove the
   action from the card; the package stays until you remove it by hand.

2. **Actions.** First make the Home Assistant changes H2, H2b and H4 of the plan: they protect
   the console lock from any token, this panel's included. Then create
   `/etc/systemd/system/hapanel.service.d/switches.conf`:

   ```
   [Service]
   Environment=HAPANEL_READONLY=0 HAPANEL_ACTIONS=on
   ```

   Test one lamp first: tap it, watch the lamp, and read `journalctl -u hapanel`. Then a slider,
   then something that asks for confirmation, and answer Cancel once.
3. **PIN.** Run `sudo hapanel-set-pin`; it restarts the panel. Without a PIN, the calls that need
   one are refused with a notice. Test a wrong PIN once. Then tap Front Entry on the main
   view: the keypad comes up, titled with what it will do and marked `Panel PIN`. Cancel
   leaves the lock alone; the right PIN operates it. The Garage Door tile does the same.
   The Alarm tile and the Doors and Windows tile still open the pop-up. Undo:
   `sudo hapanel-set-pin --clear`; the two tiles then open their pop-ups again.
4. **Blanking.** Set both keys, using the connector name that `wlr-randr` shows:

   ```
   [display]
   output = "HDMI-A-1"
   idle_off_seconds = 600
   ```

   Check that the display sleeps, that a touch wakes it, and that this first touch does nothing
   else. If a touch does not wake it, remove `idle_off_seconds` over SSH and restart.
5. **Pushed pop-ups.** Make the changes H3, H5 and H6 first (H6: the panel was written for Browser
   Mod 3.4.1). Stop the kiosk: two displays must never use one Browser Mod id at the same time.
   Set the id, which must already be registered, and add `HAPANEL_BRIDGE=on` to the
   `Environment=` line of `switches.conf`:

   ```
   [bridge]
   browser_id = "<id>"
   ```

   **An id of its own, registered by the panel (UNVERIFIED on a real Browser Mod).** The panel
   can register its id itself, so the kiosk's id is not needed. Registering adds a browser, a
   device and about a dozen entities to Home Assistant, so it needs `HAPANEL_READONLY=0` in
   `switches.conf` as well as `HAPANEL_BRIDGE=on`. Pick a new id of lowercase letters, digits
   and underscores only (`<id>` stands for it here), since it becomes part of the entity ids,
   such as `light.<id>_screen`. Then set both keys and restart hapanel:

   ```
   [bridge]
   browser_id = "<id>"
   register = true
   ```

   Check by hand: `sudo journalctl -u hapanel -b` shows
   `bridge: registered the browser id in Browser Mod`, and the id is listed under Registered
   Browsers in Browser Mod's panel in Home Assistant with its entities available. A line that
   starts with `bridge: not registering` says why it did not: read-only, or an id of another
   shape. `register is locked` means that Browser Mod's "Lock register" setting is on; the
   panel honors it. Turn `light.<id>_screen` off and on once and watch the wall. The Home
   Assistant helpers that name a browser, `input_text.console_browser_id` for the screen light
   and `input_text.broadcast_browsers` for the broadcasts, still hold what they held: change
   them to `<id>` only if the wall should take those, and note the old values first.

   To undo it, set `register = false` (or remove the line), restart hapanel, delete the browser
   under Registered Browsers in Browser Mod, and put the old values back in the two helpers.
   The panel registers once per start, so a browser that is deleted while `register = true`
   comes back at the next restart. A version of the panel without this setting does not start
   with a `register` key in the file, so remove the key before you downgrade.

6. **Live video.** Install the suggested packages, then turn it on:
   `sudo apt install gstreamer1.0-gl gstreamer1.0-nice gstreamer1.0-plugins-bad gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-qt6 python3-gi gir1.2-gst-plugins-bad-1.0`,
   then `sudo cp /etc/hapanel/panel-live-video.conf.example /etc/systemd/system/hapanel.service.d/live-video.conf`.
   Open a camera pop-up. The journal shows `live video: starting`, `connected` and
   `first picture after N s`. "Live video unavailable" means that the still stayed; the journal
   says why. With live video off or failed, the still in a camera pop-up is fetched every 2 s
   (UNVERIFIED: the load of this on the Home Assistant host is not measured). While it plays,
   watch go2rtc and ffmpeg on the Home Assistant host. If together they stay above 15 percent of
   one core, remove the drop-in. Open at most one test pop-up a minute.
7. **Doorbell sound (Listen).** Do this after live video works, and set the speaker's volume low
   first. Install the tools with `sudo apt install gstreamer1.0-alsa alsa-utils`. Run
   `sudo aplay -L` and pick the speaker's name; for HDMI it is usually
   `default:CARD=vc4hdmi0` or `default:CARD=vc4hdmi1`. Test it with
   `sudo speaker-test -D default:CARD=vc4hdmi0 -c 2 -t wav -l 1`. Then add, with a camera that is
   in `[cameras] allowlist` too:

   ```
   [audio]
   cameras = ["camera.<doorbell>"]
   device = "default:CARD=vc4hdmi0"
   ```

   Remove the `#` from the two sound lines in
   `/etc/systemd/system/hapanel.service.d/live-video.conf` (a copy made before this feature does
   not have them: copy the example again). Open the camera's pop-up: the journal shows
   `live video: with sound`, and closing the pop-up ends the sound. `no sound:` or
   `the sound failed` says what is wrong; the picture stays either way. Sound makes Home Assistant
   run an extra ffmpeg, so watch its load again as in step 6.

The alarm keypad on the locked screen is `keypad = true` in the `[actions]` table. The same key
lets a control in a pop-up, or a lock tile, ask for the code of an alarm or a lock that wants
one. The code then crosses the network in clear text until Home Assistant is reached over TLS
(H10), so it is off. A lock that wants a code opens its pop-up from the tile while it is off.

## 8. Recovery screen (Sean-only, UNVERIFIED until run)

When the panel fails 5 starts in 300 s, systemd gives up on it. The wall then shows "Panel
restarting" and "If this stays, check the journal: journalctl -u hapanel". After 5 minutes
`hapanel-retry` clears the start limit and starts the panel, and the screen goes away. If the
panel fails again, the same happens again, for as long as it takes. A fixed package or
configuration is therefore picked up without a visit. To do it at once, run
`sudo systemctl reset-failed hapanel && sudo systemctl restart hapanel`; without `reset-failed`
systemd refuses the start, because the start limit also counts starts by hand. A panel that runs for about a minute before each crash never reaches the limit and
just keeps restarting.

To stop the panel while the recovery screen is up, name all three units:
`sudo systemctl stop hapanel hapanel-retry hapanel-recovery`. Stopping `hapanel` alone should
be enough (`PartOf=`), but that is UNVERIFIED for a unit that has already failed. If a running
panel hangs during a stop and systemd has to kill it, the text may show for a moment, but the
panel is not started again (UNVERIFIED). If the panel crashes or exits with an error during the
stop, the recovery does start: the same command ends it.

Try it once:

1. Make the panel fail. Create `/etc/systemd/system/hapanel.service.d/crash.conf`:

   ```
   [Service]
   ExecStart=
   ExecStart=/bin/false
   ```

   Then `sudo systemctl daemon-reload && sudo systemctl restart hapanel`.
2. Within a minute the text is on the wall, upright in the panel's rotation, and
   `systemctl is-active hapanel-retry hapanel-recovery` prints `active` twice. Before that,
   while the 5 starts are still going on, both must be `inactive`.
3. Wait 5 minutes: `journalctl -u hapanel -u hapanel-retry -u hapanel-recovery` shows 5 new
   starts of the panel and then the screen again.
4. Run `sudo systemctl stop hapanel`. After a few seconds `systemctl is-active hapanel-retry
   hapanel-recovery` must print `inactive` twice, and the panel must still be down 6 minutes
   later. Also stop a healthy panel once, after step 5: the recovery must not start.
5. Clean up: `sudo rm /etc/systemd/system/hapanel.service.d/crash.conf`, then
   `sudo systemctl daemon-reload && sudo systemctl reset-failed hapanel` and
   `sudo systemctl start hapanel`.

Rollback: `sudo systemctl mask --now hapanel-retry hapanel-recovery`. The panel then stops for
good at its start limit and leaves an empty screen, as before. Undo:
`sudo systemctl unmask hapanel-retry hapanel-recovery`.

## Reading the panel's stop and screen lines

`hapanel panel` logs one INFO line, `screen main`, `screen limited`, `screen locked` or
`screen nodata`, each time the screen changes. Wait for `screen main` to know the full
screen was reached. `SIGTERM` (or Ctrl-C) ends the panel with exit code 0 after it stops
its runtime. Under a Wayland platform the window asks for full screen; that is UNVERIFIED
until M0.9, and the rollback is section 5.
