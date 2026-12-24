# To do and pending work

State of 2026-12-24, after pull requests 85 to 91. This is the one list of open work. Remove an item in
the pull request that finishes it, and add new ones here. An item marked **owner** needs a decision,
a purchase, or work on the Raspberry Pi or in Home Assistant, and cannot be finished in this
repository alone.

"Hn" and "P-x" are the numbers of the private plan. This repository is public, so the details of
the Home Assistant changes stay in that plan.

The panel runs on the wall, **read-only on purpose**: it shows the dashboard and stills and calls
no service.

## 1. Next

- [ ] **Set the forecast source of the metro radar card.** (owner) After the upgrade, add
      `[weather] forecast_entity` to the panel's config with a weather entity that has hourly
      data (`docs/BENCH.md` section 7), restart, and check that the strip shows hours and
      temperatures.
- [ ] **Add the camera of the metro radar card.** (owner) The card says `Radar not available on
      this display` because `[cameras] radar` has one camera for two radar cards. Add a second
      Generic Camera in Home Assistant and its id to both lists (`docs/BENCH.md` section 7).
- [ ] **Look at the current version on the wall.** (owner) New since the last picture: the radar
      pictures, kilowatts from 1,000 W, the outlook on the metro radar card, two-line tile texts,
      the titles above grids and stacks.
- [ ] **Today flow card shows 0 Wh for solar.** (owner) The sensor counts down, so the card needs
      `invert_state: true` under `solar` in the dashboard file. No change to the panel.
- [ ] **Start both axes of the solar history graph at 0.** (owner) Add `min_y_axis: 0` to the
      statistics-graph card in the dashboard file, then refresh the dashboard in Home Assistant
      (a change to an included file alone is not picked up). The panel then starts the W and
      the W/m2 axis at 0 and draws the night reading below 0 on the bottom edge.
- [ ] **Review the pop-ups.** (owner sends pictures; postponed on 2026-12-23) Not yet seen on the
      real panel: thermostat, humidifier, media players with album art, the vehicle slider,
      remotes, the receiver display. Most of the remaining look fixes are expected here.
- [ ] **Leave one version running for seven days.** (owner) `docs/BENCH.md` section 2 says what to
      record. An upgrade starts the count again. Pass: no crash, no rejected sign-in, memory
      growing by less than 5 MB per day and staying under 600 MB.

## 2. Checks on the real panel (owner)

Built and tested, but UNVERIFIED on the Raspberry Pi:

- [ ] A tap on a card opens the information panel, also on the small items inside cards.
- [ ] A doorbell pop-up takes priority over another open pop-up.
- [ ] The recovery screen: `docs/BENCH.md` section 8 has a safe way to try it.
- [ ] CPU, frame time, latency and memory: the results table in `docs/BENCH.md` section 6 is empty.
- [ ] Card positions against the browser, within 4 px: `docs/BENCH.md` section 6, step 1.
- [ ] The calendar card lists today and the next six days: its first day heading is `Today` when
      today has an event. The browser's calendar page was not looked at.
- [ ] `systemd-analyze security` for both units: `docs/BENCH.md` section 4, step 7.

New with pull requests 85 to 91, built and tested but UNVERIFIED on the Raspberry Pi:

- [ ] Cards are black like the page; only a room button that is off is grey. Check that nothing
      faint is lost on black (the keys of a remote, the bar of a tile).
- [ ] The solar history graph has a left axis in W and a right axis in W/m2. Check that the
      labels are not cut off and that the font has the superscript two.
- [ ] A tap on a person opens the location pop-up. With `[map] tiles = true`, check that the
      tile arrives; Home Assistant may pass it on compressed, which the panel refuses.
- [ ] A camera pop-up without live video: look at the load of a still every 2 s on the Home
      Assistant host.

Three questions about the look:

- [ ] Are the room buttons `button_type: state` in the dashboard? If so, their fill on the panel
      is right as it is.
- [ ] Is the front entry tile coloured in the browser while the door is unlocked?
- [ ] The Garage row under Room Status is a tile, not a room button, so it is black when it is
      off while the rooms below it are grey. Should it stay grey too?

## 3. Features that are built but off (owner)

Turn on one at a time and use it for a day before the next. The steps and the undo are in
`docs/BENCH.md` section 7. All of these were tested only against a simulated Home Assistant.

