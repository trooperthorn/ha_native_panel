# hapanel architecture

This document condenses the conceptual plan (`PLAN.md`, dated 2026-12-13) for implementers. Each part cites the plan section it comes from, for example "(PLAN.md 4.10)". Where the plan marks a claim UNVERIFIED, this document does too. No figure here has been measured on a Raspberry Pi: every performance number is a target, not a result. Nothing in this repository has been run on a panel yet.

hapanel replaces Chromium on one wall display with a native Qt Quick panel on a Raspberry Pi 4. The tablets keep Browser Mod and the Home Assistant frontend (PLAN.md summary).

## Labels used in this document

Security controls carry one of these labels (PLAN.md "How to read this plan"):

- Enforced (HA): Home Assistant, the ELK panel or a HA integration refuses the action whatever the panel does.
- Enforced (Pi OS): the kernel, systemd or file permissions on the Pi refuse it, even if the panel application is compromised.
- Enforced (app): one code path in the panel application refuses it. This holds against a person at an intact panel. It is cosmetic against anyone who holds the HA token or a shell on the Pi.
- Cosmetic: it changes only what is shown, or a touch, a monitor button or a token holder undoes it.
- Enforced (physical): it holds whatever the software does. Only the speakerphone hardware mute carries it.
- Operational: a control that refuses nothing and exists for operations only. It is not counted as a security control.

Ids such as C18 refer to the Controls register at the end of this document. Ids H1 to H16 (with H2b), D1 to D29, U1 to U50 and K1 to K19 refer to the plan's Home Assistant host changes, decisions, unverified register and risks. R1 to R10 are the requirements.

## Isolation switches

