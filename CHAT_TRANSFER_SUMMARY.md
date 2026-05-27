# Pincab Toolset - Chat Transfer Summary

This file captures the full technical outcome of the TinyTools-to-macOS conversation and all implemented behavior, so the project can continue under **Pincab Toolset**.

## Source Context
- Original work area: `/Users/MF/Documents/Playground/VPinFE-MacOS/tools/tinytools-macos`
- Main app script: `/Users/MF/Documents/Playground/Cab Maker/pincab_toolset.py`
- Build spec: `/Users/MF/Documents/Playground/Cab Maker/Pincab Toolset.spec`
- Built app: `/Users/MF/Documents/Playground/Cab Maker/dist/Pincab Toolset.app`

## Major Features Implemented

### 1) Core macOS replacement app
- Built a local macOS app equivalent workflow for Pincab Toolset.
- Added tabs for:
  - Wemos Flasher
  - Teensy Flasher
  - Sainsmart
  - Cabinet Configurator

### 2) UI/layout updates requested over many iterations
- Cleaner tab layouts and better sizing.
- Sainsmart tab can maximize for full-field visibility.
- Cabinet Configurator tab can maximize/full-screen too.
- Reduced clutter and improved field organization in configurator.

### 3) Wemos/Teensy flashing support
- Serial port selection/detection on macOS.
- Tool detection and use of:
  - `esptool`
  - `teensy_loader_cli`
- Device info reads for Wemos/Teensy screens.

### 4) Cabinet XML generator behavior
- Generates `cabinet.xml` structure aligned with uploaded examples.
- Auto-config flag set as requested (`AutoConfigEnabled=false`).
- LED strip sequencing behavior:
  - First LED number increments cumulatively by previous strip size.
- Output input mapping behavior:
  - RGB channel mapping uses groups of 3 outputs (input1=1..3, input2=4..6, etc.).
- Arrangement list expanded and help integrated.
- Output controller defaults and auto-selection logic improved.

### 5) Sainsmart integration
- Added Sainsmart tab and Sainsmart config model.
- Supports include/import into cabinet generator state.
- Sainsmart structure exported into cabinet XML as FT245R block + LedWizEquivalent outputs.
- Sainsmart include enabled by default.

### 6) USB/FTDI detection and diagnostics
- Added FTDI USB detect/autofill for serial + Id.
- Added diagnostic handling for mismatched Id/serial conditions.
- Normalized vendor/product token parsing (`0x403` vs `0x0403`) and serial normalization.

### 7) Port/output test implementation
- Initial pulse test evolved through many safety revisions.
- Current requested behavior implemented in Sainsmart port test buttons:
  - Port buttons only (`Port 1..8`) for output testing.
  - Test popup indicates selected port and pulse campaign.
  - Immediate release emphasis to protect coils.
  - Retry logic constrained to avoid accidental extra pulses after first partial output.
  - Hard release applied between pulses using FTDI bitmode reset to avoid held line.

### 8) GlobalConfig export support
- Added Cabinet Configurator button:
  - `Export GlobalConfig_B2SServer.xml`
- Generates `GlobalConfig_B2SServer.xml` with:
  - `DOFPath`
  - `CabinetConfigFilePattern`
  - logging fields
- `CabinetConfigFilePattern` uses cabinet XML filename context:
  - from last loaded/saved cabinet XML filename, or
  - sanitized cabinet name fallback with `.xml` extension.

### 9) Naming and packaging updates
- Script renamed from `tinytools_macos.py` to `pincab_toolset.py`.
- Updated references in:
  - spec file
  - run command
  - make_app script
  - readme instructions

## Files Most Relevant Going Forward
- App source: `/Users/MF/Documents/Playground/Cab Maker/pincab_toolset.py`
- Build spec: `/Users/MF/Documents/Playground/Cab Maker/Pincab Toolset.spec`
- Build output: `/Users/MF/Documents/Playground/Cab Maker/dist/Pincab Toolset.app`

## Build/Run
- Compile check:
  - `python3 -m py_compile pincab_toolset.py`
- Build app:
  - `cd "/Users/MF/Documents/Playground/Cab Maker" && /usr/bin/python3 -m PyInstaller -y "Pincab Toolset.spec"`

## Note on chat transfer
- The platform does not expose a direct "move thread to project" operation from this agent.
- This document is a project-transfer artifact capturing all implemented decisions and current behavior so work can continue under **Pincab Toolset**.
