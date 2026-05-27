# Pincab Toolset (Linux)

This project builds and runs **Pincab Toolset** on Linux (Ubuntu recommended).

## Quick answer

- **Builder machine** (the one creating packages): must install build dependencies.
- **End users** (running packaged app): do **not** need Python/pip/PySide, but may still need common Linux runtime libraries.

## 1. Build machine setup (Ubuntu)

Run these commands on the Linux machine that will build the app:

```bash
sudo apt update
sudo apt install -y \
  python3 python3-pip python3-venv \
  usbutils libusb-1.0-0 \
  libgl1 libegl1 libxkbcommon-x11-0 libx11-xcb1
```

Create and use a virtual environment:

```bash
cd "/path/to/Cab Maker linux"
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install --upgrade pyinstaller pyside6 esptool pyserial pyftdi pyusb
```

Optional (Teensy flashing support):

```bash
sudo apt install -y teensy-loader-cli
```

## 2. Build packages

From project root:

```bash
cd "/path/to/Cab Maker linux"
./make_app.sh onedir
```

Outputs:

- `dist/Pincab Toolset/` (self-contained app folder)
- `dist/Pincab-Toolset-linux.tar.gz` (distributable archive)

Single-file build (optional):

```bash
./make_app.sh onefile
```

Outputs:

- `dist/Pincab Toolset` (single executable)
- `dist/Pincab-Toolset-linux-onefile.tar.gz`

Slim zip release (same style as `vpinfe-vX-linux-x64-slim.zip`):

```bash
./make_app.sh slim 0.0.7
```

Output example:

- `dist/pincab-toolset-v0.0.7-linux-x64-slim.zip`
- `dist/pincab-toolset-v0.0.7-linux-x64-slim/` (portable folder)

Inside that folder you will have:

- `Pincab Toolset` (executable)
- `_internal/` (runtime files required by the executable)

Keep those together, same directory level.

## 3. End-user installation (Ubuntu)

### Option A: onedir package (recommended)

```bash
mkdir -p "$HOME/Apps"
cd "$HOME/Apps"
tar -xzf Pincab-Toolset-linux.tar.gz
cd "Pincab Toolset"
chmod +x "Pincab Toolset"
./"Pincab Toolset"
```

### Option B: onefile package

```bash
mkdir -p "$HOME/Apps"
cd "$HOME/Apps"
tar -xzf Pincab-Toolset-linux-onefile.tar.gz
chmod +x "Pincab Toolset"
./"Pincab Toolset"
```

## 4. Linux runtime dependencies for end users

Most users should have these, but if app fails to start, install:

```bash
sudo apt update
sudo apt install -y \
  libusb-1.0-0 usbutils \
  libgl1 libegl1 libxkbcommon-x11-0 libx11-xcb1
```

## 5. USB permissions (recommended)

If flashing or device detection fails due to permissions:

```bash
sudo usermod -aG dialout "$USER"
```

Then log out and log back in.

## 6. Optional bundled tools

If you want Teensy flashing without requiring system install, place Linux `teensy_loader_cli` in:

- `vendor-tools/teensy_loader_cli`

Then:

```bash
chmod +x vendor-tools/teensy_loader_cli
```

## 7. Run from source (developer mode)

```bash
cd "/path/to/Cab Maker linux"
source .venv/bin/activate
python3 pincab_toolset.py
```

## Notes

- Build must be run on Linux host (PyInstaller does not cross-build Linux from macOS).
- App scans Linux serial ports including `/dev/ttyUSB*`, `/dev/ttyACM*`, `/dev/ttyAMA*`, and `/dev/serial/by-id/*`.
- `slim` mode removes Qt translations/QML folders to reduce package size.
- End users do not need Python installed when using packaged outputs.
