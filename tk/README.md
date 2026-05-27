# Pincab Toolset Tk

This is a separate Tkinter-based prototype of the Pincab Toolset.

It does not replace the main PySide6 app in the project root. It lives in
its own subfolder so it can evolve independently.

## Current scope

- Basic multi-tab Tk UI
- Live log pane
- Serial port scan
- USB scan via `lsusb`
- Starter tabs for:
  - Wemos
  - Pinscape
  - Pico

## Run

```bash
cd tk
python3 pincab_toolset_tk.py
```

## Build

```bash
cd tk
bash ./make_app.sh
```

## Fresh clone notes

Clone with submodules so the nested `DirectOutput` and `libdof` repositories are present:

```bash
git clone --recurse-submodules <repo-url>
cd pincab-toolkit
```

Build requirements:

- Python 3 with Tk support
- `pyinstaller`
- Linux: `lsusb` from `usbutils` for USB scans

Example setup:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install --upgrade pip pyinstaller
cd tk
bash ./make_app.sh
```

The Tk build bundles `assets/` and `firmwares/` from the repository. The optional
Pinscape Pico UF2 is bundled only if `firmwares/pico/PinscapePico-pico.uf2` exists.
If it is not present, the Pico tab can still browse to a UF2 manually or use a file
already downloaded under your own `~/Downloads`.
