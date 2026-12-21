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

## 4. Panel session files (manual, Sean-only, UNVERIFIED until M0.9)

The package installs `hapanel-session.service`, `/etc/hapanel/labwc/` and
`/etc/pam.d/hapanel-session` but enables and starts nothing, so an `apt upgrade`
leaves a running shadow as it is and `getty@tty1` untouched. Starting the session
unit stops `getty@tty1` (`Conflicts=`). These steps are only for the bench Pi,
and only after M0.9 has shown the session design works.

1. Output and rotation. Copy
   `/usr/share/doc/hapanel/examples/labwc-output.sh.example` to
   `/etc/hapanel/labwc-output.sh`, set the connector name and transform. Rotation
   comes from this file and not yet from `config.toml`. Rollback:
   `sudo rm /etc/hapanel/labwc-output.sh`.
2. Optional logind drop-in. Copy
   `/usr/share/doc/hapanel/examples/logind-hapanel.conf.example` to
   `/etc/systemd/logind.conf.d/hapanel.conf` and restart `systemd-logind` from a
   console you can leave. Rollback: remove that file and restart
   `systemd-logind`.
3. Optional touch rule. Copy
   `/usr/share/doc/hapanel/examples/udev-touch.rules.example` to
   `/etc/udev/rules.d/70-hapanel-touch.rules`, put in the real ids, then
   `sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=input`.
   Rollback: remove the file and run the same two commands.
4. Start the session by hand to try it: `sudo systemctl start hapanel-session`.
   Read `journalctl -u hapanel-session -b` and `loginctl list-sessions`.
5. The panel unit (`hapanel.service`, UNVERIFIED until M0.9). The package
   installs it without enabling or starting it. Copy
   `/etc/hapanel/panel-ha-address.conf.example` to
   `/etc/systemd/system/hapanel.service.d/ha-address.conf` (create the
   directory), put in the Home Assistant address, run `sudo systemctl
   daemon-reload`, and set `[ha] url` in `/etc/hapanel/config.toml` to the same
   IP literal. Starting it stops `hapanel-shadow.service` (`Conflicts=`) and
   starts the session, which stops `getty@tty1`; try it by hand with
   `sudo systemctl start hapanel` and read `journalctl -u hapanel -b`. Enable
   it only after that works: `sudo systemctl disable hapanel-shadow` first, since
   `hapanel-set-token` refuses while both are enabled. Rollback:
   `sudo systemctl disable --now hapanel`, `sudo systemctl stop hapanel-session`,
   `sudo systemctl start getty@tty1`, `sudo systemctl enable --now
   hapanel-shadow` if the shadow was in use, and
   `sudo rm -rf /etc/systemd/system/hapanel.service.d && sudo systemctl daemon-reload`.
6. Rollback of the session: `sudo systemctl stop hapanel-session` and
   `sudo systemctl start getty@tty1`. Nothing was enabled, so a reboot also
   returns to the normal login. Never edit the boot command line or
   `config.txt` for this.

## Reading the panel's stop and screen lines

`hapanel panel` logs one INFO line, `screen main`, `screen limited`, `screen locked` or
`screen nodata`, each time the screen changes. Wait for `screen main` to know the full
screen was reached. `SIGTERM` (or Ctrl-C) ends the panel with exit code 0 after it stops
its runtime. Under a Wayland platform the window asks for full screen; that is UNVERIFIED
until M0.9, and rollback is simply stopping the panel.
