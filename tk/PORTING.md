# Tk Port Plan

The current `pincab_toolset.py` Qt app is the full reference implementation.
The Tk port is being built in parallel under `tk/` and will not replace the Qt
version until feature parity is good enough.

## Current Qt feature inventory

- Wemos Flasher
- Teensy Flasher
- LEDWiz
- Pinscape
- Pico
- Arnoz
- Sainsmart
- Cabinet Configurator
- About

## Porting approach

1. Extract reusable non-UI helpers into Tk-side modules first.
2. Keep the Tk app in package form instead of a single file.
3. Mirror the Qt tab layout so parity can be tracked tab-by-tab.
4. Port backend workflows before polishing visual details.

## Current Tk coverage

- App shell with all major tabs represented
- Real starter implementations:
  - Wemos device scan
  - Pinscape USB scan + simple info view
  - Pico USB scan
- Placeholder tabs for the remaining feature areas

## Next migration targets

1. Teensy flasher
2. LEDWiz detect/test
3. Pico config/output workflows
4. Pinscape detect/test/config workflows
5. Cabinet configurator
