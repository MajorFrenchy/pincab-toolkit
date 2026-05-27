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

Clone the repository normally:

```bash
git clone <repo-url>
cd pincab-toolkit
```

Build requirements:

- Python 3 with Tk support (`python3-tk` on Ubuntu/Debian)
- `pyinstaller`
- Linux: `lsusb` from `usbutils` for USB scans
- Linux runtime libraries for the packaged app: `libx11-6`, `libxft2`, `libxss1`, `libfontconfig1`, `libxcb1`

Example setup:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install --upgrade pip pyinstaller
cd tk
bash ./make_app.sh
```

Example runtime dependency install on Ubuntu:

```bash
sudo apt update
sudo apt install -y python3-tk libx11-6 libxft2 libxss1 libfontconfig1 libxcb1 usbutils
```

The Tk build bundles `assets/` and `firmwares/` from the repository. The optional
Pinscape Pico UF2 is bundled only if `firmwares/pico/PinscapePico-pico.uf2` exists.
If it is not present, the Pico tab can still browse to a UF2 manually or use a file
already downloaded under your own `~/Downloads`.
