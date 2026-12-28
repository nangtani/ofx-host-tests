# OpenFX host tests

Two tests for programs that run OpenFX plugins ("hosts"):

- **`run.py`** checks whether a host follows ten OpenFX rules. The test is itself an OpenFX plugin, so the same file runs
  in every host.
- **`compare.py`** draws every installed effect in Natron and in a FilmCraft helper with the same picture and settings, and
  lists the differences.

They were made for an experimental OpenFX helper for [FilmCraft](https://github.com/storytold/filmcraft), on
[this branch](https://github.com/nangtani/filmcraft/tree/openfx-helper). "Our helper" below means that one.
[ofx-bridge](https://github.com/aombk/ofx-bridge) is aombk's OpenFX host. This is not part of FilmCraft, Natron, Resolve or
ofx-bridge. Written and tested with Claude.

## The ten rules

Results of 28 December 2026, on Windows:

| Rule | Natron 2.5.0 | Resolve 21.2.2, free | FilmCraft, our helper | Our helper before the cropping fix | ofx-bridge `05a7b37` |
|---|---|---|---|---|---|
| `plain`: the picture arrives as it was sent | pass | pass | pass | pass | pass |
| `alpha`: a not-premultiplied output is read as one | pass | **differs** | pass | pass | **fail** |
| `hold`: "same as frame 2" shows frame 2 | pass | pass | pass | pass | **fail** |
| `previous`: an effect gets the frame before, when it asks | pass | pass | pass | pass | pass |
| `reach`: a larger picture area doesn't crop or shift | pass | not used | pass | **fail** | pass |
| `position`: a position lands in the right place, right way up | pass | **differs** | pass | pass | pass |
| `far`: the same as `reach`, asking for more room than the host allows | pass | not tested | pass | not tested | pass |
| `size`: a size given as a share of the picture's width starts at the right size | pass | not tested | pass | not tested | **fail** |
| `height`: the same, for a share of its height | **differs** | not tested | pass | not tested | **fail** |
| `lasts`: an effect hears the same length when asked for its area as when it draws | pass | not tested | pass | not tested | **fail** |

Natron shows that the tests accept a good host, and our helper before the cropping fix that they catch a known fault.
ofx-bridge was run in our FilmCraft branch, not in EffectCraft, for which it is made.
Our helper passes the last three rules from `bb48ef90e` on.

Natron multiplies a share of the picture's height by its width: 0.5 of a 1920 x 1080 picture starts at 960, not 540. The
OpenFX header says such a value is relative to the height.

### What Resolve does differently

- **Transparency:** it ignores an effect that says its output is not premultiplied, and passes the colours on unchanged.
- **Default positions:** it reads a default given as a fraction of the picture (0.25, 0.75) as pixels, so the point starts
  in the bottom left corner. We didn't test positions set by hand.
- **Picture area:** it never asked our effects how far their picture extends, so `reach` tests nothing there.
- **Same as another frame:** it never asked our effects whether a frame is the same as another one. Effects must draw the
  right frame anyway.
- **Starting an effect:** the effects didn't start while they answered "reply default" to being created, which the
  specification allows. They did once they answered "OK".
- **Stills and thumbnails:** effects get only the current frame there, so `hold` and `previous` need a video clip.

These come from effects placed on a clip on the Edit page, on a computer with Intel graphics.

## Running them

You need Python and Rust.

On Windows:

    python build.py
    python run.py --natron C:\path\to\Natron\bin\NatronRenderer.exe --filmcraft ours=C:\path\to\filmcraft-cli.exe

`--filmcraft` can be repeated. To test another helper, copy `filmcraft-cli` into a folder with a `helpers` folder
beside it, and put the helper there. FilmCraft runs with its own settings folder, so yours aren't touched. Pictures,
reports and logs go to the folder printed at the end, or the one given with `--out`.

Natron 2.5.0 crashes as it closes after any render on the PC we used, with or without this plugin. The results are
already written by then, so the runner ignores it. A host that stops early shows as "no result".

### Resolve

The free edition can't run script files or be controlled from outside, so this part is by hand.

1. Close Resolve. Start it from a terminal in which `OFX_PLUGIN_PATH` is the full path of `build\plugins` and
   `OFX_HOST_TESTS_REPORT` names a file for the results. Nothing needs installing.
2. Make a new project at 24 frames a second, and have a 1920 x 1080 video clip ready.
3. Run `python hosts\resolve_line.py <clip> <folder for pictures>` and copy the line it prints.
4. In Resolve, open Workspace > Console, paste the line and press Enter.

The report has one line per picture drawn, in the order of the rules, including thumbnails. Look at the lines with
`"size":[1920,1080]` and times 5 and 6. The last two rules are the ones that must fail.
The steps were last run before `size`, `height` and `lasts` were added.

## Comparing real effects with Natron

`compare.py` draws every installed effect in Natron and in FilmCraft's helper, and lists the differences. Both get the
same picture, time, settings and plugin file. It takes about 40 seconds for 150 effects.

    python build.py
    python compare.py --natron C:\path\to\Natron\bin\NatronRenderer.exe --helper C:\path\to\filmcraft-helper-ofx.exe --expect expected\filmcraft-helper.json

- Each effect is drawn with its starting settings, with sliders, angles, colours and positions changed, and with a second
  picture if it takes one.
- With `--expect` it shows only what changed since that run, and fails if an effect that was in it did. Leave it out to see everything.
- `--only words` tests only the effects whose name matches.
- Pictures of the differences go to the `differences` folder: Natron, the helper, and the difference four times as strong.

The helper can be any program that speaks FilmCraft's helper protocol. ofx-bridge's EffectCraft helper works as it is.

**Natron must load the same plugin files as the helper.** Natron comes with its own copies of the Natron set. Move
`Misc.ofx.bundle` out of its `Plugins\OFX\Natron` folder, so that it uses the one in the standard OpenFX folder.

### Results, 28 December 2026

The effects are the Natron set ([openfx-misc](https://github.com/NatronGitHub/openfx-misc), `Misc.ofx` with a SHA-256 starting `09ac6bf15c618147`)
and NTSC-rs.

| | Our helper `8c23d26be` | ofx-bridge `05a7b37` |
|---|---|---|
| Same as Natron | 393 of 404 | 352 of 408 |
| Different | 1 | 38 |
| The helper fails | 7 | 13 |
| Can't be compared, or fails in Natron | 3 | 5 |

**The ofx-bridge differences haven't been looked into one by one.** The test was written against our helper and corrected
where it was wrong about ours. ofx-bridge names some settings differently, so some differences may come from the test. The
full lists are in the `expected` folder.

What differs in our helper:

| Effect | Why |
|---|---|
| ContactSheet with no second picture | Fails. Not looked into. |
| MatchGrade | Can't start, in ofx-bridge either. Cause not known. |
| JoinViews | Joins two camera views, which FilmCraft doesn't have. |
| MergeRoto with a second picture | Natron handles this effect in its own way. Not looked into. |
| PIK | Needs a second picture, and fails in Natron too without one. With one it matches. |

- **Infinite values:** Natron passes them on, our helper turns them into a very bright value. The comparison counts these
  as the same, for any helper.
- **Natron isn't always steady:** it drew PIK differently in some runs. Whatever differs is drawn in Natron a second
  time, and counts as the same if either picture matches.

What it doesn't show:

- 27 effects leave the picture as it is in every pass, such as those that only work through a curve, a menu or a tick box.
  They prove little.
- It talks to the helper directly. FilmCraft's own part is covered by `run.py`.
- Menus, tick boxes and curves keep their starting values.
- One frame, 320 x 180, opaque video and the processor only.
- Transitions are left out.

## How it works

Three effects are put on one picture:

1. `Pattern` draws a picture in which every pixel says where it is and which frame it belongs to.
2. The effect under test does one thing, such as asking for the frame before.
3. `Judge` compares what the host passed on with the answer worked out from the rule, and writes a line to a report.
   It also turns the picture green or red.

The comparison happens inside the host, so exporting and colour conversion can't blur the result.

Each run also judges two pictures by the wrong rule. They must fail; if one passes, the run says its results can't be
trusted.

To use the effects by hand in another host, install `build/plugins/OfxHostTests.ofx.bundle`, put the three effects on a
clip in that order (they are in the group "OFX Host Tests"), and choose the rule in Judge. There is also a Judge for
each rule with the rule already chosen. The report goes to
`ofx-host-tests.jsonl` in the temporary folder.

## Not covered yet

- Resolve Studio, and Resolve's Color and Fusion pages
- Reduced-size previews (only `plain` was seen to pass, in Resolve's thumbnails), preset menus, curves, buttons, and transitions with two clips
- Rendering on a graphics card, integer pixels, and rendering in tiles
- Linux: `run.py` works with FilmCraft on Ubuntu 24.04, but `compare.py` has not been tried there
- macOS

A pass here means these rules are followed at full size, not that a host is complete. If a host and a test disagree,
the OpenFX specification decides, not Natron.

Set `OFX_HOST_TESTS_TRACE` to a file name to log everything a host asks the effects to do.

## Licence

MIT or Apache-2.0, whichever you prefer: [LICENSE-MIT](LICENSE-MIT), [LICENSE-APACHE](LICENSE-APACHE). See
[ATTRIBUTION.md](ATTRIBUTION.md) for what it builds on.
