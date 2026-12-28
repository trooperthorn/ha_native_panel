# hapanel GUI design for M3: the read-only main view

This document designs milestone M3 (PLAN.md 14.2): the main-view UI on the bench Pi, read-only, with the card registry for the main view, the theme, camera stills, the degraded natives, and the LIMITED and LOCKED layers. It is a design, not code. Nothing in it has run on a Pi or in a Qt process. M0 (the hardware spike) has not been run either, so every performance figure here is a PLAN.md target, not a measurement, and D5 (labwc or `eglfs`) is still open.

Citations: "PLAN.md 4.5" is the conceptual plan in `~/workspace/ha-native-kiosk/PLAN.md`; "ui-toolkit.md 5.1", "frontend-and-cards.md B2", "dashboard-inventory.md 1.2" and "kiosk-parity.md 2" are the research reports beside it; "ARCHITECTURE.md" is `docs/ARCHITECTURE.md` in this repository; "spike" is `~/workspace/ha-native-kiosk/m0/spike/`. External sources were read on 2026-12-14 unless marked otherwise.

What M3 must not include (PLAN.md 14.2, M4 and M5 rows): service calls of any kind, the action gate wired to a control, the PIN, the alarm keypad, blanking and the idle timer, pop-ups (hash and pushed), live video and Listen, and the Browser Mod bridge. Controls that will act in M4 are drawn inert in M3: they show press feedback and do nothing else. (M4.1 since wired taps and holds to the action session; see ARCHITECTURE.md.)

## Summary of the recommendation

- **The engine computes a view model per card; the GUI only copies it into QObjects.** Each live card node gets one immutable `CardView` (formatted text, style tokens, geometry, visibility, chart points) computed by pure engine functions. The engine keeps an index from entity id to the card paths that read it, recomputes only those cards on a change, diffs each against its last `CardView`, and sends only the changed fields. The GUI holds one `CardProxy` QObject per live card and sets the changed properties, so only the bindings that read them re-evaluate. This replaces PLAN.md 4.5's per-entity `EntityProxy` (open question Q1), because PLAN.md 4.5 would put formatting, the card-mod rule and visibility logic into QML, which CI cannot test without Qt.
- **Two threads, one direction of immutable data.** The engine runs its asyncio loop in a plain Python thread; the Qt GUI runs on the main thread. The engine hands the GUI one immutable `UiFrame` per batch (at most one per 16 ms) through a queued Qt signal; the GUI hands the engine a few small messages (viewport size, measured heights, visible cameras, heartbeat) through `loop.call_soon_threadsafe`. The token never leaves the engine thread.
- **A fake source behind one switch.** `HAPANEL_FAKE=<scenario directory>` runs the whole UI and engine against files: no token is read, no address is resolved, no socket is opened, and the state directory defaults to a fresh temporary directory. It refuses to start if `HAPANEL_HA_URL` is also set.
- **Tests.** Everything below the `CardProxy` boundary is plain Python and runs on Windows and in the existing CI job. QML and the Qt adapter run in a new CI job in a digest-pinned `debian:trixie` container with Debian's PySide6 packages, `QT_QPA_PLATFORM=offscreen` and `QT_QUICK_BACKEND=software`. That QML loads in this job was verified in CI run 49431771410; that it renders is proven by the pixel-grab test `tests/qt/test_render.py` (UNVERIFIED until that test has passed in CI); the Debian packages it needs exist (section 9).

## 1. Approach: how the engine feeds QML

### 1.1 The three options

| | A. One `QAbstractListModel` | B. Per-entity QObject (`EntityProxy`, PLAN.md 4.5) | C. Per-card view model (`CardProxy`) |
|---|---|---|---|
| What QML binds to | Roles of one row per card in a flat list, through a `Repeater` and a `Loader` per type | `entity("light.kitchen").state`, `.attributes.brightness` from any card | Properties of its own card: `card.stateText`, `card.background`, `card.iconColor`, `card.rect` |
| Where formatting, the card-mod rule (PLAN.md 5.7), visibility and conditional logic live | Python model code on the GUI side, or QML | QML JavaScript, or Python helpers called from bindings | Engine, as pure functions with offline tests |
| One state change reaches | `dataChanged(row, row, roles)` per affected row; bindings on the listed roles re-evaluate | The proxy; bindings on the changed keys re-evaluate. A `QQmlPropertyMap` insert fires only that key's signal | Only the cards whose computed output changed; only the changed properties notify |
| Nesting (stacks, grids, `vertical-stack-in-card`, auto-entities, `for_each`, later pop-ups) | Awkward: a flat list needs parent indices or nested models | Natural: each card component binds what it wants | Natural: a `CardView` holds child paths; the GUI creates child components from the fixed registry |
| Multi-entity cards (glance, entities, heading badges, power flow) | One row, many roles, or a sub-model | Many proxies per card, joined in QML | One `CardView` with a tuple of row views |
| Testable in CI without Qt | Partly | Little: the logic sits in QML | Fully: the engine computes the exact strings and colours |
| Fit with "the UI is a thin layer" | Medium | Poor | Good |