| Feature | First needs |
|---|---|
| Actions: lights, covers, locks, climate, media | H2, H2b and H4 in Home Assistant |
| Panel PIN | actions |
| Keypad straight from a lock or garage door tile | the panel PIN |
| Alarm keypad | actions, and TLS to Home Assistant (H10), because the code would cross the network in clear text |
| Blanking the display | nothing |
| Pushed pop-ups (Browser Mod bridge) | H3, H5 and H6 in Home Assistant, and the old kiosk stopped |
| Registering the panel in Browser Mod (its screen light) | the bridge, `HAPANEL_READONLY=0`, and an id of its own |
| Map tile in the location pop-up | nothing; Home Assistant asks OpenStreetMap for the tile |
| Live video in pop-ups | the suggested GStreamer packages, and a look at the load on the Home Assistant host |
| Doorbell sound (Listen) | live video |

## 4. Code

Ready to build:

- [ ] **Bring the README up to date.** Its status paragraph still says that nothing has run on a
      Raspberry Pi or against a real Home Assistant.
- [ ] **A zero with a minus sign in other places.** A state line and a text attribute are written
      without it. These can still show it: a state or attribute value with no set precision on a
      gauge, a weather card or a flow card (`-0.0 W`), the climate dial (`-0`), and the attribute
      list of the information panel.

Cards that are drawn simpler than in the browser. Build only what is missed on the wall (P-f):

- [ ] Thermostat and humidifier: buttons for the set point instead of dragging on the dial.
- [ ] Media player: play, pause, volume and source only.
- [ ] Remote: the keys are shown but do nothing.
- [ ] Calendar: the seven-day list only, without the view switcher.
- [ ] Ages of 22 hours and more: whole days, weeks, months and years. The browser counts by the
      calendar and says "yesterday" or "last week", which needs the local date.
- [ ] Power flow card: the `display_zero_lines` modes `transparency`, `grey_out` and `custom` are
      drawn as `show`, a unit or dot speed option written as text is not used, and
      `display_zero_state: false` hides the value at 0 for solar only, not for a device or the
      fossil fuel node (which is not drawn).
- [ ] Camera picture card: `aspect_ratio` and `fit_mode` are ignored, so it is always 16:9 with the
      picture cropped to cover it. The picture-glance card follows both.
- [ ] Wind rose: no custom `speed_ranges` or `dynamic_speed_ranges` (such a sensor is
      drawn in Beaufort classes by the m/s table), no `windrose_draw_north_offset`, no
      arrow for the current direction, always the four letters N E S W, and none of the
      card's own colours. On a bar of step ranges the card writes each number at the left
      edge of its cell, like an axis, and adds the upper bound when the bar is cut short;
      the panel centres the number under the cell and writes no end value. A step config
      with more than 40 ranges is cut to 40 cells, the last one open (in the rose too).
- [ ] Radar forecast strip: it holds only the slots that fit the card width (72 px each), while
      the browser card scrolls through 12 tiles.
- [ ] Radar forecast strip: the rain chance line stays empty for a weather service that gives
      none.
- [ ] Clock: the date is always English and one line; `separator-new-line` is drawn as a space.

Larger, after the panel has replaced the browser kiosk:

- [ ] **Two-way talk at the doorbell** (P-b). First needs a microphone (owner), the media process
      split below and H11.
- [ ] **Media in its own process** (P-a), so that a fault in a video decoder cannot reach the token.
- [ ] **Narrower rights for the panel's Home Assistant user** (P-c, H8, H9).
- [ ] **A Home Assistant integration in place of the Browser Mod bridge** (P-d, H12).
- [ ] **Engine and screen in separate processes** (P-g). Optional.
- [ ] **The tablet and mobile dashboards** (P-h). Optional.

## 5. Upkeep

- [ ] **Dependabot alerts.** On 2026-12-23 there were 50 open for `aiohttp` (13 high) and 1 for
      `idna`. The versions are pinned to what Debian trixie ships, and on the panel Debian's package
      is used, so a higher pin here changes nothing there. To do: check in Debian's security tracker
      which of them Debian has fixed or marked as not affected, then dismiss or act on each.
- [ ] **Renew the Home Assistant token before it expires.** (owner) `sudo hapanel-set-token` prints
      the days left when it installs one.

## 6. Replacing the old kiosk (owner)

In this order: the seven-day run, the features of section 3 that are wanted, three daytime trials
of at least 8 hours, 14 days without a reason to go back, then removing the Chromium kiosk. Keep
the old kiosk installed until the 14 days are over.
