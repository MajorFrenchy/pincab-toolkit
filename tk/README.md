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
cd "/home/mf/Pincab toolset/tk"
python3 pincab_toolset_tk.py
```

## Build

```bash
cd "/home/mf/Pincab toolset/tk"
bash ./make_app.sh
```