These environment variables keep development and tests away from production. `hapanel.engine.switches.Switches.from_env` reads and validates them. Any value outside the table raises `ValueError` naming the variable (a URL's value is never echoed, because it could carry userinfo). Unset is safe (PLAN.md D30): read-only on, actions, bridge and media off. The production unit sets each one explicitly.

| Variable | Accepted values | Unset means | Meaning |
|---|---|---|---|
| `HAPANEL_READONLY` | `0`, `1` | `1` | No service calls at all. The panel reads state and sends nothing that changes Home Assistant. This meaning is this repository's definition; PLAN.md names the switch without defining it. |
| `HAPANEL_ACTIONS` | `on`, `off` | `off` | `off`: actions are logged and never sent. PLAN.md defines it only as "log only"; the exact behaviour here (the gate logs the call and sends nothing) is this repository's definition. |
| `HAPANEL_BRIDGE` | `on`, `off` | `off` | `off`: no Browser Mod bridge; the panel does not connect to Browser Mod and takes no pushed pop-ups. |
| `HAPANEL_MEDIA` | `on`, `off` | `off` | `off`: no camera or WebRTC traffic: no stills requests, no `camera/webrtc/*` commands, no pipelines. |
| `HAPANEL_HA_URL` | printable ASCII only (no spaces or control characters), lowercase `ws://` or `wss://`, an IPv4 or IPv6 literal host that is not unspecified, multicast or IPv4-mapped, optional port that is neither empty nor 0, path exactly `/api/websocket`, no userinfo, no query, no fragment | unset: the `config.toml` `[ha] url` is used (same rule); with neither set the engine does not connect | The Home Assistant address (C11: hostnames are refused). When set it wins over `config.toml` (PLAN.md D32); `hapanel.engine.config.resolve_ha_url` logs which source it used and never the url. The rule lives in `hapanel.engine.ha_url.ha_url_problem`, shared by the switch and the config. PLAN.md's rule ("Next steps", phase 2) is that tests may point it only at the dev HA, and (4.10 item 3) that failure tests never run against production. This repository's wording of that rule: it may point only at a fake server on 127.0.0.1 inside a test, or at the disposable development Home Assistant in WSL that PLAN.md "Next steps" describes, and never at the production Home Assistant host. |

The test suite enforces the loopback rule: an autouse guard in `tests/conftest.py` patches socket connect (and each asyncio loop's `sock_connect`, which the Windows proactor loop uses instead) so any connection to a peer outside 127.0.0.0/8 and `::1` fails the test. It also patches `socket.getaddrinfo` (which asyncio's `loop.getaddrinfo` calls), so a test may resolve only `localhost`, None and IP literals and never sends a DNS query, and `socket.socket.sendto`, so unconnected UDP to a non-loopback peer fails too; a test asserts `aiodns` is not installed. The guard is function-scoped, so it does not cover session- or module-scoped fixtures, import time or child processes (`tests/netguard.py` lists the current ones, which open no sockets). Tests marked `devha` may also reach the single address in `HAPANEL_DEVHA_URL`; that marker is deselected by default and never runs in CI.

`hapanel.engine.config.load_config` reads `/etc/hapanel/config.toml` (stdlib `tomllib`; PLAN.md 3.2). Tables: `[ha]` `url`, `tls_pin` (`sha256:` plus 64 hex, shape only); `[display]` `output`, `rotation` (0, 90, 180, 270); `[touch]` `ids`; `[offline]` `limited_after_seconds` (a positive integer or `"never"`, default 600, D12); `[bridge]` `browser_id`; `[cameras]` `allowlist` (`camera.*` ids); `[actions]` `confirm` and `pin` entity-id lists and a `remap` table whose targets must be `input_button.*` (shape only until H9). Unknown keys, unknown tables and wrong types are errors. Every bad key is collected into one `ConfigError` that names keys and never values. There is no token key: `read_token` reads `$CREDENTIALS_DIRECTORY/hapanel-ha-token` once, strips one trailing newline, and refuses an unset variable, a missing file, empty content and multi-line content, without ever putting the token or its path in an error or a log line.

No test and no agent ever contacts the production Home Assistant host (PLAN.md 4.10 item 3, 14.1, Next steps). That host is also the house DNS server and the IoT VLAN gateway. Every auth-failure, ban-threshold and malformed-token test runs against a disposable Home Assistant with a low `login_attempts_threshold`, never against production (PLAN.md 4.10). The switches follow the staged-build mapping in the plan's "Next steps" (phase 2).

## 1. Stack (PLAN.md 2.1, 2.4)

| Layer | Choice |
|---|---|
| Engine language | Python 3.13 from Debian trixie. The engine imports no Qt, so it runs headless, in CI and in WSL. |
| UI toolkit | Qt 6.8.2 Qt Quick and QML from Debian, driven through Debian's PySide6 packages (`python3-pyside6.qtquick`, `python3-pyside6.qtqml`). |
| Charts and gauges | Qt Quick Shapes. Qt Graphs is not used, because it is GPLv3 only. |
| Icons | Material Design Icons webfont. |
| Media | GStreamer 1.26.2 through PyGObject: `webrtcbin`, `rtph264depay`, `h264parse`, `v4l2h264dec`, `glupload`, `qml6glsink`. `qml6glsink` accepts only GL memory, so `glupload` sits between decoder and sink. |
| Display | labwc 0.20.2 from the Raspberry Pi archive, with the app as a Wayland client. Qt `eglfs_kms` is the M0 alternative (decision D5). |
| Audio | PipeWire 1.4.2 as session services of the panel user. |
| WebSocket and HTTP | `python3-aiohttp` from Debian (3.11.16-1+deb13u1). It carries open no-DSA CVEs (security-tracker.debian.org/tracker/source-package/python-aiohttp); the engine uses it only as a client to one IP-literal Home Assistant, and whether any of them reaches the client path is UNVERIFIED. |
| Markdown | `python3-markdown-it` from Debian, with HTML tokens passed to an allowlist tokenizer. |
| PIN hashing | `python3-argon2` (Argon2id). |

Operating system: Raspberry Pi OS Lite 64-bit trixie (Debian 13.8 base with the Raspberry Pi kernel and archive), because the Pi 4 H.264 hardware decoder exists only in the Raspberry Pi kernel tree (PLAN.md 1.2).

**Dependency rule.** Runtime dependencies come only from the Debian and Raspberry Pi archives, never from pip. This repository therefore declares no runtime dependencies in `pyproject.toml` yet; later slices add them at Debian trixie's versions. The PyPI PySide6 wheel is rejected because it bundles its own Qt and cannot share a process with Debian's `qml6glsink`. Test-only tools (pytest, Hypothesis, Node for the decluttering oracle) live in CI and never ship (PLAN.md 2.1). ruff and mypy are this repository's additions to that list; the plan does not name them.

**Patch reality (device check 2026-12-13, PLAN.md 2.4).** Qt gets no security fixes in trixie. Debian's GStreamer security fixes for the base and bad plugins do not reach the Pi until Raspberry Pi rebuilds them. webrtcbin accepts an SDP answer with no fingerprint (CVE-2026-14935). Debian's python3.13 has no frame pointers, so `perf` cannot resolve Python frames. Do not use trixie's `golang-1.24` if a component is ever written in Go.

**QML modules are separate packages (PLAN.md 2.4).** The `.deb` must depend on `qml6-module-qtquick`, `qml6-module-qtquick-shapes`, `qml6-module-qtquick-controls` and `qml6-module-qtquick-layouts` (the UI uses Qt Quick Controls and Layouts, confirmed by Sean on 2026-12-13), and on `qt6-wayland`. It must never depend on `qml6-module-qtquick-vectorimage`, which has two open CVEs in trixie. The app sets its Controls style explicitly in `qtquickcontrols2.conf`, because the package defaults to Fusion on Linux. The video item registers at run time, so the app creates a `qml6glsink` element before it loads its QML.

**Fallback (PLAN.md 2.2).** If M0 shows that Debian's PySide6 or `qml6glsink` does not work in a PySide6 process, the engine stays in Python as its own process and a small C++ Qt host takes the UI and media, talking to the engine over a Unix socket. Because the engine contains no Qt, that costs code, not redesign.

## 2. Process and threads (PLAN.md 3.1)

Release 1 is one Python process under systemd, with three kinds of thread:

- The GUI thread (Qt main, GLib dispatcher) holds the QML scene, one `EntityProxy` per live entity, the pop-up router, the lock layer, the media control (pipelines and bus) and touch handling.
- The engine thread (asyncio) holds `ha.conn`, `ha.auth`, `ha.store`, `ha.templates`, `ha.history`, `ha.stills`, the importer, `actions.gate`, the bridge, the layer resolver and `health`.
- Other threads: the Qt render thread (scene graph, GL), GStreamer threads (webrtcbin, depay, decoder, upload) and a bounded stills decode worker.

The systemd layout: `hapanel-session.service` runs labwc as user `hapanel` in a logind session; `hapanel.service` runs the app after it; `hapanel-recovery.service` is the `OnFailure` target and shows a static screen holding no token.

**Threading rules (PLAN.md 3.2).** The engine thread owns all network I/O. The GUI thread owns every QObject. They exchange immutable values through Qt queued signals only. GStreamer pipelines are controlled from the GUI thread's GLib main context. That PySide6 on Debian uses the GLib event dispatcher is UNVERIFIED (M0.5). Long work (the initial snapshot parse, registry lists, import) runs in the engine thread or a worker, never in the GUI thread.

**Why one process (PLAN.md 3.3).** It is the smallest thing that can be measured on the Pi in M0 and shipped by one maintainer. Its cost is that a media parser bug runs in the same address space as the token. Four mitigations: the panel user is non-admin and `local_only` (C1, C2), the kernel confines the process to the HA host's address (C9), media sources are HA's own go2rtc over DTLS-SRTP (C37), and the split in section 4 lands before the microphone does.

## 3. Modules and the data each owns (PLAN.md 3.2)

| Module | Thread | Data owned | Stored where |
|---|---|---|---|
| `config` | engine | HA address (IP literal), TLS pin, output name, rotation, touch ids, offline policy, action remap table, the Browser Mod browser id, the camera allowlist | `/etc/hapanel/config.toml`, root-owned, read-only to the app. Invalid values stop startup and name every bad key. |
| `ha.conn` | engine | The token, the socket, message ids | Token read once from `$CREDENTIALS_DIRECTORY`. It never crosses to the GUI thread, QML or GStreamer. In one process this is code structure, not a security boundary (C48). |
| `ha.auth` | engine | Authentication-failure latch | `/var/lib/hapanel/auth-latch.json` (token hash prefix and time; atomic write, fails closed if unreadable; also reads the JWT `exp` locally for the 30-day banner) |
| `ha.store` | engine | Entity states with scrubbed attributes | Memory only. Replaced, never merged, on reconnect. |
| `ha.registries` | engine | Entity, device, area, floor and label registry entries (frozen, parsed from the `config/*_registry/list` results; malformed entries skipped and logged by id) and the `Registries` bundle with lookups by id | Memory only. Replaced, never merged, on reconnect. |
| `ha.templates` | engine | `render_template` results for T1 to T4 | Memory |
| `ha.history` | engine | Statistics and history series | Memory |
| `ha.stills` | engine plus worker | Latest JPEG per camera, decoded image | Memory |
| `importer` | engine, on demand | Raw dashboard config, typed model, coverage report, last good model | `/var/lib/hapanel/model.json`, `coverage.json`. Holds no secrets. |
| `actions.gate` | engine | Allowlist, deny list, rate counters, PIN attempt counter | Counters persisted in `/var/lib/hapanel/` |
| `bridge` | engine | Browser Mod session, pop-up queue | Memory |
| `layer` | engine | Content layer and power state; last known `console_state` | `/var/lib/hapanel/layer.json` |
| `health` | engine | Watchdog notification, memory and reconnect counters | Journal |
| `ui.*` | GUI | QObjects, QML items, proxies | Memory. Receives immutable snapshots only. |
| `media.*` | GUI plus GStreamer | Pipelines, the warm decoder | Memory. Signalling is relayed by the engine; media code never sees the token. |

Package mapping in this repository: `hapanel.engine` holds the engine modules and imports no Qt; `hapanel.ui` holds the Qt Quick UI; `hapanel.media` holds the GStreamer pipelines. `tests/test_engine_has_no_qt.py` enforces the no-Qt rule with an AST scan that rejects `PySide6`, `shiboken6`, `PyQt5`, `PyQt6` and `gi` anywhere under `src/hapanel/engine` (PLAN.md 3.4, Next steps).

## 4. The staged split (PLAN.md 3.4)

| Stage | When | Processes | Gate |
|---|---|---|---|
| SPLIT-0 | Release 1 | `hapanel` (engine, UI, media) | M0 passes |
| SPLIT-1 | P-a, after cut-over and before Talk | `hapanel` (engine, UI) and `hapanel-media` (GStreamer only, no credential, own unit) | M0.6 shows `unixfdsink` to `unixfdsrc` keeps frames as dmabuf at acceptable CPU cost |
| SPLIT-2 | P-g, optional | `hapanel-engine` (token, network), `hapanel-ui` (no network, `IPAddressDeny=any`) and `hapanel-media` | Sean's choice after SPLIT-1 |

The engine contains no Qt from the first commit, which keeps SPLIT-2 a packaging and IPC change rather than a rewrite.

## 5. Home Assistant connection layer (PLAN.md 4)

**Identity (4.1).** A dedicated, non-admin HA user with `local_only` set, created by Sean (H1). `local_only` is enforced at every WebSocket authentication and every Bearer HTTP request, so a copied token does not work through the cloud relay or from a public address. It still works from any private, loopback or link-local source that can reach HA. After `auth_ok` the engine asks `auth/current_user` and refuses to run if `is_admin` is true. The HA host is configured as an IP literal, not a name (C11). Transport is `ws://<ha-ip>:8123/api/websocket` at first and `wss://` after H10. The token is a long-lived access token with a 180-day lifespan; the engine reads its `exp` claim locally without verifying the signature, shows a banner from 30 days before expiry and writes a daily journal warning.

**Startup sequence (4.2).**

1. Before any network I/O: load `config.toml`, the last good model and the last known layer. Draw LOCKED if the last known `console_state` was locked, otherwise LIMITED. Never draw FULL before HA has answered.
2. Read the auth latch. If it names the current token's hash, stay on the "token rejected" screen and make no connection.
3. Connect with a 10 s timeout. On `auth_required`, send `auth` within 10 s. On `auth_invalid`, latch and stop.
4. Send `supported_features` with `coalesce_messages: 1` as message id 1. Ids are integers, strictly increasing, never 0, and restart at 1 on every connection.
5. `auth/current_user` (admin self-check), then `get_config` for time zone and units. The time zone is HA's and is logged at startup.
6. The entity, device, area, floor and label registry lists, `frontend/get_translations`, `frontend/get_themes`, and one unfiltered `get_states` snapshot. Nothing can be expanded before these arrive.
7. `lovelace/config` with no `url_path` and `force: false`, then import (section 6).
8. `subscribe_entities` with `entity_ids` set to the model's references, the candidate sets of every auto-entities filter and `for_each` selector, plus the control set (`input_select.console_state`, `timer.console_override`, the ELK area, the threat test boolean, the camera allowlist).
9. `subscribe_events` for `lovelace_updated`, `themes_updated` and the registry `*_registry_updated` events. A registry event re-fetches that registry, re-imports and re-subscribes.
10. `render_template` subscriptions for templates T1 to T4.
11. If the bridge is enabled: `browser_mod/connect`, then `browser_mod/update` with the real screen state.
12. Statistics, history, energy, weather forecast and calendar fetches.
13. Application `ping` every 30 s with a 10 s pong timeout.

**Connection client (`hapanel.engine.ha.conn`, PLAN.md 4.2, 4.8).** `HAConnection(url, token, latch, session_factory, clock)` is one socket; a reconnect builds a new one, so ids restart at 1. `connect()` wraps `ws_connect` and the wait for `auth_required` in `asyncio.timeout(10)` (aiohttp's own `timeout` argument is not a connect timeout) and passes `max_msg_size=0`; it sends `auth` within another 10 s. `auth_invalid` calls `latch.latch(token, clock())` and raises `AuthInvalid`. Then `supported_features` is id 1 and `auth/current_user` is id 2; `is_admin` or `is_owner` raises `AdminTokenRefused`. A JSON-array frame is split and dispatched in order. `send_command` returns the result or raises `CommandError` carrying HA's code; at most 8 are outstanding, and a ninth waits. `subscribe` registers its callback under the id before sending, so an event in the same frame as the result is not lost, and an error result removes it. `ping` has its own ids outside the cap, resolves on a message of type `pong`, and runs every 30 s with a 10 s timeout (both injectable); a missed pong closes with reason `ping_timeout`. The token is held privately and appears in no log line, exception text or repr. A refused upgrade raises `HandshakeError` with `status` set to the HTTP status. The store is `ha.store`, below.

**Reconnect supervisor (`hapanel.engine.ha.supervisor`).** `ConnectionSupervisor.run()` builds a new `HAConnection` per attempt and reports `ConnState` (CONNECTING, CONNECTED, RECONNECTING, LATCHED, BANNED, ADMIN_REFUSED) through a state callback. The injected sleep runs before every attempt: 0, 1, 2, 3, 4 s, then 5 s, reset only after a connection has stayed up for `STABLE_SECONDS` (10 s, injected monotonic clock); an earlier drop counts as a failure. The latch is checked after the sleep and before each attempt: a latched token gives LATCHED and no connection. `auth_invalid` ends in LATCHED and `AdminTokenRefused` in ADMIN_REFUSED, each with no retry. An HTTP 401 on the upgrade latches the token and ends in LATCHED with no retry, because HA counts every 401 toward its IP ban. If the latch write fails (on `auth_invalid` or a 401), the error is logged by type and the supervisor still ends in LATCHED, for this process only: nothing is stored, so after a restart the token is tried once more (one failed login per restart) until the latch file can be written. A 403 on the upgrade gives BANNED and a retry every 300 s with a warning log line; any other error, close or ping timeout uses the normal backoff. An optional `on_connected` coroutine runs after each successful connect (subscriptions go there); an error it raises is logged by type and the supervisor reconnects with the normal backoff. A `CommandError` that ends a session logs HA's error code (at most 64 characters), other connection errors only their type. `stop()` ends the loop and closes the live connection.

**Reconnect (4.3).** Any close, error or missed pong starts a reconnect, except a 403 on the upgrade, which means the address is banned (see IP-ban avoidance below). Backoff is 0, 1, 2, 3 and 4 s, then 5 s. Connection failures do not count toward the IP ban; only `auth_invalid` and HTTP 401 do. While disconnected, values stay on screen with a "reconnecting" marker. After `auth_ok`, steps 4 to 12 run again with new ids. The new snapshot replaces the store; it is never merged. The engine diffs old and new and emits changes only for entities that differ.

**Entity store (4.4).** Applies the `a`, `c` and `r` messages of `subscribe_entities`, including the `+` and `-` attribute deltas. Each entity is an immutable record. Scrubbing at ingest: the `access_token` attribute of camera entities is dropped, and an `entity_picture` that carries a token query string is replaced by a flag (C35). Attributes are never logged; logs carry entity ids and state lengths only, with token-shaped strings redacted. Implemented in `hapanel.engine.ha.store`: `EntityState` is frozen with an immutable attribute mapping (nested dicts and lists are frozen too); `EntityStore.apply(event)` returns a list of `Change(entity_id, kind, changed_attribute_keys)`, one per entity that actually changed. In `a` and snapshot records a missing `lu` equals `lc`; in a `+` delta `lc` sets both times and `lu` alone moves only `lu`; `c` is a string or an object, and the context id changes only when the object holds `id`. `replace(snapshot)` swaps the store, keeps the snapshot's order and returns changes only for entities that differ or vanished. The flag attribute that replaces a tokenised `entity_picture` is `entity_picture_has_token`; a server-supplied attribute of that name is dropped. Malformed events and records, and changes for unknown entities, are logged by entity id only and skipped; `redact()` renders an event for logs with ids and state lengths.

**Entity session (`hapanel.engine.ha.session`, 4.3, 4.4).** `EntitySession(store, sink, entity_ids)` supplies the supervisor's `on_connected` and state callback. On each CONNECTED it sends `subscribe_entities`, with `entity_ids` when a non-empty set is configured; the ids are lowercased, de-duplicated and checked against Home Assistant's entity id rule when the session is built, so one bad id raises `ValueError` before any connection and never reaches HA's all-or-nothing subscribe. An empty or absent set subscribes unfiltered and logs that. The first event of each subscription goes to `EntityStore.replace()` and later ones to `apply()`; a first event without an `a` object is ignored. `on_connected` stays pending until the socket closes, so the subscription id is dropped and `is_stale` turns true at the drop, not at the next attempt. `is_stale` is true while not CONNECTED and until the new snapshot is applied; values stay in the store meanwhile. `ChangeBatcher` hands lists of `Change` to a `ChangeSink` (`on_changes(changes)`) at most once per 16 ms with an injected clock and sleep: the first change after an idle period goes out at once, later ones wait out the rest of the window. Per entity the window keeps one Change: changed keys are unioned, add then remove is a remove, remove then add is an add. A Change names the entity and the consumer reads the latest value from the store. A sink that raises is logged and does not stop later batches; `close()` delivers what is pending.

**Per-entity dispatch (4.5, 6).** The GUI holds one `EntityProxy` QObject per entity that a live widget references, created and destroyed by reference count. Its `state` is a Qt property; its attributes are a `QQmlPropertyMap`, so one changed key fires only that key's signal. The engine posts a batch to the GUI thread at most once per 16 ms, latest value per entity winning. Widgets bind only to their own proxies; there is no global `hass` object. Cost model: CPU work is proportional to the widgets bound to the entities that changed; GPU work is one full-frame composite per rendered frame, because Qt Quick has no dirty-region redraw. Targets (UNVERIFIED until M0): under 100 ms from socket receive to light on glass, frame under 16 ms, idle app CPU under 2 percent of one core.

**Subscriptions and requests (4.6).** States by `subscribe_entities`; dashboard by `lovelace/config`; templates by `render_template`; statistics by `recorder/statistics_during_period` (hourly at 20 minutes past, 5 minutes for `5minute` periods); the windrose by a periodic `history/history_during_period` (every 900 s), not `history/stream`, because the server drops a stream subscription when its 2048-entry queue overflows; weather by `weather/subscribe_forecast`; calendars by `calendar/event/subscribe`; stills by `GET /api/camera_proxy/<entity>` with a Bearer header, every 10 s; live cameras by `camera/capabilities`, `camera/webrtc/get_client_config`, `camera/webrtc/offer` and `camera/webrtc/candidate`.

**render_template (4.7).** One subscription per distinct template and variable set. T5 (Yamaha HTML) is dropped with its card; T6 (the card-mod rule) is evaluated locally. Server re-renders are rate-limited. `render_template` has no read filter for any user, so the result is untrusted text and is drawn only through the markdown allowlist.

**Backpressure (4.8).** HA disconnects a client when 4096 messages are queued, or when more than 1024 stay queued for 10 s. aiohttp rejects frames over 4 MiB by default, so the engine calls `ws_connect` with `max_msg_size=0` or a measured bound above the largest registry list and snapshot. The reader never waits on UI work; the queue to the GUI coalesces per entity; at most 8 commands are outstanding; registries and the dashboard are fetched once per connection and re-fetched only on the matching event.

**Dashboard reload rule (4.9).** On `lovelace_updated`, fetch with `force: false`. Never answer that event with `force: true`, which would make two clients trigger each other indefinitely. `force: true` is used only for an explicit operator refresh, at most once per 60 s, with the time of the last forced load persisted. Startup uses `force: false`. How the tablets react to a forced reload is UNVERIFIED (U22).

**IP-ban avoidance (4.10).** Every WebSocket `auth_invalid` after a well-formed auth message counts as a failed login at HA; so does every HTTP 401, including a `camera_proxy` request with a rejected Bearer header. At 10 failures HA writes a persistent ban to `ip_bans.yaml`, which only a hand edit on the production host lifts. A banned address gets HTTP 403 on every request.

1. Latch (C8). `auth_invalid` on the WebSocket, or a 401 on any HTTP request, sets a latch storing the SHA-256 prefix of the current token and the time, in `/var/lib/hapanel/auth-latch.json`. While the latch names the current token, the panel makes no connection and no HTTP request and shows "token rejected". Installing a new token clears it. The latch is a healthy state for the watchdog, so it never causes a restart loop.
2. No HTTP before `auth_ok`. `camera_proxy` requests start only after the WebSocket has authenticated on that connection.
3. Failure tests only on a disposable dev HA with `login_attempts_threshold` set low.
4. Ban detection. A 403 on the WebSocket upgrade is treated as "address banned": a "banned" screen with no data, a journal entry, and a retry every 5 minutes. The ban is per address, so the Chromium kiosk on the same address is blocked too.
5. Unban runbook (Sean only, a production change, waits on U35): back up the bans file, remove the panel's line, restart HA Core, confirm the panel reconnects within 5 minutes. Rollback is restoring the backed-up file and restarting.

**What the panel token can do (4.11).** The token is non-admin and `local_only`. At release 1 nothing at HA stops it from reading every entity, calling any non-admin entity service (locks, covers, `input_select.select_option` on `console_state`, `automation.turn_off`), running any automation through `automation.trigger`, starting any script, viewing every camera, reading the YAML of every dashboard, or driving Browser Mod (including running JavaScript in any registered browser and making browsers register themselves). H2, H2b, and after release 1 H8 and H9 narrow this; none holds while a browser where the HA frontend runs with Browser Mod installed is logged in as a user who can perform the action (D28, U45). The admin-only refusals (C1) fall to the same route.

## 6. Dashboard import pipeline (PLAN.md 5, R1)

**Source (5.1).** Live: `lovelace/config` over the authenticated WebSocket, with HA resolving `!include` and `!secret`. Offline (CI, the CLI, M1 tests): the panel's own YAML loader reads `ha-config/dashboards/` and `themes/`; it refuses `!secret` and reads no other path. A loader equivalence test compares the offline loader with HA's own `load_yaml_dict` from a pinned HA release on the same fixture tree. The panel never logs or caches raw dashboard config, only its hash.

**Offline loader (`hapanel.engine.importer.yaml_loader`).** `load_dashboard(root, relpath)` uses a `yaml.SafeLoader` subclass that follows annotatedyaml 1.0.2 (the version HA 2026.12 pins). `!include` is relative to the including file and reads only `.yaml` or `.yml` (stricter than HA); an empty file gives `{}`. The four directory tags match only `*.yaml`, prune names starting with `.`, skip `secrets.yaml` without opening it, sort files by name and list a directory's files before its sorted subdirectories (HA leaves subdirectory order to the filesystem). `include_dir_list` drops empty files, `include_dir_named` keys by file stem and maps an empty file to `{}`, `include_dir_merge_list` ignores non-lists and `include_dir_merge_named` ignores non-dicts. An empty tag argument is an error; duplicate keys log a warning (file and line) and the last wins. `!secret` raises `SecretRefused` naming file and line; `!env_var`, `!input` and every other tag are refused. Each resolved path must stay under the root after `resolve()`, otherwise `PathEscape`; a symlinked directory is never descended and one that escapes is refused. Include cycles and nesting beyond 32 are errors. Errors name the file and line and PyYAML's problem description, which can quote a short token from the file (an anchor, tag or escape character); dashboard content is never logged, only its SHA-256. `tests/test_loader_equivalence.py` loads the tree `tests/fixtures/equivalence/` with annotatedyaml 1.0.2's `load_yaml_dict` (dev extra, pinned like HA) and with `load_dashboard` and requires identical results, including tag and empty-file cases; the fixture keeps one subdirectory per directory because HA leaves subdirectory order to the filesystem. It also compares with the committed `tests/fixtures/dashboards.golden.json`, regenerated by `tools/ha_yaml_golden.py`, and checks that regeneration gives no diff. `!secret`, `!env_var` and `!input` are asserted as refused, not compared. CI installs `.[dev]`, so the live comparison runs on every push.

**Decluttering expander (`hapanel.engine.importer.decluttering`).** `expand_template(template, variables)` ports the fork's `template-engine.ts` as JSON text substitution: `JSON.stringify` is emulated by a recursive serialiser (`_stringify`) that uses `json.dumps` only for strings (no ASCII escaping), puts integer-like keys first, prints numbers as JavaScript does (NaN and infinities as `null`) and names non-string keys as `String()` does (`true`, `1` for 1.0, `null`); YAML dates and timestamps are written as ISO strings, as HA's JSON encoder sends them, and anything nested beyond the recursion limit (a variable, an expansion, a template body in `decluttering_templates`, or plain view content) is an ExpansionError record at the nearest map that holds it, not an abort; the output holds that input node itself, uncopied. The token pattern uses JavaScript's `\s`, and the replacement text follows `String.prototype.replace` (`$$`, `$&`, `` $` ``, `$'`). Numbers, booleans, objects and arrays replace only the quoted form, other values replace every occurrence unescaped, `null` becomes the text `null`, a fallback is kept verbatim and the caller beats the default. A hyphenated key is not a token. `find_template` searches `decluttering_templates`, then each view's cards, then its sections' cards, for a `custom:decluttering-template` card, and a template needs exactly one of `card`, `row`, `element`. `expand_dashboard(config)` returns a new config and a list of `ExpansionError` records (path, template, reason; never the YAML text). A failed card stays in place unchanged. `repeat` and `for_each` together with `repeat` are records; a `for_each` card alone is left for the for-each slice. A chain of template names threads through every nested expansion and refuses a cycle, which is stricter than the fork (it threads the chain only through a template whose whole content is a card). `tests/test_decluttering.py` holds the quirk table (with the hyphen row corrected) and a golden expansion of `tests/fixtures/decluttering/`.

**Structural for_each (`hapanel.engine.importer.for_each`).** `match_entities(spec, registries, states)` ports `for-each.ts` and `registry-lookup.ts`: candidates are the entity ids in `states` in its order; `area`, `floor` and `label` hold ids; fields AND, values OR, an empty list matches nothing. An entity's area is its own `area_id`, else its device's (only with a registry entry naming a device); the floor is the area's `floor_id`; labels are the entity, device and area labels united; `device_class` is read from the state's attributes; `exclude_states` skips a non-empty state. `exclude` is `/x/` (unanchored regex search) or a glob (`. + ^ $ { } ( ) | [ ] \\` escaped, `*` becomes `.*`, `?` stays a quantifier, anchored). The variables are entity, name, area, floor, label and domain; the name falls through registry name, `friendly_name`, `original_name`, device `name_by_user`, device `name`, entity id on None only (an empty string stops the chain) and the rule that supplied it is recorded, never the value. `sort_by` name, area or state is stable and uses `collation_key`, an emulation of an en-US `localeCompare` (whitespace, punctuation in ICU order, symbols, digits, letters; case and accents as tie-breakers; digits not numeric). `group_by: area` groups by area name else "Ungrouped", first-seen order. `expand_for_each(spec, template, registries, states, variables)` expands in two phases; explicit variables beat match variables, which beat template defaults. Phase one is text-exact for template-authored values: it runs the fork's text engine (`expand_template` with `keep=`) once with the explicit variables and the defaults, leaving every match-variable token that no explicit variable names, so defaults, explicit values and fallbacks expand exactly as the fork does, quirks included; it runs only when there is at least one match. Phase two is structural for the for_each (match) values (C17): per match, the remaining tokens are filled in the parsed result, in string values and in map keys, one pass, never as text, so a device-supplied value holding quotes, braces or a token adds no keys and is not expanded again. A string that is one token takes the value as it is; a token inside a longer string or a key takes only a string or null. Each map is rebuilt as JSON.parse builds it (a repeated key keeps its first place with the last value; integer-like keys first). It returns the cards (with entity id and name rule), the groups and `notes`, fixed texts recording an unknown `sort_by` or `group_by`, which are ignored as the fork ignores them (unsorted, one group). Deliberate differences from the fork: `exclude_states` as a single string counts as one state; a non-string selector value or an invalid regular expression (Python `re`, not JavaScript's dialect) is an ExpansionError. Gap for the model slice: wiring `for_each` cards found by `expand_dashboard` to this function, nested decluttering inside the expanded cards, and mapping `group_by` layout, `columns` and `empty_message` into the intermediate model. `tests/test_for_each.py` covers each filter, the name chain, the quirks, sorting, grouping, C17 and a Kitchen-like fixture.

**Decluttering oracle (5.2).** `tools/oracle/declutter_oracle.mjs` imports the fork's real `template-engine.ts` from `DECLUTTERING_SRC`, reads `{template, variables}` cases as JSON on stdin and writes `{ok}` or `{error}` per case on stdout. `tools/oracle/ts_types_hook.mjs`, registered with `node --import`, rewrites the engine's `import { ... } from './types'` to `import type { ... } from './types.ts'` in memory so Node's type stripping can load it; no fork file is modified or copied. `tests/test_decluttering_oracle.py` runs it once per group with a timeout and requires the same result as `expand_template` for every case in `tests/fixtures/decluttering_cases.json` (the quirk table and realistic templates), for every template in `tests/fixtures/decluttering/`, and the same error where the expanded text is not valid JSON; error messages are not compared. For `for_each` cases Python builds the match variables and the oracle receives `[...match variables, ...config variables]` as `decluttering-card.ts:242-243` does. A case whose supplied values hold a quote, a backslash, a control character or a `$$`, `$&`, `` $` `` or `$'` pattern instead asserts the expected difference, `error` or `differs`, and a check keeps that list equal to the values that hold such text. Numbers compare as doubles. A string in the card's own `variables` that holds such text counts the same way, because the text engine reads it as text too. Known differences kept out of the zero-diff table are pinned by their own cases, so they cannot change unnoticed: a non-map entry in `variables` (the fork reads `Object.keys` of a string; the port reports an error), a token in a map key and `$&` in a fallback (structural insertion leaves both literal). Fixing the oracle found one port bug: JSON text that adds an integer-like key now orders it first as `JSON.parse` does. Locally the tests skip with a reason when node or `DECLUTTERING_SRC` is missing; with `CI=true` they fail. CI checks the fork out at `b28095f` into `decluttering-card/` in the workspace (`actions/checkout` cannot place it beside the repository folder; ruff excludes that folder) and sets up Node 24; that is UNVERIFIED until the first CI run. Two Hypothesis tests marked `nightly` (deselected by default, `-m nightly`) compare generated templates and `for_each` names; `.github/workflows/nightly.yml` runs them on a schedule.

**Decluttering (5.2).** The panel ports the decluttering engine with its exact quirks, and applies text-exact parity only to Sean's own YAML. Every expanded card is re-validated against the card registry's schema. `for_each` values are inserted structurally, never by text substitution (C17). Names can come from devices, so a crafted name containing a quote could add keys under the text quirk. Whether any name the Kitchen `for_each` uses is device-supplied is UNVERIFIED (U24); the M2 shadow logs which precedence rule supplied each name, never the value. CI runs the real decluttering engine under Node as an oracle and requires zero diffs where `for_each` values contain no JSON-significant character; a nightly Hypothesis job compares both engines.

**Intermediate model (5.3).** A typed, immutable model: Dashboard, views, sections, CardNode (path, type, grid options, validated config, children, entity references, actions, visibility, class, reason), pop-up definitions by hash, and ActionSpec. Unknown keys are kept in a side table for the coverage report and otherwise ignored.

**Card registry (5.4).** Each card type maps to a QML component, a config schema, an entity extractor, an action extractor and one class: native, degraded (drawn natively with a stated gap), placeholder (a framed card naming the type and reason) or dropped. Release 1: the declarative types (tile, heading, clock, conditional, glance, weather-forecast, stacks, grid, gauge, picture-glance, entities) and markdown, picture-entity, statistics-graph, energy-usage-graph, bubble-card buttons and pop-ups, auto-entities (for the filters the Overview uses) and alarm-panel are native; calendar, bubble-card media-player, power-flow-card-plus, horizon-card, windrose-card, thermostat, humidifier, mini-media-player, universal-remote-card and alarmo-card are degraded (universal-remote-card falls back to a placeholder where a key has no readable service call); the two weatherwise-card instances are placeholders showing HA's hourly forecast (the radar cannot run without a browser engine, D17; a later native radar would need an egress exception or an HA-side proxy, and its NOAA WMS layer names, IEM availability and terms are UNVERIFIED, U41); decluttering-card is expanded at import; html-template-card (Yamaha) and the card-mod rule are dropped and rebuilt as native rules; the unreachable `#media_closet` pop-up is dropped.

**Card registry module (`hapanel.engine.importer.cards`).** `REGISTRY` is keyed by the exact config type string (33 keys: the 20 built-ins verified in frontend 20261125.5 `create-card-element.ts:20-114`, the 12 custom types and `custom:decluttering-template`, which is dropped as a definition only). `card-mod` is not a key; a `card_mod` option is recorded in `CardValidation.dropped_keys`. `CardClass` is native, degraded, placeholder or dropped; expanded is provenance on a node, not a class, so a `custom:decluttering-card` left in place by `expand_dashboard` is a placeholder carrying its ExpansionError reason. Any other type is a placeholder "unsupported type". `RegistryEntry(type, card_class, gap_text, schema, classify)`: `classify(fields)` refines the class for `custom:bubble-card` (button, slider and pop-up native, media-player degraded, anything else placeholder), `custom:universal-remote-card` (always a placeholder in M1) and `custom:auto-entities` (native only when every filter key is in the Overview set: domain, integration, attributes.device_class, state, entity_id, not, exclude, options, sort by name or state, card_param cards, entities or badges; otherwise a placeholder naming the first unsupported key). The schema mechanism is a hand-written `FieldSpec` (types, optional allowed strings, optional nested schema, required flag), with no dependency. `validate_card(config)` returns `CardValidation(fields, unknown_key_paths, errors, dropped_keys)`: `fields` holds schema-validated known fields only, `unknown_key_paths` holds key paths (`grid_options.future`) and never values, and errors name a key and the expected type, never the value. A wrong type or a missing required key on a known field makes `classify_card` return a placeholder with that reason. Common keys on every card are `type`, `grid_options` (columns int or "full", rows number or "auto", min and max columns and rows), the legacy `layout_options`, `visibility`, `disabled` and `card_mod`. Field names come from frontend 20261125.5 `cards/types.ts`. Schemas exist for the 13 declarative types, markdown, picture-entity, statistics-graph, energy-usage-graph, alarm-panel, calendar, thermostat, humidifier and every custom type except `custom:decluttering-card` and `custom:decluttering-template`, which are expanded or dropped before validation matters. A list field can carry an `item` schema (`FieldSpec.item`) so each element is validated alone: `sub_button[1].bogus` is an unknown key path and `sub_button[2]: expected map` an error. `custom:bubble-card` has one schema per `card_type` (`BUBBLE_SCHEMAS`, picked by `schema_for`): button and slider, pop-up (`hash` is required, so a pop-up without one is a placeholder with reason `invalid config: hash: required`) and media-player (`card_layout`, `hide.*_button`); a `hash` on a button is an unknown key. Each custom schema holds only the fields the release 1 rendering and the entity and action extractors read, and every other key is an unknown key path (`styles` on vertical-stack-in-card and universal-remote-card is card CSS and is not read). Field names of bubble-card, weatherwise-card, windrose-card and html-template-card carry the file and line of the local fork in a comment. vertical-stack-in-card, auto-entities, power-flow-card-plus, horizon-card, mini-media-player, universal-remote-card and alarmo-card have no local fork, so each of those comments is marked UNVERIFIED and names the public repository and, where the research records one, the tag (power-flow-card-plus v0.6.1, mini-media-player v1.17.0); the upstream source was not read. A type with no schema (the two decluttering types) validates the common keys only and records no unknown keys. `tests/test_cards.py` covers the table, the hooks, key-path-only recording with a sentinel value and bad-typed keys; `tests/test_card_schemas.py` gives every logic-port and custom type one valid config, one unknown key and one wrong type, and covers the pop-up hash and the sub_button elements.

**Coverage report and CI (5.5).** `hapanel import --report` writes one row per card node. CI in the ha-config repository (new infrastructure, built in M1) runs the offline import and fails if a new unsupported type appears or the number of placeholders rises. The node and entity counts of the two research reports disagree (219 and 171 versus 356 and 154) and must be reconciled by the M1 importer before any baseline is fixed (U23).

**Layout (5.6).** Geometry is a pure function: viewport width, `max_columns: 3`, a column minimum of 200 px and maximum of 500 px, 2 px gaps, 12-column section grids with 56 px rows, row-by-row placement. Golden rectangles are checked in CI; M3 requires every rectangle within 4 px of a dump Sean takes from a desktop browser. The CSS mechanism behind the row placement is UNVERIFIED (U26).

**Theme (5.7).** Variables come from `frontend/get_themes` live, or `themes/optimized.yaml` offline, into one QML theme singleton. The card-mod rule becomes local functions with the rule's own cases. Ignoring taps on unavailable cards is cosmetic. The theme mapping is re-checked on every HA upgrade.

**No markup generated from data (5.8).** Components are created only with `Component.createObject(parent, properties)` from the fixed registry. The panel never builds QML text and never calls `Qt.createQmlObject` (C15). Markdown goes to an allowlist tokenizer (`h1` to `h3`, `p`, `center`, `br`, `b`, `strong`, `i`, `em`, `ul`, `ol`, `li`, `code`, no attributes); everything else is literal text; `Text` items use plain-text format (C16). Every `Text` bound to HA data uses `Text.PlainText`, enforced by a CI lint, and a QML network access manager factory refuses every request (C55). Chart paths are built from finite, clamped numbers with `PathPolyline` or `PathLine`, never from SVG path strings (C56). State formatting has its own module with golden tests against the pinned frontend; whether the goldens can be generated by running the frontend formatter under Node is UNVERIFIED (U25).

**YAML-driven (5.9).** Layout lives only in Sean's YAML. The panel re-imports on `lovelace_updated` and on operator refresh, swaps the scene when the model hash changes, and keeps the last good model if an import fails.

## 7. Dispatch of one state change (PLAN.md 6)

A state change follows this path: HA event on the `subscribe_entities` subscription; the engine reader parses it; the store builds a new immutable record and the changed keys; the change joins the current batch; within 16 ms the batch is posted to the GUI thread as one queued signal; the GUI finds the `EntityProxy`, sets `state` and inserts the changed attribute keys; only the bindings that read those properties re-evaluate; the render thread re-synchronises dirty nodes and draws one frame, rotated for portrait by the GPU. The step targets in the plan (under 1 ms parse, under 1 ms apply, under 2 ms bindings) are UNVERIFIED until M0. If the full-frame composite proves too costly at the panel's resolution, the measured options are a lower clock tick rate, fewer animated items, and Qt Quick's software adaptation for non-video content.

## 8. Actions and the gate (PLAN.md 7, R5)

**Mapping (7.1).** `toggle` calls the domain's toggle service; `more-info` opens a native dialog; `navigate` opens a matching hash pop-up or switches imported views and is otherwise refused; `perform-action` and `call-service` make one service call with the target and data from the YAML; `url`, `fire-dom-event`, `assist` and anything unknown are refused at import and named in the coverage report.

**The gate (7.2).** All service calls pass through `actions.gate`, the single choke point.

- Allowlist: at import, every `(domain.service, target entity ids)` pair the YAML can produce is collected, and only those pairs are sent. A pushed pop-up may not add a pair. A fixed set of panel-native pairs is added: `input_boolean.turn_on` on `input_boolean.console_end_override` (only in the `owner_override` layer) and `alarm_control_panel.alarm_disarm` on `alarm_control_panel.elk_m1_area_1` (the lock keypad).
- Deny list, whatever the YAML says: `automation.*`; `script.console_*`; `input_select.select_option` on `input_select.console_state`; `homeassistant.*` services other than `turn_on`, `turn_off` and `toggle` on allowed entities; `update.*`; `browser_mod.*`; and any call whose target is `all`.
- Bounds: variable fields (brightness, set-point, volume, numeric input) are typed and clamped to the entity's own `min`, `max` and `step`.
- Rate limits: at most 5 calls per second per card and 20 per second in total. A touch contact held for more than 30 s is ignored.
- Remap table: after H9, `config.toml` can map a sensitive YAML action to pressing an `input_button` that an HA automation acts on.

Under `HAPANEL_READONLY` no call passes the gate. Under `HAPANEL_ACTIONS=off` the gate logs the call and sends nothing.

**Confirmation classes (7.3).** Ordinary (lights, fans, media, scenes): no guard. Confirm (garage cover, water shutoff valve and Phyn modes, EV charger, alarm arm): a confirmation dialog, which is cosmetic. PIN (locks, garage cover, water valve, EV charger, alarm arm, if D15 enables it): the local PIN. Code (alarm disarm): the ELK user code, validated by the ELK panel. Which lock and Alarmo entities require a code at HA is UNVERIFIED (U28).

**Enforced versus cosmetic (7.4).** Everything in 7.2 and 7.3 except the ELK code is Enforced (app): it stops a person at an intact panel and nothing else. Against the token, only what HA enforces holds: admin-only services are refused (C1); the ELK validates alarm codes (C22); H2 and H2b close two lock bypasses (C23); after P-c the custom group refuses entity services outside its allowlist (C27) and the `input_button` indirection lets automations apply conditions (C28). All of these that depend on the caller also fall to `browser_mod.javascript` in a browser logged in as a user with the right (D28, U45).

## 9. Media (PLAN.md 8, R4, R6)

**Transport (8.1).** Main-view camera tiles use stills from `/api/camera_proxy/<entity>` with a Bearer header. Live pop-ups at release 1 use HA core WebRTC signalling over the panel's WebSocket (`camera/webrtc/offer`) to go2rtc instance B. Talk after release 1 uses the WebRTC Camera proxy `/api/webrtc/ws` to go2rtc instance A, stream `doorbell_talk`. Rejected: go2rtc API or RTSP on the LAN, direct NVR RTSP, a Pi-local go2rtc. The client offers H.264 only, drops the STUN server HA returns and uses host candidates only, and the engine refuses any SDP answer with no `a=fingerprint` line before `webrtcbin` sees it (C37; whether go2rtc's answer passes webrtcbin's inverted check is UNVERIFIED, U49).

**Stills (8.2).** Reuse a still under 2 s old, refresh every 10 s, stop all HTTP on any 401 through the latch. Validation before decode (C36, C57): `Content-Type: image/jpeg` only; body at most 2 MiB; width and height at most 4096 read from the JPEG header before full decode; decode in the worker thread with a 2 s timeout and an explicit JPEG format, never by content sniffing; a failure shows the last good still with an age marker. Hidden, covered, LIMITED and LOCKED tiles stop polling.

**Decoder budget and the one-stream rule (8.3).** The Pi 4 H.264 decoder is rated at 1080p60. The share-by-load table in the plan (for example 4 tiles at 720p30 plus the doorbell pop-up at 134 percent) assumes linear sharing, which is UNVERIFIED (U4). Release 1 rule: stills on the grid, at most one live stream at a time. A doorbell pop-up takes priority; a person-detected pop-up queues behind it.

**Pop-up pipeline (8.4).** Show the latest still at once, then negotiate WebRTC and swap to live at the first decoded frame. Pipeline: `webrtcbin` (recvonly video, plus recvonly audio only for the doorbell Listen), then `rtph264depay ! h264parse ! v4l2h264dec capture-io-mode=dmabuf ! glupload ! qml6glsink`. One warm decoder is kept alive for the life of the process, sources switch upstream of it, and EOS is never sent into it (whether it accepts a source switch is UNVERIFIED, M0.8). If decoder creation fails, pop-ups fall back to stills with a marker and a reboot is scheduled for the night window. On LOCKED, LIMITED or DARK the sessions and source are torn down, not covered (C30).

**Load on the production host (8.5).** Only the doorbell offer includes audio. Whether HA's go2rtc skips the Opus transcode when the offer has no audio is UNVERIFIED (U31). Before pushed pop-ups go live (M5), Sean watches go2rtc and ffmpeg on the HA host read-only. Proposed stop rule: if go2rtc plus ffmpeg sustain more than 15 percent of one core per panel stream, pop-ups fall back to stills. Decoder churn soaks run against local files or a disposable go2rtc, never production. Any production pop-up test is capped at one per minute. `HAPANEL_MEDIA=off` removes all of this traffic.

**Talk (8.6), after cut-over.** Path through the WebRTC Camera proxy with the panel's Bearer header; non-admin users may name only plain stream names (Enforced (HA) only while `allow_unsafe_urls` is off, UNVERIFIED, U21); the proxy requires read access to all entities. Codec: offer PCMA/8000 only (negotiation UNVERIFIED, U38). Push-to-talk, half duplex, microphone element created on press and set to NULL on release, a burst ends after 60 s (C39). A USB speakerphone with hardware echo cancellation and a hardware mute (C40). Preconditions: P-a (media process split) and H11 (go2rtc instance A at 1.9.14 or later).

## 10. Control plane (PLAN.md 9, R9, R10)

**Lock, limited view and blanking: pull, not push (9.1).** The panel subscribes to `input_select.console_state` and `timer.console_override` like any other entity.

| `console_state` | Panel layer |
|---|---|
| `normal` | FULL |
| `owner_override` | FULL with a countdown banner from `timer.console_override` and an "end override" button bound to `input_boolean.console_end_override` |
| `away_locked` | LOCKED, text "Console Locked" |
| `threat_locked` | LOCKED, text "Threat Detected" |

Whether the wall should share this state machine with the kitchen tablet is decision D14.

**Pushed pop-ups: the Browser Mod bridge (9.2).** Pushed one-shot events (doorbell ring, security broadcast, person detected) need a command channel. Release 1 speaks Browser Mod's WebSocket protocol and takes over the Chromium kiosk's browser id. The Chromium kiosk and the panel must never run at the same time. Accepted commands: `popup` (rendered only through the card registry; accepted content types are `markdown`, `picture-entity` for an allowlisted camera, `custom:webrtc-camera` with an entity source, and natively supported types over imported entities; `title` at most 120 characters; `timeout` 1,000 to 600,000 ms), `close_popup`, `navigate` (imported views and hash pop-ups only), `more_info` (imported entities only), `notification` (plain text, at most 200 characters, duration at most 30,000 ms), `refresh` (a forced re-import under the 60 s rule), screen on and off and brightness through the panel's own power control, and `sequence` and `delay` (at most 10 steps and 60 s of delay). `javascript`, `change_browser_id`, `console`, `set_theme`, `set_popup_style` and `player-*` are refused and logged. Payload validation (C34): at most 64 KiB, nesting depth at most 8, entity references limited to the imported set and the camera allowlist, no `(service, target)` pair outside the import allowlist. While LOCKED the panel refuses every pushed pop-up (C25). Whether the kiosk's Browser Mod id is in `input_text.broadcast_browsers` decides whether security broadcasts (S3, S4) reach the panel today, and whether the wall is a lock target today; both are UNVERIFIED (U30), and H16 adds the id only if U30 shows it absent and Sean wants S3 and S4 on the wall. The installed Browser Mod version is not recorded (U20). `HAPANEL_BRIDGE=off` disables the whole bridge. The durable replacement is a `native_display` integration (P-d, H12).

**Report-back (9.3).** Connected state (heartbeat), screen on and brightness and touch activity through `browser_mod/update`, and the rendered layer as the reported path `/hapanel/<layer>/<console_state>`, which lets an HA alert (H5) fire when the two disagree for more than 15 s. A token expiring within 30 days shows an on-screen banner and a daily journal warning.

**HA-side changes (9.4).** H2, H2b, H3, H4, H5, H6, H7, H16 and, after release 1, H12. Each is a separate production change needing Sean's agreement; none is made by this repository.

## 11. Touch and passcode (PLAN.md 10, R7, R8)

**Touch (10.1).** libinput reads the USB touch panel. Under labwc, `<touch mapToOutput="">` binds touch to the output and wlroots rotates each touch point by the output transform, so the static udev calibration matrix carries no rotation. Exactly one transform for display and exactly one for touch: never a udev matrix plus a toolkit touch matrix. The rotation conventions are a known trap (Wayland transforms count counter-clockwise; the plan's matrices are named clockwise), and the right matrix for today's mounting is UNVERIFIED until the corner-tap tests in M0.3 (U6). Gestures: tap, long-press (more-info) and drag for sliders; only the first touch point acts; the first touch after DARK only wakes the screen (C33); a contact held more than 30 s is ignored.

**Alarm and lock codes (10.2).** The keypad sends the typed code as the `code` field of `alarm_control_panel.alarm_disarm`; the ELK panel validates it (C22). Codes are never stored, logged or echoed. They cross the LAN in clear text until H10. D11 decides whether the keypad is enabled before H10. Whether a disarm through HA produces the ELK report that triggers owner override is UNVERIFIED (U29).

**Optional panel PIN (10.3, R8).** Stops a guest at the screen from operating the sensitive list in 8. Enforced (app); cosmetic against the token. An Argon2id hash in a root-owned credential file passed with `LoadCredential=`. After 5 failures the keypad locks for 60 s, doubling per further failure up to 1 hour, with the counter persisted. One choke point (`actions.gate`) checks the PIN flag. The PIN never unlocks the LOCKED layer; only HA can, through the ELK code.

## 12. Blanking and layers (PLAN.md 11, R9)

**Layer resolver (11.1).** A pure function in the engine. Content: FULL, LIMITED or LOCKED, from `console_state`, the connection state with the offline policy, and boot. Power: ON or DARK, from Browser Mod screen commands, an optional idle timer whose default is "never", and touch.

| Layer | Shown | Subscriptions kept | Media | Label |
|---|---|---|---|---|
| FULL | The imported dashboard | Everything the model references | Stills and pop-ups | Not a restriction |
| LIMITED | A fixed native layout: the clock, the connection status and the `console_state` text; no other entity data. Reached only at boot and when offline. | The control set only | Stills stopped, sessions torn down | Enforced (app); cosmetic against the token |
| LOCKED | Keypad for disarm, status text, the threat test indicator | The control set only | Stills stopped, sessions torn down, pushed pop-ups refused | Enforced (app); cosmetic against the token |

Leaving FULL destroys the dashboard's QML items and unsubscribes their entities; an overlay would be cosmetic (C30). The token can still read every entity, so against a token holder all three layers are cosmetic (PLAN.md 11.2).

**Power (11.3).** Under labwc, `wlopm --off <output>`, run from a two-entry executable allowlist with exec arguments and no shell. Other mechanisms (HDMI-CEC, logind backlight) depend on the panel kind (D2). `vcgencmd display_power` is not used. While DARK the app stops drawing, keeps the WebSocket and store live and stops stills and media. DARK is cosmetic for security (C32). Whether `wlopm` puts this panel to sleep without waking on hotplug is UNVERIFIED (U9).

**When HA is unreachable (11.4).**

| Situation | Layer |
|---|---|
| Boot, before the first `console_state` | LOCKED if the persisted last known state was locked, otherwise LIMITED |
| Connected, then lost while LOCKED | Stays LOCKED for the whole outage |
| Lost while FULL | FULL with a "reconnecting" marker, then LIMITED after 10 minutes offline (D12) |
| Token rejected (latched) | A "token rejected" screen with no data |
| Address banned (403 on the upgrade) | A "banned" screen with no data, retrying every 5 minutes |

All five are Enforced (app) (C31). The panel starts with the LIMITED or LOCKED layer and a "connecting" state, with the cached model already built into a hidden scene, so a slow HA start never leaves a black screen.

## 13. Platform and packaging (PLAN.md 12)

**Operating system and hardware (12.1).** Raspberry Pi OS Lite 64-bit trixie, image of 2026-12-11, with kernel 6.18.65 or later (the warm decoder depends on it). A 4 GB Pi 4 for the wall plus a bench Pi 4 with its own HDMI display (D3). Wired Ethernet with Wi-Fi and Bluetooth disabled by overlay (C14). The USB budget is 1.2 A in total for the touch controller, a speakerphone and any SSD. `systemd-timesyncd` points at Sean's NTP Pi and `fake-hwclock` stays working, because the Pi has no real-time clock.

**Display and session (12.2).** `hapanel-session.service` starts labwc as user `hapanel` in a logind session on seat0 and tty1. `hapanel.service` runs the app as a Wayland client of that labwc. labwc has no `rc.xml` option for output transform; `wlr-randr` applies it from labwc's autostart, with the transform taken from `config.toml`. The connector is matched by name at run time. labwc's configuration is installed read-only under `/etc/hapanel/labwc/`: full screen, no decorations, an empty root menu, one harmless keybind, and an autostart that runs only the output setup (C54). The whole session design with labwc, PipeWire and the app as two units is UNVERIFIED until pi-platform.md 12 test H6 (U16). Whether the window rule and menu override behave as written is UNVERIFIED until M0.9 (U43). The labwc versus `eglfs` decision is made in M0 by measurement (D5).

**Audio (12.3).** PipeWire and WirePlumber run as session services of `hapanel`. At release 1 audio is playback only (doorbell Listen), and Listen plays only when HA pushes the doorbell pop-up (D29). Whether the Lite image installs PipeWire, and whether the logind session grants the sound devices to the user without the `audio` group, are UNVERIFIED (U17; pi-platform.md 12 A1 and A4).

**Hardening (12.4).** `hapanel.service` runs as `hapanel` with `NoNewPrivileges=yes`, empty capability sets, `ProtectSystem=strict`, `ProtectHome=tmpfs` with a bind of `/run/user/<uid>`, `PrivateTmp=yes`, `DevicePolicy=closed` with the DRM, video4linux, media and dma_heap devices allowed, `IPAddressDeny=any` and `IPAddressAllow=<ha-ip>/32`, plus the log host if D21 forwards from this unit (C9), restricted address families and namespaces, a system call filter, and credentials through `LoadCredential=`. UNVERIFIED until M0.9: that the `ProtectHome=tmpfs` bind keeps labwc's Wayland socket and PipeWire reachable (U43); the exact `DeviceAllow` class names, including the CEC device if D2 selects CEC blanking (U14); and that ICE offers only the HA host's address (U32). `MemoryDenyWriteExecute=yes` only if the app runs with `QV4_FORCE_INTERPRETER=1` and `ORC_CODE=backup` and M0.9 shows no break and an acceptable cost; otherwise it breaks the QML JIT and ORC (U15). Each directive is tested on the Pi before it is claimed (M0.9). OS level: `NAutoVTs=0` and `ReserveVT=0`; nftables inbound allows only SSH from the admin network; the app listens on nothing (C10); `rpi-connect-lite` is purged if present. AppArmor is compiled into the kernel but `CONFIG_LSM` is empty, so it is probably inactive (UNVERIFIED until pi-platform.md 12 test H4); a profile is a later option, not a release 1 control. Overlay root is rejected for now, because it would freeze the patch level.

**Packaging and updates (12.5).** One `.deb` containing the Python package, QML files, both units, the PAM stack file, the udev touch rule, the logind drop-in, the read-only labwc configuration and a default `config.toml` as a conffile. Its run-time dependencies, every name confirmed in trixie for arm64 on 2026-12-13:

- `python3-pyside6.qtquick`, `python3-pyside6.qtqml`
- the QML module packages from section 1 and `qt6-wayland`
- `gstreamer1.0-qt6`, `gstreamer1.0-gl`, `gstreamer1.0-nice`, `gstreamer1.0-pipewire`
- the GStreamer base, good and bad plugins, with `gir1.2-gst-plugins-bad-1.0`
- `python3-gi`, `python3-aiohttp`, `python3-yaml`, `python3-markdown-it`, `python3-argon2`
- `labwc`, `wlr-randr`, `wlopm`

It is built in CI on arm64 with GitHub artifact attestation, and Sean verifies it with `gh attestation verify` before installing. The package ships `hapanel-set-token` (stdin only: no echo, checks the JWT shape, reads `exp`, writes `/etc/credstore/hapanel-ha-token` atomically as root with mode 0600, clears any auth latch for the old token and restarts the service) and `hapanel-set-pin`. The token never appears in argv, the environment, shell history or logs (C7). Sean runs these; no agent handles the value. Each LLAT gets a distinct, date-stamped `client_name`. Incident response: deactivate the panel user in HA.

OS updates: unattended-upgrades is not installed on the Pi (device check 2026-12-13). Local additions go in `/etc/apt/apt.conf.d/52unattended-upgrades-local`, adding the Raspberry Pi Foundation origin and the Debian `trixie-updates` origin (trixie-updates confirmed by Sean, 2026-12-13). Matching by suite does not work, because the Raspberry Pi archive's Suite is `stable`. The bench Pi updates nightly and the wall panel weekly, a day after the bench (D22). Automatic reboot stays off; kernel updates reboot in a night window. Two unattended-upgrades 2.12 defects on trixie (old kernels never removed; a stale dpkg lock after an interrupted run) need a monthly check and a journal alert. Library upgrades reach the app only when it restarts, so `hapanel.service` restarts in the night window after an upgrade that touches Qt or GStreamer, through `needrestart` or a dpkg trigger (restart confirmed by Sean on 2026-12-13; the mechanism is chosen in M2). App updates are deliberate: bench first, then the wall, with the previous `.deb` kept for a one-command downgrade.

**Watchdog and recovery (12.6).** The hardware watchdog is already on. `hapanel.service` has `Type=notify`, `WatchdogSec=30s`, `Restart=always`, `RestartSec=5`, `StartLimitIntervalSec=300`, `StartLimitBurst=5` and `OnFailure=hapanel-recovery.service`. `health` sends `WATCHDOG=1` only if the engine loop has ticked within 10 s and the GUI heartbeat is fresh within 10 s. Latched states (the auth latch, the banned screen, the decoder-wedge fallback) are healthy and never become restart loops.

**Logging (12.7).** Structured JSON lines to the journal, redacted (C7). The journal is in RAM on Raspberry Pi OS, so the plan forwards it to a log host that is not the HA production server, or keeps a persistent journal capped at 64 MB (D21). Every 30 minutes the app logs RSS and the cgroup's `memory.current` and `memory.peak`. At startup it logs the chosen output, touch device, audio devices, decode path, HA version and time zone.

## 14. Security model (PLAN.md 13)

**Assets (13.1).** The HA token and what it can do; the integrity of the console lock; camera views and, after Talk, the microphone; alarm codes in transit; and what the screen shows to whoever stands in front of it.

**Trust boundaries (13.2).** A person at the screen reaches the panel app (user `hapanel`). Someone with the Pi or SD card reaches Pi OS, root, the credential store and systemd. A LAN attacker can sniff `ws://` and HTTP until H10. Any other HA token holder can push `browser_mod.popup` and services at the panel through HA. The internet has no path at release 1 (egress allowlist); a later radar would add one public host (D17).

**Threats and controls (13.3).**

| Threat | Controls |
|---|---|
| Operate locks, garage, water valve or alarm from the screen | C18 to C22, C29 to C31; only C22 holds against a token |
| Unlock the console by calling HA with the panel's token | At release 1 no HA control stops a direct `select_option` on `console_state`; C23 closes the force-override script and `automation.trigger` on the owner-override automation; C26 detects some direct calls (see C29 and PLAN.md 13.3); C27 and C28 after P-c |
| Copy the token from the SD card | C1 to C4 bound what it can do; C2 stops use from public addresses and the cloud relay; revocation runbook |
| Sniff the token or alarm codes on the LAN | GAP, no control until H10 (C12) |
| Malformed media exploiting a parser in the token process | C37, C9 at release 1; C42 after P-a |
| Injection through device-supplied names or template output | C15, C16, C17 |
| Malicious pushed pop-up | C34, C25, C18 |
| Self-inflicted IP ban | C8, runbook in section 5 |
| Screen shows protected data while residents are away | C29 to C31 |
| Panel escapes to a shell or login prompt | C6, C13, C54, C10 |
| Supply-chain change | C43 |
| Unpatched Qt parser bug reached through HA-supplied data | C16, C55, C56, C57 |
| Address-based login bypass left behind | C47 (H13 after retirement) |

## Controls register (PLAN.md "Controls register")

The code must honour these ids. The label is the plan's, abbreviated where the plan's wording is a long condition; the plan holds the full text.

| Id | Control | Label |
|---|---|---|
| C1 | Panel user is non-admin; the app refuses to run with an admin token | Enforced (HA) only while no relevant browser is logged in as an admin (D28, U45); self-check Enforced (app) |
| C2 | `local_only` on the panel user | Enforced (HA) |
| C3 | LLAT expiry of 180 days, with a banner 30 days ahead | Enforced (HA), partial |
| C4 | Revocation by deactivating the user | Enforced (HA) |
| C5 | Token at rest in a root-owned 0600 credential file | Enforced (Pi OS) against other accounts; none against SD removal |
| C6 | No VT login, no getty on tty1, `NAutoVTs=0` | Enforced (Pi OS) |
| C7 | Token never in argv, environment or logs; stdin-only install; log redaction | Enforced (app) |
| C8 | Auth-failure latch, persisted across restarts | Enforced (app) |
| C9 | Per-unit egress allowlist to the HA host only | Enforced (Pi OS) |
| C10 | No listening socket in the app; nftables inbound SSH from the admin network only | Enforced (Pi OS) |
| C11 | HA addressed by IP literal | Enforced (app) |
| C12 | TLS with a single trusted certificate (after H10) | Enforced (app) for the pin; Enforced (HA) for the endpoint |
| C13 | systemd sandbox directives | Enforced (Pi OS) |
| C14 | Radios disabled on a wired panel | Enforced (Pi OS) |
| C15 | Components only from the fixed registry; no generated QML | Enforced (app) |
| C16 | Markdown and template output through the tag allowlist, plain-text rendering | Enforced (app) |
| C17 | `for_each` values inserted structurally; expanded config re-validated | Enforced (app) |
| C18 | Action allowlist from the YAML plus the fixed deny list | Enforced (app); cosmetic against the token |
| C19 | Variable bounds, rate limits, long-press limit | Enforced (app) |
| C20 | Confirmation dialogs for sensitive classes | Cosmetic |
| C21 | Panel PIN with persisted attempt backoff | Enforced (app); cosmetic against the token |
| C22 | Alarm code validated by the ELK panel | Enforced (HA) |
| C23 | Caller check on `script.console_force_override` (H2) and trigger check on the owner-override automation (H2b) | Enforced (HA) only while no relevant browser is logged in as an admin or an owner (D28, U45) |
| C24 | Pushed pop-ups gated on `console_state` at HA (S3, S4a today; S4b, S5 after H3) | Enforced (HA) |
| C25 | Panel refuses pushed pop-ups while LOCKED | Enforced (app) |
| C26 | Self-unlock detector (H4) | Cosmetic against the token; detective |
| C27 | Custom group granting control only on an allowlist (H8) | Enforced (HA) for entity services only, under conditions (D28, U45) |
| C28 | `input_button` indirection with conditions (H9) | Enforced (HA) |
| C29 | Lock layer driven by `console_state`; unlock only through HA | Enforced (app); unlock Enforced (HA) against a person at the screen (ELK code); against the panel token not enforced until H8 (C27, under its Browser Mod condition), and detected by H4 (C26) only for direct calls made with the panel's own identity, not for calls run through `browser_mod.javascript` in another user's browser (4.11) |
| C30 | LIMITED and LOCKED destroy views, narrow subscriptions, stop stills, tear down media | Enforced (app); cosmetic against the token |
| C31 | Fail-closed boot and offline policy | Enforced (app) |
| C32 | Screen dark (wlopm, CEC, backlight) | Cosmetic |
| C33 | First touch after dark only wakes | Enforced (app) |
| C34 | Pushed pop-up payload validation and command allowlist | Enforced (app) |
| C35 | Scrub `access_token` and tokenised `entity_picture` at ingest | Enforced (app); HA still publishes them to every reader |
| C36 | Stills validation before decode | Enforced (app) |
| C37 | H.264-only offers, host candidates only, camera allowlist, SDP answers without `a=fingerprint` refused | Enforced (app); external STUN also Enforced (Pi OS) by C9 |
| C38 | WebRTC Camera proxy allows non-admin users plain stream names only | Enforced (HA) while `allow_unsafe_urls` is off; UNVERIFIED (U21) |
| C39 | Microphone open only while push-to-talk is held, 60 s cap (after P-b) | Enforced (app) |
| C40 | Hardware mute on the speakerphone | Enforced (physical) |
| C41 | "Microphone live" indicator | Cosmetic |
| C42 | Media process without the token (after P-a) | Enforced (Pi OS) |
| C43 | Runtime packages only from signed apt archives; attested `.deb` | Enforced (Pi OS) for signatures; provenance only for attestation |
| C44 | unattended-upgrades including the Raspberry Pi origin | Enforced (Pi OS), preventive |
| C45 | Hardware and service watchdogs | Enforced (Pi OS), availability |
| C46 | Journal forwarding off the Pi and off the HA host | Enforced (Pi OS) as configured; detective |
| C47 | Trusted-networks kiosk entry removed (H13) | Enforced (HA) |
| C48 | Token confined to the engine thread in one process | Cosmetic as a boundary |
| C49 | `require_admin` on dashboards | Cosmetic |
| C50 | Browser Mod pinned at the installed version after a diff against 3.4.1 (H6) | Operational |
| C51 | Lock-mismatch and heartbeat alerts (H5) | Cosmetic against the token; detective |
| C52 | go2rtc instance A at 1.9.14 or later with `exec` paths and modules restricted (H11) | Enforced (HA) |
| C53 | Display id bound to the authenticated HA user (H12, P-d) | Enforced (HA) |
| C54 | labwc lockdown: full screen, no decorations, empty root menu, no default keybinds, configuration read-only | Enforced (Pi OS); UNVERIFIED until M0.9 |
| C55 | Plain-text format on every `Text` bound to HA data, checked by a CI lint; a QML network access manager factory that refuses every request | Enforced (app) |
| C56 | Chart values rejected if not finite and clamped before they become coordinates; no SVG path strings | Enforced (app) |
| C57 | Images from HA decoded with an explicit format, never by content sniffing | Enforced (app) |

## Milestone context (PLAN.md 14)

This scaffold belongs to the staged-build phase 2.5. The next work is M1: the repository's engine and CLI (WebSocket client, auth latch, store, registries, importer, decluttering, model, coverage, geometry, action gate, layer resolver), with the first four slices being the WebSocket client and latch against a dev HA; the entity store; the offline loader with the equivalence test; and the decluttering engine with its Node oracle (PLAN.md Next steps; the oracle is done). M0, the hardware spike on the real Pi, is run by Sean and is not part of this repository's code.
