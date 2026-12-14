# ha-config coverage check

A check for the ha-config repository, run from this repository (no hook is installed in ha-config). It runs the offline `hapanel import` for the
Overview, Tablet and Mobile dashboards, the coverage ratchet against each dashboard's baseline,
and the card-mod fingerprint check (PLAN.md 5.5). It needs Sean's own run: agents never run it
on ha-config.

What it reads: only `dashboards/` and `themes/` of the checkout, the baselines in the
`check.toml` folder, and the committed `tools/card_mod_fingerprint.txt`. Any configured dashboard
or theme path outside those two directories, and any baseline that resolves outside the
`check.toml` folder, is refused, and `hapanel` is given `dashboards/` as the
import root, so includes cannot reach `secrets.yaml`. It prints counts, types, paths and reasons
only, never file content and never a value from a failed load. It calls `hapanel.cli.main`
in-process and starts no subprocess.

Files:

- `pre-push`: a POSIX sh wrapper (committed executable, LF line endings) that runs `check.py` with the `check.toml` next to it. Run it from this repository.
- `check.py`: the check. Needs Python 3.13 with `hapanel` installed (for example
  `pip install -e .` in this repository's venv); set `HAPANEL_PYTHON` to that interpreter.
- `check.toml`: not committed (it, `baseline-*.json` and `first-*.json` are gitignored). Copy the template below next to `check.py` and fill it in.

## Install (Sean does these steps)

1. Create `check.toml` next to `check.py`:

   ```toml
   root = "C:/path/to/ha-config"            # optional; default is the directory git runs in
   theme = "themes/optimized.yaml"
   theme_name = "optimized"

   [[dashboard]]
   name = "Overview"
   path = "dashboards/<overview file>.yaml"
   baseline = "baseline-overview.json"

   [[dashboard]]
   name = "Tablet"
   path = "dashboards/<tablet file>.yaml"
   baseline = "baseline-tablet.json"

   [[dashboard]]
   name = "Mobile"
   path = "dashboards/<mobile file>.yaml"
   baseline = "baseline-mobile.json"
   ```

2. Run the check from this repository only: `python tools/ha-config-check/check.py --config tools/ha-config-check/check.toml`
   (or `tools/ha-config-check/pre-push`). Do not copy these files into `ha-config/.git/hooks`: the
   recorded fingerprint path is fixed to `tools/card_mod_fingerprint.txt` in this repository, so a
   copy would not see it.
3. Run the first import by hand for each dashboard and record what it gives:

   ```
   hapanel import --root <ha-config>/dashboards --dashboard <file> \
     --report <hapanel>/tools/ha-config-check/first-overview.json
   hapanel coverage --report <hapanel>/tools/ha-config-check/first-overview.json \
     --baseline <hapanel>/tools/ha-config-check/baseline-overview.json --write-baseline \
     --theme-root <ha-config>/themes --theme optimized.yaml --theme-name optimized \
     --fingerprint <hapanel>/tools/card_mod_fingerprint.txt --write-fingerprint
   ```

   Repeat the first command and `--write-baseline` for Tablet and Mobile (without the theme
   options). Read the printed U23 counts and reconcile them with the research reports before
   you keep the baselines; this is where the 219/171 versus 356/154 disagreement is settled.
   Review the card-mod rule before you keep the fingerprint.
4. Run `./pre-push` once. It must print `passed`.

The hook fails (exit 1) on a new unsupported card type, a rise in placeholders, a changed
card-mod rule, a missing baseline or fingerprint, or any load error.

No CI runner is configured here: the runner option of PLAN.md 5.5 needs Sean's server.