PySide6 6.8 provides every class these options need: `QAbstractListModel`, `QQmlPropertyMap`, the `@QmlElement`, `@QmlSingleton` and `@QmlUncreatable` decorators, `qmlRegisterSingletonInstance` and `QQmlNetworkAccessManagerFactory` are all listed in the Qt for Python 6.8 QtQml reference (https://doc.qt.io/qtforpython-6.8/PySide6/QtQml/index.html). Debian trixie builds them from source `pyside6` 6.8.2.1-4 (https://packages.debian.org/source/trixie/pyside6).

### 1.2 Recommendation: C, the per-card view model

Option C keeps every rule the frontend applies (state formatting, units and precision, translated states, the card-mod colours, visibility conditions, the conditional card, auto-entities membership, chart scaling and clamping) in the engine, where M1 already keeps the importer, geometry, gate and layer logic and where tests run without Qt. QML holds layout and bindings only: a component reads `card.stateText` and puts it in a `Text` with `textFormat: Text.PlainText`.

It keeps PLAN.md 6's cost model. The engine side of one change costs work proportional to the cards that read the entity (normally one tile), and the GUI side costs one property set per changed field. Because the engine diffs each new `CardView` against the last one it sent, a change that does not alter what a card shows (a `last_updated` bump, an attribute the card does not read) sends nothing at all, which per-entity proxies cannot do.

What it gives up: PLAN.md 4.5 names `EntityProxy` and `QQmlPropertyMap`. That text is the plan's, and ARCHITECTURE.md section 5 repeats it, so adopting C is a plan change that Sean confirms (Q1). The per-entity batching of PLAN.md 4.5 (one batch per 16 ms, latest value wins) is kept unchanged; only the GUI-side object changes. If M3 measurement on the bench shows the engine-side recompute is too slow (it should not be: it is string formatting for a handful of cards per batch), option B remains available for single hot entities without changing QML elsewhere.

### 1.3 Threads

```
 main thread (Qt GUI)                           engine thread (asyncio, plain threading.Thread)
 --------------------                           -------------------------------------------------
 QGuiApplication, QQmlApplicationEngine         PanelRuntime (new, engine): config, switches,
 UiBridge(QObject): frame = Signal(object)       supervisor or FakeSource, StartupSequence,
   connected Qt.QueuedConnection  <------------- EntitySession, TemplateSession, stills, history,
 ViewRoot: CardProxy per live card               layer resolver, Presenter (new): CardView diff
 Stills decode pool (QThreadPool, explicit JPEG) UiSink.on_frame(UiFrame)  (no Qt in the engine)
 heartbeat QTimer (5 s)  ------------------------> loop.call_soon_threadsafe(runtime.gui_heartbeat)
 viewport size, measured heights, visible  -----> loop.call_soon_threadsafe(runtime.ui_input, msg)
   cameras (small frozen messages)
 Qt render thread: scene graph, GL
```

- The engine thread owns all network I/O and the token (PLAN.md 3.2, C48). The GUI never calls into engine objects directly; it only posts frozen messages to the loop with `call_soon_threadsafe`, the documented thread-safe entry into an asyncio loop.
- The engine never touches a QObject. It calls `UiSink.on_frame(frame)`, a protocol in the engine. The GUI's implementation emits `UiBridge.frame` from the engine thread; the bridge lives on the main thread and the connection is made with `Qt.QueuedConnection` explicitly, so the slot runs on the main thread. The payload is a frozen dataclass tree, so sharing it across threads needs no copy and no lock. That a PySide6 6.8 signal emitted from a non-Qt Python thread is delivered on the receiver's thread with an explicit queued connection is standard Qt behaviour, and the spike relies on the same pattern for its signalling pipe (spike `app.py`, `Video.incoming`); it is UNVERIFIED in this codebase until the M3.1 adapter test runs it in the container.
- QtAsyncio (one loop for Qt and asyncio) is rejected: in PySide6 6.8 it is "currently in technical preview" and covers only the event-loop layer of asyncio, not sockets or networking (https://doc.qt.io/qtforpython-6.8/PySide6/QtAsyncio/index.html), and the engine's aiohttp client needs sockets.
- GStreamer and the GLib dispatcher (U3) do not matter in M3, because M3 has no media pipeline. The stills decode uses Qt's own `QImage` in a `QThreadPool` worker.

### 1.4 The frame

```
UiFrame(seq, received_at,                    # received_at: engine monotonic time of the oldest change in it
        layer: LayerView,                    # content (Content enum), markers, texts, banner countdown
        conn: ConnView,                      # ConnState name, stale flag, last fresh time
        model_hash: str | None,              # a new hash means "rebuild the card tree"
        tree: CardTree | None,               # on a new model_hash or a resync: paths, types, parent paths
        cards: tuple[CardDelta, ...],        # (path, changed fields only)
        stills: tuple[StillDelta, ...])      # (slot id, generation, jpeg bytes or None, age seconds)
```

A frame with a new `model_hash` carries the whole card tree and every `CardView` in full; the GUI destroys the old tree and creates the new one with `Component.createObject` from the fixed registry (C15). Every later frame carries only deltas. Leaving FULL is a frame whose layer content is not FULL: the GUI deactivates the main view's `Loader`, which destroys every card item and proxy (C30), and the engine narrows the subscription to the control set as PLAN.md 11.2 requires.

## 2. The main view and its components

### 2.1 What the main view holds

From dashboard-inventory.md (Bottom line, 1.1 to 1.3): one `sections` view with `max_columns: 3`, seven grid sections (the seventh holds only pop-up definitions and draws nothing), four view badges and eleven hash pop-ups. After expansion the main view has 97 card nodes and references 104 explicit entity ids (171 for the whole dashboard). frontend-and-cards.md A4 counts differently (356 typed nodes, 154 `entity:` ids); U23 is reconciled only by Sean's run of the M1 importer on the real tree.

Main-view card types and counts (dashboard-inventory.md 1.2, 1.3): tile 21, heading 10, markdown 3, entities 1 (generated by auto-entities), gauge 2, horizontal-stack 3, grid 6, vertical-stack 1, picture-entity 4 (camera stills), picture-glance 1, statistics-graph 3, clock 1, conditional 1, glance 1, weather-forecast 1, energy-usage-graph 1, calendar 1, decluttering-card 6 (expanded at import), bubble-card 17 (6 room buttons and 11 pop-up containers), vertical-stack-in-card 4, auto-entities 3, power-flow-card-plus 2, weatherwise-card 2, windrose-card 1, horizon-card 1.

### 2.2 Wireframes

The panel is portrait (today's rotation `right`, kiosk-parity.md 1.1); its native resolution and scale are UNVERIFIED (U7, dashboard-inventory.md 4.1), so these are proportions, not pixels. The placement follows dashboard-inventory.md 4.1 (three columns, row-by-row, each row as tall as its tallest section, sections 4 to 6 starting below the tallest of sections 1 to 3). Card order inside each section is from the inventory's file and line citations; exact heights come from the engine geometry (`hapanel.engine.layout`) and are checked against Sean's browser dump (section 6).

Main view, FULL:

```
+------------------------------------------------------------------------------+
|        [ inside temp ]  [ inside humidity ]  [ propane ]  [ ERCOT text ]       |  view badges, centred
+--------------------------+--------------------------+------------------------+
| S1 weather and secure    | S2 rooms and household   | S3 energy              |
| +----------------------+ | +----------------------+ | +--------------------+ |
| | clock (full, 2 rows) | | | heading              | | | heading            | |
| +----------------------+ | +----------------------+ | +----------+---------+ |
| | heading  [badges]    | | | room button  o o o o | | | tile     | tile    | |  energy summary
| +----------------------+ | | Kitchen   21.5 C     | | +----------+---------+ |
| | conditional: rain    | | +----------------------+ | | gauge    | gauge   | |  Shapes arcs
| |   glance (4 values)  | | | room button x 5 more | | +----------+---------+ |
| +----------------------+ | +----------------------+ | | power flow, static | |  degraded
| | weather-forecast     | | | heading "Last 72 h"  | | +--------------------+ |
| +----------------------+ | | statistics graph     | | | energy-usage bars  | |
| | windrose (degraded)  | | +----------------------+ | +--------------------+ |
| +----------------------+ | | heading Household    | | | horizon (degraded) | |
| | statistics graph x2  | | +----------+-----------+ | +--------------------+ |
| +----------+-----------+ | | tile     | tile      | |                        |
| | tile     | tile      | | | tile     | tile      | |                        |
| | (House Secure x4)    | | +----------+-----------+ |                        |
| +----------+-----------+ | | markdown (T3 Z-Wave) | |                        |
| | still    | still     | | +----------------------+ |                        |
| | still    | still     | | | auto-entities lists  | |                        |
| +----------+-----------+ | | (shown when non-empty| |                        |
|                          | +----------------------+ |                        |
+--------------------------+--------------------------+------------------------+
| S4 state radar           | S5 metro radar           | S6 Today               |
| +----------------------+ | +----------------------+ | +--------------------+ |
| | PLACEHOLDER          | | | PLACEHOLDER          | | | tile | tile | tile | |  people, 4 columns each
| | "Radar not available | | | "Radar not available | | +--------------------+ |
| |  on this display"    | | |  on this display"    | | | calendar week list | |  degraded
| +----------------------+ | | hourly forecast strip| | | (10 rows)          | |
|                          | +----------------------+ | +--------------------+ |
+--------------------------+--------------------------+------------------------+
  vertical scroll (Flickable) when the content is taller than the screen
```

Status line overlaid at the top edge, drawn only when needed (never covering a card by more than its own height):

```
+------------------------------------------------------------------------------+
| (o) reconnecting since 14:02                                                 |  LayerResult.reconnecting
| ! token expires in 21 days                                                   |  C3 banner, from auth.token_expiry
| ! dashboard import failed, showing last good layout                          |  PLAN.md 5.9 corner banner
+------------------------------------------------------------------------------+
```

LIMITED (D13: no entity data beyond the clock, connection status and the `console_state` text):

```
+----------------------------------------+
|                                        |
|               2:41 PM                  |
|        Monday, December 14             |
|                                        |
|   Home Assistant: connecting           |   ConnState name, plain words
|   Console: normal                      |   console_state text, or "unknown"
|                                        |
+----------------------------------------+
```

LOCKED in M3 (the keypad is M4):

```
+----------------------------------------+
|                                        |
|            Console Locked              |   away_locked; "Threat Detected" for threat_locked
|                                        |
|      [ threat test: active ]           |   input_boolean.console_threat_test, only when on
|                                        |
|   Unlock at the alarm keypad.          |   fixed text in M3; the panel keypad arrives in M4
+----------------------------------------+
```

No-data screens (PLAN.md 4.10, 11.4; `Content` in `hapanel.engine.layer`): TOKEN_REJECTED ("Token rejected. Install a new token with hapanel-set-token."), BANNED ("This address is banned by Home Assistant. Retrying every 5 minutes."), ADMIN_REFUSED ("The token belongs to an administrator. The panel will not run with it."). Each is a fixed string in QML with no entity data and no clock-driven work except the clock.

### 2.3 Card registry for the main view in M3

The engine's registry (`hapanel.engine.importer.cards.REGISTRY`) already holds the class of every type. M3 adds one QML component per drawn type under `src/hapanel/ui/qml/cards/` and one `CardView` builder per type in the engine. Every class and gap below is the registry's (PLAN.md 5.4); M3 does not change a class.

| Type | Registry class | M3 rendering | Data it needs |
|---|---|---|---|
| tile | native | Icon, name, state text, card-mod background; features drawn as working controls since M4.4 (`cards/ControlStrip.qml`) | store, formatter, icons |
| heading | native | Title or subtitle, icon, entity badges with their own visibility | store, visibility |
| clock | native | Local time in HA's time zone (`get_config`), 12 h, the date by `date_format` (none without it) | engine clock, one tick per minute unless seconds are shown |
| conditional | native | Child shown or destroyed by the engine's visibility result | visibility |
| glance | native | Grid of states, no icons as configured | store, formatter |
| weather-forecast | native | Current condition, temperature, humidity attribute (`show_forecast: false`) | store, formatter, weather icons |
| horizontal-stack, vertical-stack, grid, custom:vertical-stack-in-card | native | Containers; the child rectangles come from the engine. A `title` is drawn as a header above the children, as the browser does (size for `vertical-stack-in-card` UNVERIFIED) | none |
| gauge | native | Arc, needle, severity bands in Qt Quick Shapes | store |
| entities (generated by auto-entities) | native | Rows: icon, name, state; toggles drawn inert | store, formatter |
| custom:auto-entities | native for the Overview's filters | Its generated child, drawn at `<wrapper>.card` and always in the tree; hidden while empty (`show_empty: false`) | `CandidateSet.matched` refreshed at re-import, membership from state (a change to any candidate builds the child again) |
| markdown | native | Allowlist renderer (PLAN.md 5.8, C16), plain-text runs | `TemplateSession` results |
| picture-entity (camera) | native | Validated still, age marker; a tap shows the camera alone in a pop-up (live video when it is on; without a live picture its still, fetched every 2 s) | stills (section 3.4) |
| picture-glance | native | Uploaded image only if it passes the stills validation, else an empty image area; three entity icons coloured by state, with the state text only when `show_state` is true, as Home Assistant does; the height follows `aspect_ratio` (16:9 without a valid one); `fit_mode` `contain` shows the whole picture, `fill` stretches it, anything else crops it to cover | stills fetcher on `/api/image/serve/` (Q10), store |
| map | degraded | One map tile around the first entity with a pin and its accuracy or zone circle, the source line, then state, distance from home and time of the last change; no pan, zoom, history or other entities. Used by the location pop-up that a more-info tap on a person, device tracker or zone opens. "Map not available" without `[map] tiles` | store, `get_config` (home, units), stills (section 3.4) |
| custom:hapanel-home | degraded | The panel's own card, never written in a dashboard: the house of the Homescape plan as boxes from a fixed orthographic camera (Qt Quick 3D, shadows and anti-aliasing off), one level, low inner walls; a tap on a room opens the room pop-up. It follows the states of the devices placed in the plan: lamps glow in their colour and light the floor of their room, televisions light up, every linked room has its name, temperature and humidity, and icons show what is open, detected or running. No orbit, zoom, furniture or windows. Without OpenGL only the press areas, the labels, the icons and the note are drawn. Opened by a navigate to `/homescape`, or by a room link, which centres the same camera on that room, shows it with 2 m around it, tints its floor and shows every device in it as an icon whose tap opens its information | `frontend/get_user_data` (`homescape-plan`), else `frontend/get_system_data` (`homescape-shared-plan`); registries, store |
| statistics-graph | native | Line chart with time axis in Shapes (`PathPolyline`, C56). Series of two units draw on a left and a right axis with coloured labels (differs from HA, which shares one axis) | `recorder/statistics_during_period` |
| energy-usage-graph | native | Stacked hourly bars for today | `energy/get_prefs`, then statistics |
| custom:bubble-card, button | native | Room button: icon, name, state, sub-button icons with their visibility; tap and hold inert | store, visibility |
| custom:bubble-card, pop-up | native (container) | Not drawn in M3. Its header and contents are M5. It occupies no grid cell (`PopupDef`, not a card of its section) | none |
| calendar | degraded | List of today and the next six days without the view switcher; today highlighted | `calendar/event/subscribe` (or a fetch) for those seven days |
| custom:power-flow-card-plus | degraded | Node diagram with live values and a moving dot per flow; no grid-battery line, outage or secondary values. A dashboard can switch off the solar value at 0 (`display_zero_state: false`, solar only), idle lines (`display_zero_lines.mode: hide`) and a name (a `name` of blanks); the other line modes are not built | store |
| custom:windrose-card | degraded | Direction and speed bins as a rose, ring percentages, one bar per speed sensor, in Beaufort classes of its output unit or in step ranges | `history/history_during_period`, every 900 s |
| custom:horizon-card | degraded | The sun's curve, sun, moon and the fields the card asks for, computed on the panel; without a location a simple arc from `sun.sun` | `get_config` (location), store (`sun.sun` added to the subscription, see 5) |
| custom:weatherwise-card | placeholder | Framed card with the picture of its `[cameras] radar` camera, else "Radar not available on this display", plus HA's hourly forecast strip on the metro card, from `[weather] forecast_entity` or else the first weather card's entity (D17) | `weather/subscribe_forecast` |
| anything else, or a card with an invalid config | placeholder | Framed card naming the type and the fixed reason from the model | none |

The placeholder component exists from slice M3.2 on, so every type not yet built in an earlier slice still draws at its engine rectangle, which lets the geometry be checked from the first slice. Reasons are the model's fixed strings; type names come from the registry key set or the literal "unsupported type", so no HA-supplied text reaches the frame through a reason.

The room pop-up (a tap on a room in the home view, or a navigate to `/homescape?room=<area_id>` when the plan has no room of that area; ARCHITECTURE.md "Room link and room pop-up") is built from these cards only: a subtitle heading with the floor's name, a second one that says why a room link did not open the home view (absent when the room was opened from the home view), then one tile per entity, two to a row: temperature, humidity, then lights, switches, fans, covers, climate, media players, locks and the binary sensors that are on. An area with none of these, or with only binary sensors that are all off, shows the heading `Nothing to show for this room`. It adds no component and no QML. Its look on the panel is UNVERIFIED.

The home view (a navigate to `/homescape`, ARCHITECTURE.md "Home view") is one `custom:hapanel-home` card on a full-screen surface. `cards/Home3D.qml` is the 2D card and `cards/HomeScene.qml` the only file that imports `QtQuick3D`; the second is loaded only when the window draws with OpenGL, so the software backend of the Qt job never compiles a `View3D` into a window. The scene has no shadows and no anti-aliasing (pinned by `tests/test_main_view_source.py`), no animation and no picking. A lamp is lit by its material and by a round picture on the floor (`cards/glow.png`), not by a light source. The labels and icons are 2D and lie over the scene; an icon is 22 pixels in the whole house and has a press area of 44 pixels in a focused room. A room link opens it focused: the surface is titled with the area's name, the room is at the card's centre with 2 m of the house around it (parts of the house may be cut by the card's edge), and its floor is halfway to blue (`#64b5f6`) whatever its material (amber looked like the light of a lamp). The focus is a different scale, centre, one colour and more icons from the engine; the QML is the same and nothing moves between the two. Its look and cost on the panel are UNVERIFIED.

### 2.4 Theme mapping

- `hapanel.engine.theme` (new) reads the theme variables from `frontend/get_themes` live, or from `themes/optimized.yaml` through the offline loader in fake mode and CI, and produces a frozen `ThemeTokens` (colours as `#rrggbb` or `#aarrggbb` strings, the 2 px gaps, square corners, no shadows, dark mode only; dashboard-inventory.md 4.2). Unknown variables are ignored and listed as key paths.
- Colour parsing is in the engine and accepts only `#hex`, `rgb()`, `rgba()`, `hsl()` and `var(--name)` with a depth limit; anything else maps to the variable's default. QML receives only the normalised strings, so no CSS text from HA reaches Qt's colour parser.
- `ThemeTokens` reaches QML once per change as the `theme` context property. A registered singleton was tried first and dropped: under Debian's PySide6 6.8.2, `qmlRegisterSingletonInstance` breaks every later QML compile in the process (CI qt job). It holds no entity data.
- The card-mod rule (PLAN.md 5.7; `themes/optimized.yaml:44-77` per dashboard-inventory.md 4.2) is a pure function `card_style(entity_state, tokens) -> CardStyle(background, text, icon, dimmed)` evaluated by the presenter for every card with a string `entity`; `CardStyle` also carries `name_text` and `state_text`, the tile's name and state-line colours (D40). `off` gives the card colour (`card-off` only for a bubble-card room button, `room=True`), and `unavailable` gives `card-unavailable`; both draw the name and state line in `disabled-text-color` and the icon in `state-icon-color` (no error red). Anything else gives `card-on` with the state colour, the name in `primary-text-color` and the state line in `secondary-text-color`; the icon is the state colour only when `on`. All of these come from the theme's `modes.dark` and reach QML as the `ViewStyle` fields `name_color` and `state_color` next to `background` and `icon_color`. The rule's `pointer-events: none` becomes `CardView.interactive = False`, which in M3 only suppresses press feedback (cosmetic, frontend-and-cards.md B4). Owner decisions of 2026-12-23: a tile's own `color` wins for its icon while the entity is active (`items.state_active`); a bubble button of type `switch` is filled with the accent colour while it is on, red for `unlocked` and `error`; a pop-up shows its name in the title bar only. Owner request of 2026-12-24: the panel draws every card on the page colour (`theme.flat_cards` sets `card-background-color` and `card-on` to `primary-background-color` in the tokens the runtime holds), so grey is left only for a room that is off and dark red for an unavailable card; the gauge's base arc is `state-inactive-color` so that it still shows.
- `themes_updated` (deferred from M1, ARCHITECTURE.md 5) re-fetches the themes and the presenter recomputes every card's style once.
- The Controls style is Basic, set in `qtquickcontrols2.conf` (PLAN.md 2.4, spike `qml/qtquickcontrols2.conf`). Basic is the plainest style and draws no shadows or ripples, so the theme tokens fully decide the look. Controls are used for `Label`, `Pane` and inert `Slider` and `Switch` drawings only.
- Icons: the Material Design Icons font with a name-to-codepoint table, resolved in the engine (`hapanel.engine.icons`, new), so QML receives a one-character string and a font family name. The engine also owns the frontend's default domain and state icons. Debian trixie ships `fonts-materialdesignicons-webfont` 1.6.50-3 (https://packages.debian.org/trixie/fonts-materialdesignicons-webfont), which is far older than the v7 set the dashboard's `mdi:` names come from (ui-toolkit.md 5.1 names tag v7.4.47); which of the dashboard's icons it lacks is UNVERIFIED. See Q3.
- Text font: HA's default font in 2026.12 is UNVERIFIED (U27). Q4 proposes Debian's Roboto until U27 is read from the pinned frontend.

### 2.5 Stills

PLAN.md 8.2 and C36, C57 apply unchanged; section 3.4 gives the data path. On screen: the latest good still scaled to cover the card (`fit_mode: cover`), and an age marker ("12 s", "3 min") once the still is older than 30 s. Before the first still: the card surface with a camera icon. A still is fetched only while its card is FULL, on screen in the scroll viewport and `HAPANEL_MEDIA` allows stills (Q5).

### 2.6 The LIMITED and LOCKED layers

- The layer comes only from `resolve_layer` (`hapanel.engine.layer`); QML never decides it. The root QML has one `Loader` per screen kind (main, limited, locked, no-data) with exactly one active; switching away from main sets its `active: false`, which destroys every card item (C30). The engine narrows `EntitySession.set_entity_ids` to the control set (PLAN.md 11.2) and stops stills polling in the same step.
- `owner_override` shows FULL with a countdown banner from `timer.console_override` (`LayerResult.override_banner`); the "end override" button is an action and arrives in M4 (Q7).
- `LayerStore.save` runs on every fresh change of `console_state`, so `layer.json` holds the last known state for the next boot (PLAN.md 4.2 step 1). M2 never wrote it; M3 is its first writer (section 7).

### 2.7 Touch in M3

- Scrolling: the main view is a `Flickable` with vertical flicking only, `boundsBehavior: Flickable.StopAtBounds` (no overscroll bounce), and no pinch handler anywhere (kiosk-parity.md 2, 2026-09-06: nothing should zoom by accident).
- Press feedback: a card whose model actions are not all `none` or `refused` gets a `TapHandler` whose only effect is a short pressed overlay (white at 0.15 opacity, `PressArea.qml`, which also shows on a card of the page colour). `onTapped` and `onLongPressed` do nothing in M3. A card with `interactive: false` (unavailable) shows no feedback.
- Only the first touch point acts (a `TapHandler` with `acceptedDevices` and the default single-point behaviour; PLAN.md 10.1). A contact held over 30 s and the wake-only first touch (C33) belong to the gate and to blanking, both M4.
- Touch rotation is the platform's concern (PLAN.md 10.1, U6). M3 adds no touch transform.

## 3. Data flow

### 3.1 Which engine API each component uses

| Component | Engine API (existing in **bold**, new in plain) | Thread |
|---|---|---|
| Connection, reconnect, states | **`ConnectionSupervisor`**, **`EntitySession`**, **`EntityStore`**, **`ChangeBatcher`** | engine |
| Model import, re-import | **`StartupSequence`**, **`import_dashboard`**, **`load_model`** | engine |
| Section and card rectangles | **`column_layout`**, **`place_sections`**, **`place_cards`**, **`effective_grid_options`** | engine (presenter) |
| Layer screens | **`resolve_layer`**, **`LayerStore`**, **`PowerControl`** (ON only in M3) | engine |
| Markdown cards | **`TemplateSession.result`**, `markdown.tokenize` | engine |
| Every card's text and colours | `format.state_text`, `theme.card_style`, `icons.icon_for`, `visibility.evaluate` | engine |
| CardView and deltas | `present.Presenter` | engine |
| Stills | `ha.stills.StillsFetcher` | engine (fetch, header check), GUI pool (decode) |
| Graphs | `ha.history.StatisticsFetcher`, `ha.history.HistoryFetcher`, `ha.history.EnergyPrefs` | engine |
| Calendar, forecast | `ha.calendar.CalendarSession`, `ha.forecast.ForecastSession` | engine |
| Health and watchdog | **`HealthCounters`**, **`HealthReporter`**, **`LoopTick`**, **`SdNotifier`**, `health.GuiHeartbeat` | engine |
| GUI | `hapanel.ui.app`, `UiBridge`, `CardProxy`, `ViewRoot`, QML | main |

### 3.2 One state change to exactly one widget

The kitchen light turns on (PLAN.md 6, adapted to option C):

1. Engine thread: the store applies the `c` message and returns `Change(light.kitchen, CHANGED, {brightness})` (existing).
2. Engine thread: `ChangeBatcher` hands the batch to the presenter at most once per 16 ms (existing, `BATCH_SECONDS = 0.016`).
3. Engine thread: the presenter looks up `light.kitchen` in its `DependencyIndex` (entity id to card paths, built from each live node's `entity_refs` plus the entities its visibility conditions name). Here it finds one tile and the room button's sub-button.
4. Engine thread: for each path it rebuilds the `CardView` and compares it field by field with the last one sent. The tile's `stateText`, `background`, `iconColor` changed (an off or unavailable change also sends `nameColor` and `stateColor` when they differ; two other states with the same colours send no colour field); the room button's sub-button icon colour changed. Nothing else is touched.
5. Engine thread: one `UiFrame` with two `CardDelta`s goes to `UiSink.on_frame`.
6. Main thread: the queued slot finds the two `CardProxy` objects by path and sets the changed properties. Each property's notify signal fires once; only the bindings reading those properties re-evaluate and mark their items dirty.
7. Render thread: one frame is synchronised and drawn.

A test proves steps 3 to 6 (M3.2): in the Qt CI job, a signal spy on every `CardProxy` notify signal records which fire for a scripted change; exactly the expected (path, property) pairs may appear.

### 3.3 Startup and reconnect display states

| Moment | Engine state | Screen |
|---|---|---|
| Process start, before any network I/O | `LayerStore.load`, `load_model` read; `ConnState` none | LIMITED (or LOCKED if the last known state was locked, or if a persisted file is unreadable, D33) with "Home Assistant: connecting" |
| Connecting, retrying with backoff | `CONNECTING`, `RECONNECTING` | Same, with the state name |
| Connected, before the first fresh `console_state` | `CONNECTED`, `EntitySession.is_stale` true | Same; FULL is never drawn before fresh data (PLAN.md 4.2 step 1, L2) |
| Fresh `console_state` normal | `resolve_layer` FULL | Main view built from the model (Q6 on pre-building) |
| Socket drops while FULL | stale, `offline_seconds` counting | Values stay, status line "reconnecting since HH:MM" (`LayerResult.reconnecting`) |
| Offline past `[offline] limited_after_seconds` (600 s default, D12) | LIMITED | LIMITED screen |
| Template stale or errored | `TemplateResult.stale` or `.error` | Markdown card keeps the last text with a small stale mark, or shows a fixed "template error" line; never HA's error text |
| Still older than 30 s or failed | `StillDelta.age` | Last good still with an age marker |
| `auth_invalid` or HTTP 401 | `LATCHED` | TOKEN_REJECTED screen; the process stays up and keeps the watchdog fed (PLAN.md 12.6, latched is healthy) |
| HTTP 403 on the upgrade | `BANNED` | BANNED screen, retry every 300 s |
| Admin token | `ADMIN_REFUSED` | ADMIN_REFUSED screen, journalled, no retry |
| Import fails, last good model kept | `StartupSequence` keeps `_last_good` | Main view from the last good model plus the corner banner |

### 3.4 Stills data path

1. The presenter tells `StillsFetcher` which camera entities are wanted: those of live `picture-entity` nodes that are FULL and whose rectangles intersect the scroll viewport the GUI last reported.
2. `StillsFetcher` (engine thread) requests `GET /api/camera_proxy/<entity>` with the Bearer header on the HA host's HTTP port, only after `auth_ok` on the current connection (PLAN.md 4.10 item 2), every 10 s, reusing a still under 2 s old. The camera of a camera pop-up is requested every 2 s (`POPUP_REFRESH_SECONDS`, UNVERIFIED default, not measured on the Home Assistant host) while no live video is starting or playing there; a camera that keeps failing and a radar picture keep their slower rates. A 401 calls the auth latch (C8) and stops all HTTP. It checks `Content-Type: image/jpeg`, the 2 MiB cap, and reads width and height from the JPEG SOF header (both at most 4096) in pure Python before anything is decoded (C36).
3. The bytes travel in a `StillDelta` keyed by a slot id that the engine assigns per card (an integer, not an entity id).
4. The GUI decodes in a `QThreadPool` worker with `QImage.loadFromData(data, "JPEG")`, the format named explicitly (C57), and discards a result that arrives after 2 s. A failure keeps the last good image.
5. QML shows it through a `QQuickImageProvider` registered under a fixed id: `image://stills/<slot>/<generation>`. The provider returns only images the decode worker produced, so the `Image` source never names an HA URL, and the QML network access manager factory refuses every request anyway (C55, as in the spike's `RefusingNamFactory`).
6. A map card's tile takes the same path with `[map] tiles = true`: `GET /api/map_tiles/raster/<zoom>/<column>/<row>.png` on the HA host, PNG only, fetched like an uploaded image (again every 900 s while shown). A refused tile (403, 404, 502) stops nothing else, and the card shows a tile only when it is the one its pin was placed on.

## 4. Persistent state and the fake-store switch

### 4.1 Where UI state lives

M3 adds no persistent UI state of its own. Scroll position, measured heights and the current frame live in memory and start fresh after every restart. The files the panel writes are the engine's existing ones in the state directory (`--state-dir`, then `$STATE_DIRECTORY`, then `/var/lib/hapanel`, as `resolve_state_dir` already does): `auth-latch.json`, `model.json`, `layer.json` and `force-reload.json` (the last one is never written in M3: no caller sends a forced reload). There is no first-run prompt: a missing `model.json` or `layer.json` means first boot, which the engine already handles (LIMITED, then FULL once HA answers).

### 4.2 The switch: `HAPANEL_FAKE`

`HAPANEL_FAKE` is a new isolation switch, read by `Switches.from_env` with the others (D30 style: unset is the normal, safe production meaning).

| Value | Meaning |
|---|---|
| unset | Normal: the engine connects to the address from `HAPANEL_HA_URL` or `config.toml` (D32) |
| an absolute path to a scenario directory | Fake: no token is read, no address is resolved, `ConnectionSupervisor` is never built, no socket is opened. A `FakeSource` replays the scenario into the same `EntityStore`, `ChangeBatcher`, `StartupSequence`-equivalent import and presenter that the live path uses |

Rules, each enforced in code with a test:

- `HAPANEL_FAKE` together with `HAPANEL_HA_URL` refuses to start, naming both variables, so a test can never fall through to a real address. A `[ha] url` in the config file is ignored in fake mode and the start line says so.
- Fake mode forces read-only, actions off, bridge off; any switch set to the opposite refuses to start, as `hapanel shadow` does.
- The state directory in fake mode is `--state-dir` if given, else a new directory from `tempfile.mkdtemp(prefix="hapanel-fake-")` that the process removes at exit. It never falls back to `$STATE_DIRECTORY` or `/var/lib/hapanel`, so a fake run cannot overwrite a real panel's `model.json` or `layer.json`.
- The path must be absolute, must exist, and every file read must resolve under it (the offline loader's `PathEscape` rule).

Scenario directory layout (all synthetic; nothing copied from ha-config):

```
scenario/
  dashboard/            YAML tree, read by the offline loader (refuses !secret)
  dashboard.txt         the dashboard's relative path, for example "overview.yaml"
  registries.json       { "entities": [...], "devices": [...], ... }   as `hapanel import --registries`
  states.json           a get_states result                             as `hapanel import --states`
  themes/optimized.yaml optional theme
  templates.json        optional: template key or card path -> result text
  translations.json     optional: {"entity_component": {...}, "entity": {...}} resource maps of
                        frontend/get_translations; absent means no translations
  stills/<entity>.jpg   optional JPEGs, served through the same validation as live stills
  statistics.json       optional: statistic id -> list of {start, mean, max}
  energy.json           optional: {prefs: energy/get_prefs result, statistics: id -> list of {start, change}};
                        read by FakeEnergy, starts shifted by whole hours to the current hour (max 1 MiB, default, open to change)
  history.json          optional: {entity id: [{"s": state, "lu": epoch seconds}]} (the compressed rows of
                        history/history_during_period) for the windrose card's two sensors; read by FakeHistory, times
                        shifted so the newest row falls at the injected now; absent means the windrose data is
                        unknown (max 1 MiB, 16 ids, default, open to change)
  calendar.json         optional: {"anchor": "YYYY-MM-DD", "calendars": {calendar entity id: [events in the
                        calendar/event/subscribe shape]}}; read by FakeCalendar, every date shifted by whole local
                        days so the anchor is today; absent means every
                        calendar of the model is known empty (max 256 KiB, default, open to change)
  forecast.json         optional: {"anchor": ISO datetime, "forecasts": {weather entity id: {type: [entries in the
                        weather/subscribe_forecast shape]}}}, type hourly, twice_daily or daily; read by FakeForecast,
                        times shifted so the anchor falls on the injected now's hour (hourly) or local day; absent
                        means the forecast is not known and the radar card shows its fixed note (max 256 KiB,
                        default, open to change)
  script.jsonl          optional timeline: {"at": 2.0, "event": <subscribe_entities event>}
                        or {"at": 5.0, "conn": "RECONNECTING"}, {"at": 9.0, "conn": "CONNECTED"},
                        {"at": 12.0, "conn": "LATCHED"}; "loop": true repeats it
```

`script.jsonl` events use the real compressed `subscribe_entities` format, so they pass through `EntityStore.apply` exactly as live data does. A `"rate": N` line generates N synthetic changes per second over the tiles for load tests (M0.5 uses 1 Hz over 30 tiles). The repository ships `tests/fixtures/scenarios/overview-synthetic/`, a synthetic dashboard shaped like the Overview (same section count, card types and grid options, made-up entity ids), used by the UI tests and by agents. Agents and tests run `hapanel panel` only with `HAPANEL_FAKE`; the test guard in `tests/conftest.py` still blocks every non-loopback socket.

## 5. Engine changes required

Every item is new unless marked "change". Each is pure Python, imports no Qt (the AST test in `tests/test_engine_has_no_qt.py` keeps covering `src/hapanel/engine`), and is tested offline.

| # | Module, method or field | What it does | Slice |
|---|---|---|---|
| E1 | `hapanel.engine.present` (new package): `CardView` per type, `CardTree`, `CardDelta`, `UiFrame`, `LayerView`, `ConnView` | Frozen view model types | M3.2 |
| E2 | `present.Presenter` with `DependencyIndex` | Entity id to card paths, rebuild and diff, one frame per batch; implements `ChangeSink.on_changes` | M3.2 |
| E3 | `present.UiSink` protocol (`on_frame`) | The only call from engine to GUI | M3.1 |
| E4 | `hapanel.engine.runtime.PanelRuntime` | Composes config, switches, supervisor or fake source, startup, sessions, layer, presenter, stills, history, health; runs its loop in a thread; `ui_input(msg)` and `gui_heartbeat()` entry points | M3.1 (fake), M3.3 (live) |
| E5 | `hapanel.engine.fake.FakeSource` and scenario reader | Section 4.2 | M3.1 |
| E6 | Change: `Switches` gains `fake: Path | None` (`HAPANEL_FAKE`) with the mutual-exclusion rule | Section 4.2 | M3.1 |
| E7 | Change: `Switches.media` becomes `off`, `stills` or `on` (`HAPANEL_MEDIA=stills`), if Q5 is accepted | Lets the bench fetch stills with no live video path enabled | M3.7 |
| E8 | Change: `StartupSequence` gains a public `load_last_good()` (today `_load_last_good` runs only inside `on_connected`) | So the runtime reads `model.json` and its unreadable flag before any network I/O (PLAN.md 4.2 step 1) | M3.3 |
| E9 | Change: `StartupSequence` fetches `frontend/get_themes` and `frontend/get_translations` and subscribes `themes_updated` (deferred from M1) | Theme tokens and translated states | M3.2 (themes), M3.4 (translations) |
| E10 | Change: `LayerResult` or `LayerView` carries the `ConnState` name and the last fresh time | LIMITED shows "connecting" or "reconnecting since"; today `LayerResult` has only `reconnecting` | M3.1 |
| E11 | Change: `subscription_ids` adds `sun.sun` when a horizon card is live, and the weather entity of a weatherwise placeholder | Implicit dependencies (dashboard-inventory.md 2.1) | M3.10, M3.11 |
| E12 | `hapanel.engine.visibility.evaluate(conditions, host, store, ctx)` | Runtime evaluator for `state`, `state_not`, `numeric_state`, `and`, `or`, `not`, `screen` (against the viewport width), `user`; same grammar `entities.py` extracts | M3.4 |
| E13 | `hapanel.engine.format` | State text: units, `display_precision` from the entity registry, translated states, timestamps in HA's time zone; goldens per PLAN.md 5.8 (U25) | M3.2 (minimal), M3.4 |
| E14 | `hapanel.engine.theme` | Theme tokens and `card_style` (section 2.4) | M3.2 |
| E15 | `hapanel.engine.icons` | `mdi:` name to codepoint, domain and state default icons | M3.4 |
| E16 | `hapanel.engine.markdown` | own tokenizer: text to blocks and plain-text runs with the tag allowlist (C16); no `python3-markdown-it` (departs from PLAN.md 12.5) | M3.6 |
| E17 | `hapanel.engine.ha.stills.StillsFetcher` | Section 3.4, C36, latch on 401 | M3.7 |
| E18 | `hapanel.engine.ha.history`: `StatisticsFetcher`, `EnergyPrefs`, `HistoryFetcher` | `recorder/statistics_during_period` (hourly at 20 past), `energy/get_prefs`, `history/history_during_period` every 900 s (PLAN.md 4.6) | M3.8 to M3.10 |
| E19 | `hapanel.engine.ha.calendar.CalendarSession`, `hapanel.engine.ha.forecast.ForecastSession` | `calendar/event/subscribe`, `weather/subscribe_forecast` | M3.9, M3.11 |
| E20 | `present.charts` | Series to points in card pixels, non-finite values rejected and every coordinate clamped to the axis box (C56) | M3.8 |
| E21 | Change: `hapanel.engine.layout` gains `content_height(node, width, measured)` per type | Fixed heights for structural cards; the GUI's measured height for text-flow cards (markdown, calendar list), section 6.3; a drawn entities card is as tall as its rows (`rows_height`) and ignores a measured height | M3.2 |
| E22 | `hapanel.engine.health.GuiHeartbeat` and change: the watchdog ping also requires a GUI heartbeat under 10 s old (PLAN.md 12.6) | A hung GUI with a live engine stops the pings | M3.3 |
| E23 | Change: `HealthReporter` adds `frames`, `deltas`, `max_batch_ms` and sampled `latency_ms` counters | Bench measurement (section 6) | M3.13 |
| E24 | Change: `config.toml` `[display]` gains `scale` (a number, default 1.0) | Logical viewport width for geometry, Q2 | M3.2 |
| E25 | Change (outside `engine`): `hapanel.settoken` restarts whichever of `hapanel.service` and `hapanel-shadow.service` is enabled | Section 9.4 | M3.12 |
| E26 | Change (outside `engine`): `hapanel.cli` gains `hapanel panel [--config PATH] [--state-dir DIR]`, which imports `hapanel.ui` lazily so the other commands never load Qt | Entry point | M3.1 |

## 6. Scale and the update budget

### 6.1 Size

- Main view: 97 card nodes, 104 explicit entity ids, 4 view badges (dashboard-inventory.md, Bottom line and 2.1). Of the 97 nodes, 11 are pop-up containers (not drawn) and 6 are decluttering wrappers replaced at import. Several room-button entity ids are generated from templates and may not exist; they hide behind visibility rules (dashboard-inventory.md 2.1). The real counts after import come from Sean's `hapanel import` run (U23); the design does not depend on the exact number.
- Live objects in FULL: about 80 to 90 `CardProxy` objects and their QML items, plus the four still slots. That is far below anything that stresses a `QQmlEngine`; the M0.5 scene uses 30 tiles at 1 Hz (PLAN.md 14.1).
- Subscription: the model's references, candidate sets, the control set and the camera allowlist, through the existing `subscription_ids`.

### 6.2 Update-rate budget

The real rate of state changes on the main view is UNVERIFIED. The M2 shadow logs a count line after every change batch, so Sean's seven-day M2 soak already measures it; the M3 bench uses that number. Until then the design budget is the PLAN.md 6 table: at most one batch per 16 ms; engine parse plus apply under 2 ms; GUI property sets and bindings under 2 ms per batch; frame under 16 ms at the panel's native resolution; idle app CPU under 2 percent of one core; under 100 ms from socket receive to glass. The clock card ticks once a minute unless its format shows seconds, so an idle panel draws at most one frame a minute from the clock.

### 6.3 Geometry and measured heights

Cards with fixed `rows` and the structural cards (tile, heading, glance, gauge, the clock) get their height from engine tables, and so do entities cards, generated ones included (fixed row heights, `rows_height`). Text-flow cards (markdown, the calendar list) need font metrics the engine does not have, so their QML item reports its `implicitHeight` for the width the engine gave it; the GUI posts it to the engine (`ui_input(MeasuredHeight(path, width, height))`), the presenter stores it, re-runs `place_cards` and `place_sections`, and sends new rectangles only for cards that moved. A report is sent only when the height changes by 1 px or more, and the presenter re-lays out at most once per batch, so the loop settles in one or two frames. The acceptance check is PLAN.md 14.2: every rectangle within 4 px of Sean's browser dump at the panel's logical size, with the same live text on screen.

### 6.4 What is measured on the bench, and against which M0 target

| Measurement | How | Target (PLAN.md 6, 14.1; all UNVERIFIED, U42) |
|---|---|---|
| Idle app CPU, FULL, no changes | `pidstat` over 10 min; health line | under 2 percent of one core (M0.5 idle) |
| Frame time while a tile updates | `QSG_RENDER_TIMING=1` | under 16 ms at native resolution (M0.5) |
| Socket-to-glass latency | `UiFrame.received_at` against the `frameSwapped` that follows the delta, sampled 1 in 50, logged as `latency_ms` | under 100 ms (PLAN.md 6) |
| Batch cost on the GUI thread | time inside the frame slot, `max_batch_ms` | under 2 ms per tile change |
| Scripted load | fake scenario at the observed M2 rate, then at 10 times it | no frame over 16 ms caused by the GUI slot; no batch backlog |
| RSS and `memory.peak` | existing health line | under 600 MB (M2 target) |
| Geometry | Sean's rectangle dump compared by a tool (M3.13) | every rectangle within 4 px |
| Scene build time on entering FULL | engine and GUI timestamps | recorded; decides Q6 |

If M0 changes a target (for example D5 picks `eglfs`, or the frame budget moves), the M3 bench uses M0's recorded value, not this table.

## 7. Data that is deleted or overwritten

M3 deletes no user data. It overwrites, atomically and with the existing code paths:

- `layer.json`: written for the first time by M3, through `LayerStore.save` (temp file, fsync, `os.replace`), on each fresh `console_state` change.
- `model.json` and `auth-latch.json`: as in M2, unchanged code.
- In fake mode only, the process removes the temporary state directory it created itself with `mkdtemp`, and nothing else. A `--state-dir` given by the caller is never removed.
- Package upgrades replace program files; `/etc/hapanel/config.toml` stays a conffile, so dpkg keeps local edits.

No step needs the gated-workflow treatment of the staged-build method.

## 8. Milestones inside M3

Each slice is small, shippable and tested, holds at most about four items, and keeps "tests pass", "CI passes" and "seen working on the bench" as separate statements. The first build run holds only M3.1 and M3.2: the layer screens and the main view (PLAN.md Next steps: "the first UI run holds two screens").

| Slice | Items (at most four) | Tests | Needs |
|---|---|---|---|
| **M3.1 Layer screens** (first run) | (1) Qt CI job in `debian:trixie` with a smoke test; (2) the static QML lint (section 8.1) and the refusing network access manager factory; (3) E3, E4 (fake path only), E5, E6, E10: `UiSink`, `PanelRuntime`, `FakeSource`, `HAPANEL_FAKE`; (4) `hapanel panel` (E26) with the root QML and the LIMITED, LOCKED and three no-data screens | Engine: runtime and fake source on Windows and CI. Qt: each screen loads with no QML warning; a scripted `conn` timeline switches screens; NAM refusal; lint | none |
| **M3.2 Main view with tiles** (first run) | (1) E1, E2: presenter, dependency index, diff; (2) E14 theme tokens and `card_style`, E13 minimal formatter, E24 `[display] scale`; (3) E21 heights and the Flickable main view placed from engine geometry; (4) `Tile.qml` and `Placeholder.qml` (every other type draws as a placeholder) | Engine: CardView goldens per tile state; diff sends only changed fields. Qt: the one-change-one-widget spy test; item rectangles equal engine placements within 0.5 px | M3.1 |
| M3.3 Live source | (1) E4 live path on the real supervisor and startup; (2) E8 load before network, `LayerStore` writes; (3) E22 GUI heartbeat in the watchdog; (4) stale and reconnecting markers | Against `tests/fakeha.py` on 127.0.0.1 only: boot LIMITED, FULL after fresh data, reconnect marker, LIMITED after the offline limit, latched screen without exit | M3.2 |
| M3.4 Rows and conditions | (1) E12 visibility evaluator; (2) E15 icons and E9 translations; (3) heading, badges, glance, conditional; (4) entities rows and auto-entities child | Engine tables per condition kind; QML load tests | M3.3 |
| | **Status: M3.4 is built** (engine, presenter and QML): the visibility evaluator, icons and translations, heading, glance, view badges and conditional, the entities card with its rows, and the auto-entities child that follows state changes live (rows added and removed in sort order, the card hidden while empty and the gap closed, one update per batch, no new tree). Tests pass locally; the Qt tests run only in the CI qt job. All pixel heights remain UNVERIFIED (M3.13). | | |
| M3.5 Containers and room buttons | (1) stacks, grid, `vertical-stack-in-card`; (2) bubble room button with sub-buttons (inert); (3) clock; (4) weather-forecast current | Geometry of nested children; press feedback does nothing else (no call reaches any sender) | M3.4 |
| M3.6 Markdown | (1) E16 tokenizer; (2) markdown card with plain-text runs; (3) measured-height loop; (4) stale and error markers | Tokenizer table including hostile input (tags, images, links shown literally); height loop settles | M3.5 |
| | **Status: M3.6 is built** (tokenizer, presenter view, QML card, measured-height loop, stale and error markers). Tests pass locally; the Qt tests, including the loop's settle test, run only in the CI qt job. All pixel sizes remain UNVERIFIED (M3.13). | | |
| M3.7 Stills | (1) E17 fetcher with C36 checks; (2) E7 `HAPANEL_MEDIA=stills`; (3) image provider and explicit-JPEG decode (C57); (4) visibility-driven polling | Fetcher against a loopback fake with bad types, sizes, headers and a 401 (latches); decode refuses PNG bytes labelled JPEG | M3.6 |
| | **Status: M3.7 is built** (fetcher, switch, poller, picture view, explicit-JPEG decode, image provider, `PictureEntity.qml`, scroll-window report). Tests pass locally; the Qt tests run only in the CI qt job. All pixel sizes remain UNVERIFIED (M3.13). | | |
| M3.8 Gauge and statistics | (1) gauge in Shapes; (2) E18 statistics fetcher; (3) E20 chart points; (4) statistics-graph | C56: NaN, infinities and huge values are dropped or clamped | M3.7 |
| | **Status: M3.8 is built** (gauge view and `Gauge.qml`, statistics fetcher, chart points, graph view and `StatisticsGraph.qml`). Tests pass locally; the Qt tests run only in the CI qt job. All pixel sizes remain UNVERIFIED (M3.13). |
| M3.9 Energy and calendar | (1) energy prefs and statistics; (2) energy-usage bars; (3) E19 calendar; (4) calendar week list | Fixtures for both | M3.8 |
| | **Status: M3.9 is built** (energy prefs and statistics fetcher, energy-usage view and `EnergyUsageGraph.qml`, `CalendarSession`, calendar week list view and `CalendarList.qml`). Tests pass locally; the Qt tests run only in the CI qt job. All pixel sizes remain UNVERIFIED (M3.13). |
| M3.10 Degraded natives | (1) history fetcher; (2) windrose; (3) horizon with E11 `sun.sun`; (4) static power flow | Bins, arc and node values from fixtures | M3.9 |
| | **Status: M3.10 is built** (history fetcher, windrose view and `Windrose.qml`, horizon view with the E11 `sun.sun` subscription and `Horizon.qml`, static power flow view and `PowerFlow.qml`). Tests pass locally; the Qt tests run only in the CI qt job. All pixel sizes remain UNVERIFIED (M3.13). |
| M3.11 Forecast and pictures | (1) E19 forecast session; (2) weatherwise placeholder with the hourly strip; (3) picture-glance (Q10); (4) coverage check that no main-view node is a placeholder except the radar | The PLAN.md 14.2 M3 exit rule as a test over the synthetic scenario | M3.10 |
| | **Status: M3.11 is built** (E19 `ForecastSession` and the E11 weather entity of a live radar card, `RadarView` and `Radar.qml` with the hourly strip, `PictureGlanceView` and `PictureGlance.qml` with the `/api/image/serve/` image through the stills fetcher, and the coverage check `tests/test_main_view_coverage.py`). Tests pass locally; the Qt tests run only in the CI qt job. All pixel sizes remain UNVERIFIED (M3.13). A native `weather-forecast` card stays current-only by design (the strip is on the radar card only, D17). The coverage check covers the synthetic scenario, not the real dashboard, and leaves pop-ups out because they are not main-view nodes. A media-source or `/local/` picture-glance image path stays a stated gap: the image area is empty. |
| M3.12 Packaging | (1) `debian/control` Depends for Qt and QML; (2) `qtquickcontrols2.conf` and QML install; (3) `hapanel.service` and the D5-dependent session unit; (4) E25 set-token and `Conflicts=` with the shadow | `tests/test_debian_files.py`, QML import-to-Depends test, CI `deb` job installs and runs `hapanel panel` against a fake scenario with `offscreen` | M3.11 and D5 |
| | **Status: M3.12 is built** (Depends and the import-to-Depends test, `qtquickcontrols2.conf` and the QML package data, `hapanel.service`, `hapanel-session.service` with the read-only labwc configuration (labwc variant only), E25 in `hapanel-set-token`, the library triggers, the CI `deb` job steps that install the package, run `systemd-analyze verify` on the new units and run `hapanel panel` offscreen, and the bench steps, rollback and man page). Tests pass locally; the `.deb`, lintian, `systemd-analyze verify` and the offscreen run happen only in CI and are UNVERIFIED until CI has run them. Nothing has run on a Pi: the session design, the sandbox of both units, full screen under Wayland and every example file are UNVERIFIED until M0.9 (U15, U16, U43, H6). The package installs the units and enables and starts none of them. `hapanel-recovery.service` came later (9.3). No blanking, `wlopm` or touch action (M4), no counters or measurement table (M3.13). | | |
| M3.13 Bench acceptance | (1) E23 counters; (2) `tools/geometry-dump/` (the browser script Sean runs and a comparator); (3) `docs/BENCH.md` M3 section; (4) the measurement table of 6.4 filled in by Sean | Comparator unit tests; runbook test | M3.12 |
| | **Status: the M3.13 tools are built** (the E23 counters, `tools/geometry-dump/`, `tools/make_load_scenario.py`, BENCH.md section 6). Nothing is measured yet: item 4, the results table, is Sean's to fill in on the Pi, and every pixel size stays UNVERIFIED until the geometry comparison passes. | | |

### 8.1 How QML and the view models are tested

- **Engine (presenter, formatter, theme, visibility, markdown, icons, fetchers, runtime, fake source).** Plain pytest, in the existing `check` job and on Windows. This is where nearly all logic lives.
- **Static QML lint (runs everywhere, no Qt).** A pure-Python scan of `src/hapanel/ui/qml/**/*.qml` that fails on: a `Text`, `Label`, `TextEdit` or `TextArea` without `textFormat: Text.PlainText` (C55), and a `textFormat` other than `Text.PlainText` in any block, wrapper and inline component included (`TextInput` and `TextField` have no `textFormat` property, so they are plain text by type and exempt, and any `textFormat` on them is flagged); a non-literal `placeholderText` on a `TextField` or `TextArea` (its placeholder is an AutoText `Text`); an `Image` or other non-Loader `source` that is not a fixed literal or a literal `image://stills/` or `qrc`/relative literal; `RichText`, `StyledText`, `MarkdownText`; `createQmlObject`; a `Loader` whose `source` or `sourceComponent` is not a literal or a fixed registry lookup; `XMLHttpRequest`, `Qt.openUrlExternally`, `PathSvg`, `import QtQuick.VectorImage`; and any `import` not on the allowlist that matches `debian/control`. The Qt Text documentation is why: `textFormat` defaults to `Text.AutoText`, which treats text with an HTML tag on its first line as styled text, and styled text "includes loading images remotely over the network"; the same page recommends `Text.PlainText` for untrusted content (https://doc.qt.io/qt-6.8/qml-qtquick-text.html).
- **Qt job (new, CI only).** A `debian:trixie` container pinned by digest, as the `deb` job is. It installs from apt only: `python3-pyside6.qtcore`, `.qtgui`, `.qtqml`, `.qtquick`, `.qtnetwork`, `.qttest`, `qml6-module-qtquick`, `qml6-module-qtquick-shapes`, `qml6-module-qtquick-controls`, `qml6-module-qtquick-layouts`, `qml6-module-qtquick3d`, `qml6-module-qttest` (6.8.2+dfsg-7, https://packages.debian.org/trixie/qml6-module-qttest), `python3-aiohttp`, `python3-yaml` and `pyside6-tools` for `pyside6-qmllint` (https://packages.debian.org/search?searchon=contents&keywords=qmllint&mode=filename&suite=trixie&arch=arm64). The test-only tools (pytest at the repository's pinned version) go into a venv created with `--system-site-packages`, so PySide6 is Debian's and pytest is the pinned one. The job sets `QT_QPA_PLATFORM=offscreen` and `QT_QUICK_BACKEND=software` (Qt Quick's software adaptation, which needs no GPU; ui-toolkit.md 5.1). A guard test asserts that `PySide6.__file__` is under `/usr/lib/python3/dist-packages`, so a PyPI wheel can never be what the tests ran against. Tests: every registry component loads with a dummy `CardView` and produces no QML warning (warnings are captured and fail the test); the change-spy test; rectangle comparison through `mapToItem`; screen switching by scripted frames; NAM refusal. Loading was verified in CI run 49431771410. Whether `offscreen` plus the software backend renders Qt Quick Controls Basic and Shapes in this container is proven by `tests/qt/test_render.py`, which grabs a window's pixels (UNVERIFIED until it has passed in CI); the fallback is `QT_QPA_PLATFORM=minimal` or `xvfb-run` with Debian's `xvfb`. The job can run on `ubuntu-latest` (amd64) for speed; the arm64 `deb` job keeps checking the release architecture (Q9).
- **Windows.** No Qt: the engine tests and the static lint run; the Qt tests skip with a stated reason when `PySide6` is absent. PySide6 must not be installed from PyPI on the development machine for these tests, because the wheel bundles a different Qt (PLAN.md 2.3). Whether a `debian:trixie` container under WSL on Sean's machine can run the Qt job locally is UNVERIFIED.
- **Bench.** The only place frame time, latency, touch and geometry against the dump are measured.

## 9. Packaging changes

### 9.1 Depends

PySide6 is not added to `pyproject.toml` (pip would fetch the wheel); the Qt packages are named in `debian/control` by hand, in addition to `${python3:Depends}`:

- `python3-pyside6.qtcore`, `python3-pyside6.qtgui`, `python3-pyside6.qtqml`, `python3-pyside6.qtquick`, `python3-pyside6.qtnetwork` (the refusing factory); all built from `pyside6` 6.8.2.1-4 (https://packages.debian.org/source/trixie/pyside6).
- `qml6-module-qtquick`, `qml6-module-qtquick-shapes`, `qml6-module-qtquick-controls`, `qml6-module-qtquick-layouts` (PLAN.md 2.4).
- `qml6-module-qtquick3d` (6.8.2-5, https://packages.debian.org/trixie/qml6-module-qtquick3d) for the home view. The scene is QML only, with built-in shapes, so `python3-pyside6.qtquick3d` and `qml6-module-qtquick3d-helpers` are not needed. That its dependency closure stays clear of `qml6-module-qtquick-vectorimage` is UNVERIFIED until the `deb` job has run. The QML does not write `import QtQuick.Window`, so `qml6-module-qtquick-window` is not needed directly (it comes with Controls anyway).
- `qt6-wayland` under labwc (PLAN.md 2.4). Not needed under `eglfs`.
- Not `python3-markdown-it`: the panel has its own tokenizer, `hapanel.engine.markdown` (E16), so the package is not needed. This departs from PLAN.md 12.5.
- Not `libpam-systemd`: it is not in the confirmed lists, so it is UNVERIFIED and stays out of `Depends`.
- Fonts: per Q3 and Q4.
- Never `qml6-module-qtquick-vectorimage` (PLAN.md 2.4): the `deb` CI job adds a check that it is absent from the installed dependency closure, and the static lint forbids its import.
- No GStreamer package in M3; they join in M5 with the media code.

A static test maps every `import` line in the QML files to a Depends entry, which is the hand-kept equivalent of `dh_qmldeps` (PLAN.md 2.4). `dh_qmldeps` is not used yet because its behaviour with QML installed as Python package data is UNVERIFIED.

### 9.2 QML files and the style

QML files ship as package data of `hapanel.ui` (`hapanel/ui/qml/...`, added to `[tool.setuptools.package-data]`), loaded from the module's own directory, never from a path built from data. `qtquickcontrols2.conf` (`[Controls] Style=Basic`) ships beside them, and `hapanel.ui.app` sets `QT_QUICK_CONTROLS_CONF` to its path before `QGuiApplication` is created, as the spike does. A Qt test asserts the active style is Basic.

### 9.3 Units, and where D5 matters

The QML, the engine and the tests do not depend on D5. What does:

| Item | labwc (PLAN.md default) | `eglfs` |
|---|---|---|
| Session | `hapanel-session.service` starts labwc as `hapanel` on seat0 and tty1 (PLAN.md 12.2), with the read-only labwc configuration (C54) | No session unit; `hapanel.service` itself takes the logind session (`PAMName=`, `TTYPath=/dev/tty1`, `Conflicts=getty@tty1.service`) to get DRM master |
| Platform | `QT_QPA_PLATFORM=wayland`, `WAYLAND_DISPLAY`, `XDG_RUNTIME_DIR` in the unit | `QT_QPA_PLATFORM=eglfs`, `QT_QPA_EGLFS_KMS_CONFIG` naming the display card (ui-toolkit.md 3, item 5, reported, UNVERIFIED) |
| Rotation | `wlr-randr` in labwc's autostart; QML rotation 0 | QML root rotation from `config.toml [display] rotation`; the viewport item reports the rotated width (the spike's `sceneRotation` pattern) |
| Sandbox | As built: `ProtectHome=yes` and the shared `/run/hapanel-session` (U43; the first design was `ProtectHome=tmpfs` with `BindPaths=/run/user/<uid>`); `DeviceAllow` for the render node | `DeviceAllow` for the display card and the input devices |
| Blanking (M4, not M3) | `wlopm` | C++ only (PLAN.md 11.3) |

`hapanel.service` (PLAN.md 12.6): `Type=notify`, `WatchdogSec=30s`, `Restart=always`, `RestartSec=5`, the start limits, the four switches set explicitly (`HAPANEL_READONLY=1`, `HAPANEL_ACTIONS=off`, `HAPANEL_BRIDGE=off`, `HAPANEL_MEDIA=stills` per Q5), `LoadCredential=` as the shadow does, `StateDirectory=hapanel`, and the 12.4 sandbox subset that a GUI client allows. It has no `RestartPreventExitStatus=5 7`: from M3 a latched or admin-refused panel stays up on its screen and keeps the watchdog fed (PLAN.md 12.6; ARCHITECTURE.md 13). `MemoryDenyWriteExecute=yes` breaks the QML JIT unless `QV4_FORCE_INTERPRETER=1` is set (PLAN.md 12.4, U15); M3 ships without it until M0.9 measures the cost. `hapanel-recovery.service` (the `OnFailure` screen) was not in M3; it now exists with `hapanel-retry.service`, which starts the panel again after 5 minutes (ARCHITECTURE.md, "Recovery screen and retry"; UNVERIFIED on the Pi).

As built (M3.12, labwc variant only, since M0 has not run): `data/systemd/hapanel.service` has the keys above plus `Requires=` and `After=hapanel-session.service`, `Conflicts=hapanel-shadow.service`, `IPAddressDeny=any` with the address in a drop-in (`/etc/hapanel/panel-ha-address.conf.example`, copied by Sean), `DevicePolicy=closed` with `DeviceAllow=char-drm rw` and `SupplementaryGroups=video render` in place of `PrivateDevices`, and no `MemoryDenyWriteExecute`. It has no `BindPaths=` of `/run/user/<uid>`: the uid is dynamic and the uid specifier in a system unit is root's, so the session unit's `RuntimeDirectory=hapanel-session` is the shared socket directory and `XDG_RUNTIME_DIR` points at it in both units (default, open to change; the logind path with `BindPaths=` is the alternative), which also keeps `ProtectHome=yes` instead of `tmpfs`. `hapanel-session.service` runs labwc as `hapanel` on tty1 with `/etc/hapanel/labwc`, and has no `[Install]` section. The package installs the units and enables and starts none of them (`--no-enable --no-start`), so an upgrade leaves `getty@tty1` untouched; it restarts a running shadow once, as before, which resets its counters. The logind drop-in, the udev touch rule and the output and rotation file are system-wide, so they are examples under `/usr/share/doc/hapanel/examples`, with their manual step and undo in `docs/BENCH.md` section 4; the panel install and rollback are sections 4 and 5 there.

The unit's sandbox lines and the session design are UNVERIFIED until M0.9 and pi-platform.md 12 test H6 (U16, U43).

### 9.4 The headless shadow and the panel together

As built in M3.12: `Conflicts=hapanel-shadow.service` is in the unit, `hapanel-set-token` implements E25 (it refuses with a fixed message when both units are enabled), and `debian/hapanel.triggers` and `debian/hapanel.postinst` are as described in the last item below. `docs/BENCH.md` section 4 stops and disables the shadow before it enables the panel.

- Both run the same engine against the same state directory and would both write `model.json` and `auth-latch.json`, and both would hold a WebSocket to production. `hapanel.service` therefore declares `Conflicts=hapanel-shadow.service`, so systemd never runs both.
- The panel's engine logs the same counts and health lines as the shadow, so the panel replaces the shadow on the bench once M3.12 is installed. The shadow unit stays in the package for headless diagnosis (for example `--digest` spot checks) and keeps its current behaviour.
- `hapanel-set-token` restarts whichever of the two units is enabled (E25); if both are enabled it refuses with a fixed message naming both, because that configuration is a mistake.
- The dpkg trigger in `debian/hapanel.triggers` gains the Qt library paths, so a Qt upgrade restarts `hapanel.service` in the same way (PLAN.md 12.5). The exact paths are `libQt6Core.so.6`, `libQt6Gui.so.6`, `libQt6Network.so.6`, `libQt6Qml.so.6`, `libQt6Quick.so.6` and the `qt6` directory under `/usr/lib/aarch64-linux-gnu` and `/usr/lib/x86_64-linux-gnu`. The `triggered` branch of `debian/hapanel.postinst` try-restarts `hapanel-shadow.service` and `hapanel.service` (a running shadow is restarted too, which is harmless because it does not load Qt; a stopped unit is never started) and never `hapanel-session.service`.

## 10. Questions for Sean (answered)

Answered 2026-12-14: Sean accepted every recommended default below (PLAN.md D39).

| # | Question | Recommended default | Why |
|---|---|---|---|
| Q1 | Replace PLAN.md 4.5's per-entity `EntityProxy` with the per-card view model (section 1.2)? | Yes | Keeps formatting, the card-mod rule and visibility in tested engine code; QML stays layout and bindings only; sends nothing when a change does not alter what a card shows |
| Q2 | The panel's native resolution and the scale for the logical viewport (U7) | Add `[display] scale`, default 1.0, until the panel is known | Geometry and the 4 px acceptance depend on the logical width; nothing else does |
| Q3 | Icon font: Debian's `fonts-materialdesignicons-webfont` is 1.6.50 (old), so vendor the upstream MDI font and its name table, pinned by version and sha256, inside the `.deb`? | Vendor upstream v7.4.47 (the tag ui-toolkit.md 5.1 names), with its licence file; the coverage report lists any `mdi:` name the table lacks | It is a data asset, not code, so the no-pip rule is not at stake; the Debian font very likely lacks icons the dashboard uses (UNVERIFIED which). The alternative is the Debian font plus a fallback glyph for missing names |
| Q4 | Text font (U27) | `fonts-roboto` from Debian until U27 is read from the pinned frontend | Commonly HA's default (UNVERIFIED), in Debian, and the geometry dump will show any metric difference |
| Q5 | Give `HAPANEL_MEDIA` a third value, `stills`? | Yes: `off`, `stills`, `on`; the bench unit uses `stills` in M3 | Today `off` blocks stills and `on` would also allow live video once M5 code exists; `stills` keeps the switch's meaning exact |
| Q6 | Pre-build the main view hidden at boot from the cached model (PLAN.md 11.4), or build it on entering FULL? | Build on entering FULL; measure the build time on the bench and pre-build only if it exceeds 1 s | Simpler and holds no card items while LIMITED or LOCKED (C30); measure before optimising |
| Q7 | LOCKED in M3 without the keypad, and `owner_override` without the "end override" button? | Yes; both arrive in M4 with the gate (built in M4.2; the keypad is off by default, D11) | M3 is read-only (PLAN.md 14.2); an inert keypad on a lock screen would mislead |
| Q8 | Shadow and panel never run together (`Conflicts=`), the panel replacing the shadow on the bench? | Yes | Shared state files and a doubled production connection |
| Q9 | Qt CI job on amd64 rather than arm64? | amd64 for the Qt tests; the arm64 `deb` job stays and also runs one `hapanel panel` smoke test | Faster runners; the arm64 job still proves the release architecture |
| Q10 | picture-glance's uploaded vehicle image: accept only JPEG under the stills rule? | Answered 2026-12-23: JPEG and PNG for an uploaded image; a camera still stays JPEG only | PLAN.md 8.2: any other image from HA follows the stills rule or is not shown |
| Q11 | Markdown inline bold and italic: draw them as word-level plain-text items in a `Flow`, or only block structure? | Word-level runs in a `Flow`, measured; drop inline styling if a markdown card costs more than 2 ms to rebuild | Keeps the look of the T1 and T3 cards without any rich-text parser (C16, C55) |
| Q12 | Press feedback on tappable cards in M3, with no action? | Yes, feedback only | Shows the touch path works on the bench without sending anything |
| Q13 | The geometry dump: Sean runs a small browser script at the panel's logical size and commits its JSON to the bench notes (not the repository)? | Yes; M3.13 supplies the script and a comparator | PLAN.md 5.6 and 14.2 make the dump the acceptance test; the dump holds card paths and rectangles only |

## Unverified items in this document

- Every performance target (U42); the real update rate (from the M2 soak).
- That a PySide6 6.8 signal emitted from a plain Python thread with an explicit queued connection runs its slot on the main thread in this codebase (standard Qt behaviour; proven by the M3.1 test).
- That `offscreen` plus `QT_QUICK_BACKEND=software` renders Controls Basic and Shapes in the trixie container (QML loading: CI run 49431771410; rendering: `tests/qt/test_render.py`, not yet passed in CI).
- Which `mdi:` icons Debian's 1.6.50 font lacks; HA's default font (U27); the panel resolution (U7).
- The session and sandbox design for a GUI unit (U16, U43, U15) and the `eglfs` KMS configuration. As built in M3.12, all of it is untested on a Pi: the `XDG_RUNTIME_DIR` choice of 9.3, `DeviceAllow=char-drm`, the seccomp filter with Mesa and Qt, full screen under Wayland, the labwc configuration and the three example files.
- That the CI `deb` job steps of M3.12 (install, `systemd-analyze verify` of the new units, `hapanel panel` offscreen) pass; they have not run.
- `libpam-systemd` (not in the confirmed package lists, so not in `Depends`) and `wlopm` (M4).
- `dh_qmldeps` behaviour with QML installed as Python package data.
- Whether a trixie container under WSL can run the Qt tests on Sean's machine.
- The order of cards inside each section in the wireframe, which is from the inventory's line citations and the photo description, not from reading `overview.yaml` for this document.
