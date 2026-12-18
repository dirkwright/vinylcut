# VinylCut

Step-by-step DXF-to-vinyl cutting for the **USCutter Titan 3** (it shows up in Windows as
"SAGA Cutter Plotter"). Open a DXF, and the app walks you through colors, material, size and copies,
a preview, machine setup with a test cut, and the cut itself, pausing after the first copy so you
can check it.

## Install

Download **[VinylCut.exe](https://github.com/dirkwright/vinylcut/releases/latest/download/VinylCut.exe)**
and run it. There's no installer. Windows may show a SmartScreen warning the first time because the
app isn't code-signed: click **More info → Run anyway**.

The cutter needs no extra driver. Plug it in with USB and Windows installs its built-in
"USB Printing Support" driver. Close VinylMaster's spooler while using VinylCut, because only one
program can talk to the cutter at a time.

## Steps

1. **Artwork**: open a DXF and choose its units, or pick a past project from **Re-cut a past
   project**. Lines, arcs, circles, splines and polylines are used. Text must be converted to
   curves in CAD.
2. **Colors**: each color is cut from its own vinyl. Click areas (Ctrl+click or drag a box to select
   several) and set their color, style (**Solid**, or **Frame** for an outline band of a set wall
   thickness) or **Exclude**. A frame sits **inside the line**, **centered** on it, or **outside the
   line**; where framed areas share an edge, the common wall is always one wall wide.
3. **Material**: adhesive or heat-transfer (HTV, mirrored automatically), roll width, edge margin
   (0.25 in default), sheet length, blade offset.
4. **Size & copies**: finished width/height with presets, number of copies, as drawn or rotated
   (both layouts are compared), and the extras: weed box, weeding lines, registration marks,
   center ticks.
5. **Preview**: the job on the roll for each color, with margins, roll used and warnings for
   parts narrower than 1 mm. You can save the HPGL cut files here. **Cut these colors** lets you
   untick a color to skip it (e.g. re-cutting only the second color); the layout doesn't change,
   so it still lines up with colors cut earlier.
6. **Machine setup**: load vinyl, set force and speed on the panel, set the origin, and run a test
   cut. You can skip any of it.
7. **Cut**: sends the job with a progress bar. It pauses after the first copy for a check, then
   moves on to the next color. Each copy is finished completely (artwork, registration marks,
   weeding lines, center ticks, then its weed box) before the next one. Copies go row by row away
   from the origin, snaking across the roll, so the vinyl only feeds forward and never travels
   back to the start, where feed errors would build up.

## Re-cuts

Every time you press **Start** on the Cut step, the job is saved as a project in
`Documents\VinylCut\projects`, with its own copy of the DXF. Choosing it from the dropdown brings
back the colors, area choices, size, copies, orientation and weeding extras. It doesn't bring back
the material (vinyl type, roll size, blade), so check the Material step for what's loaded now.
Projects are kept per computer.

## Cut log

`Documents\VinylCut\cut_log.txt` records each session: setup steps done or skipped, test cuts,
the job settings (material, size, layout, start position, marks), first-copy approval, and when
each color finished or was stopped. It's useful when checking how a job went.

## How the artwork is read

- **Standalone closed outlines** (letters, shapes) are filled by nesting depth: counters become
  holes and overlapping pieces merge. Pieces that nearly touch are grouped into one selectable
  shape.
- **Line work** (open lines, and outlines that open lines end on or share edges with) is split into
  every enclosed area, so honeycomb cells and drips drawn as T-junctions become separate areas.
- Within one color, gaps narrower than *Join gaps* (0.6 mm default) are closed, which repairs letters
  exported in pieces. Set it to 0 to keep deliberate stencil gaps.

## Cutting details

- HPGL over USB. Units are 1016 per inch. X runs along the roll and Y across it, from the origin set
  on the panel.
- Drag-knife compensation (blade offset, 0.45 mm default) with corner swivel arcs, plus a 0.4 mm
  overcut on closed shapes.
- Cut order: inner and small shapes first, then outlines, registration marks, weeding lines, and the
  weed boxes last, so the sheet doesn't shift.
- Force and speed come from the cutter's panel. The app doesn't send them.

Settings are remembered in `%APPDATA%\VinylCut\settings.json`.

## Run from source

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python run_vinylcut.py
```

Tests: `.venv\Scripts\pip install pytest` then `.venv\Scripts\python -m pytest tests`.

## Release

Update `__version__` in `vinylcut/__init__.py`, commit, then tag and push:

```
git tag v1.0.1
git push origin v1.0.1
```

GitHub Actions runs the tests, builds `VinylCut.exe` and attaches it to a release. The download link
above always points to the newest one.
