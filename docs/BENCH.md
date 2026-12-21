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
   printf 'Types: deb\nURIs: https://trooperthorn.github.io/ha_native_panel/\nSuites: trixie\nComponents: main\nSigned-By: /usr/share/keyrings/hapanel-archive-keyring.gpg\n' | sudo tee /etc/apt/sources.list.d/hapanel.sources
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
  from `config.toml`. Undo: `sudo rm /etc/hapanel/labwc-output.sh`, then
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

## Reading the panel's stop and screen lines

`hapanel panel` logs one INFO line, `screen main`, `screen limited`, `screen locked` or
`screen nodata`, each time the screen changes. Wait for `screen main` to know the full
screen was reached. `SIGTERM` (or Ctrl-C) ends the panel with exit code 0 after it stops
its runtime. Under a Wayland platform the window asks for full screen; that is UNVERIFIED
until M0.9, and the rollback is section 5.
