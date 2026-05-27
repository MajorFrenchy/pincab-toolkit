# Pincab Toolset

This utility supports virtual pinball cabinet setup and flashing workflows on macOS and Linux.

## What it does

- Flash **Wemos D1 Mini** firmware (`.bin`) with `esptool`
- Flash **Teensy** firmware (`.hex`) with `teensy_loader_cli`
- Detect serial devices from `/dev/cu.*`
- Show live flash logs in-app

Firmware files included here were extracted from the original MSI:

- `firmwares/wemos/*.bin`
- `firmwares/teensy/*.hex`

## Requirements

- macOS or Linux
- Python 3
- `esptool` (or `esptool.py`)
- `teensy_loader_cli` (optional, only needed for Teensy flashing)
- `PySide6` (Qt GUI)

Install tools:

```bash
python3 -m pip install --upgrade esptool
python3 -m pip install --upgrade pyside6
brew install teensy_loader_cli
```

Linux example:

```bash
python3 -m pip install --upgrade esptool pyside6 pyinstaller pyserial pyftdi pyusb
sudo apt install -y teensy-loader-cli libusb-1.0-0 usbutils
```

## Run

```bash
cd tools/tinytools-macos
./run.command
```

Or:

```bash
python3 pincab_toolset.py
```

## Build

Use the portable builder from the project root:

```bash
./make_app.sh
```

On macOS this builds a native `.app` bundle. On Linux this builds a portable `dist/Pincab Toolset/` folder and `dist/Pincab-Toolset-linux.tar.gz`.

## Build macOS .app (manual)

This builds a native GUI bundle directly:

```bash
cd tools/tinytools-macos
python3 -m pip install --user pyinstaller
PYINSTALLER_CONFIG_DIR=/tmp/pyinstaller-config \
  /Users/$USER/Library/Python/3.9/bin/pyinstaller \
  --noconfirm --windowed --name "Pincab Toolset" \
  --distpath "$(pwd)/dist" \
  --workpath /tmp/pyi-work \
  --specpath "$(pwd)" \
  --add-data "firmwares:firmwares" \
  pincab_toolset.py
```

If your PyInstaller path is different, use:

```bash
python3 -m PyInstaller --help
```

Output:

- `tools/tinytools-macos/dist/Pincab Toolset.app`

## Minimal local .app builder (fallback)

```bash
cd tools/tinytools-macos
chmod +x make_app.sh
./make_app.sh
```

## Linux notes

- Linux serial detection scans `/dev/ttyUSB*`, `/dev/ttyACM*`, `/dev/ttyAMA*`, and `/dev/serial/by-id/*`.
- USB inventory on Linux uses `lsusb`, so install `usbutils` if detection looks empty.
- If flashing fails due to permissions, add your user to `dialout` and re-login.

## Notes

- For Wemos flashing, pick the correct serial port (usually something like `/dev/cu.usbserial-*` or `/dev/cu.SLAB_USBtoUART`).
- For Teensy flashing, the app maps:
  - `TEENSY32` -> `mk20dx256`
  - `TEENSY40` -> `imxrt1062`
- If flashing fails, check USB cable quality, board boot mode, and permissions.

## Scope

The original Windows app appears to include additional utilities. This port focuses on the bundled setup, detection, and firmware flashing workflows available in this repository.

## Clone

This repository includes `DirectOutput` and `libdof` as nested Git repositories.
Clone with submodules so all source is present:

```bash
git clone --recurse-submodules <repo-url>
```
