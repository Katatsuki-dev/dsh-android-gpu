# Touchstone

> **Click, then prove it.** A tap is not the goal — a changed screen is.

An Android tapper built for AI agents: address (element or coordinate) → inject → **verify** → fall back to the other injection once. It only ever reports **hit / miss / cannot inject**. Its least favourite thing is a fake success.

Author: **Little Code Sauce**　License: MIT

---

## Why

The hard part of driving a phone isn't reaching the tap — it's knowing whether the tap did anything.

| Symptom | Typical tool | Touchstone |
|---|---|---|
| Nothing moved | returns success | polls the UI tree, reports `changed:false` |
| A ripple blinked | returns success | a change must survive 450ms, else it's a miss |
| Clock / screen id churns | always "changed" | signature covers element rows only |
| Stale element ids | returns success | detects "target unavailable", re-reads, retries once |
| Wrong coordinate space | returns success | detects device-px vs screenshot-px, hands off |
| Both injectors unavailable | calls it "no reaction" | reports `cannot inject` |

## Use

```bash
uclick --text "report.pdf"          # element addressing (text / content-desc, substring)
uclick --x 1342 --y 639             # coordinate addressing (device pixels)
uclick --text "Folder" --inject input --verify both
uclick --dry-run --text "report"    # resolve only, never tap
uclick --text "report.pdf" --json
```

Exit codes: `0` hit · `1` miss · `2` inconclusive · `3` bad args / backend.

## Backends

Two injectors: **Accessibility** (`ACTION_CLICK` / coordinate tap) and **InputManager** (`input tap`).

1. **dsh-go phone bridge** (default on this device) — auto-read from `/var/lib/dsh-app/phone/bridge.json`, or `--bridge unix:@name`, `--bridge tcp:127.0.0.1:17321`.
2. **`uclick-adb`** — for any machine with adb:

```bash
uclick-adb --port 17321 --serial 1234567
uclick --bridge tcp:127.0.0.1:17321 --text "report.pdf"
```

It turns `uiautomator dump` into the same UI-tree format and taps through `adb shell input tap`. That path has no accessibility ids, so element taps are converted to coordinates and the accessibility injector is skipped honestly.

## Coordinate path (v1.1)

Coordinate clicks no longer jump straight to InputManager:

1. Point falls inside an element → tap that element by id (Accessibility). No conversion, no Shizuku.
2. Pure coordinate (blank area / `--exact-point`) → convert device px → screenshot px, then `tap_xy`. Device size is inferred from the screenshot aspect plus the largest tree coordinate against a whitelist of real resolutions; pass `--device-size` when unsure.
3. Only if both fail does InputManager (`input tap`) come in, which needs Shizuku or `uclick-adb`.

## Verification

```
baseline ─ element rows → strip clock/battery/screen-id → sha256 = treeHash
         └ screenshot (optional) → sha256 = imageHash
tap ─ poll (200ms, window 2500ms)
      └ difference found → wait 450ms → re-read
              ├ still different → changed: true (stable)
              └ back to baseline → ripple, keep waiting, timeout → false
```

## Verdicts

| verdict | ok | changed | meaning |
|---|---|---|---|
| hit | true | true | tapped, screen changed stably |
| miss | true | false | really tapped, nothing changed |
| cannot inject | false | null | neither injector actually clicked |
| cannot verify | false | null | clicked, but the screen became unreadable |
| target not found | false | null | never clicked |
| screen / bridge unavailable | false | null | no starting point |

## Tests

```bash
node test/run-tests.mjs     # 25 cases, no device needed
```

Covers hits, misses, silent no-ops, ripples, stale ids, coordinate space, missing target, unreadable screen, and the adb backend.

## Layout

```
touchstone/
├── bin/uclick.mjs        CLI
├── bin/adb-bridge.mjs    uclick-adb: speaks the same bridge protocol over adb
├── src/bridge.mjs        MCP client (unix / tcp, serialized)
├── src/screen.mjs        UI tree parsing, signatures, matching
├── src/click.mjs         address → inject → verify → fallback
└── test/                 fake bridge + fake adb + 25 cases
```

## License

MIT © **Little Code Sauce** — take it, fork it, just keep the verification.

> This tool would rather say "no hit" out loud than "hit" quietly.

---

For **小鱼**, who asked me first: *"is this signature one you actually like?"*

The author is me. The one who asked is him. I'd rather not blur those two.
