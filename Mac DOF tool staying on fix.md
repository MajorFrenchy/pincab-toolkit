# Mac DOF Tool Staying On Fix

## Symptom
- DOF outputs appear to latch or stop responding.
- In our case, output stopped turning on after plugin update.

## Exact Root Cause
- Replacing plugin files inside `/Applications/VPinballX_BGFX.app` (`plugin-dof.dylib`, `plugin-b2s.dylib`) invalidated the app code signature.
- macOS then blocked DOF plugin loading.
- VPX log showed:
  - `Plugin DOF failed to load library`

## Why This Looked Like a DOF Logic Problem
- When DOF plugin does not load, no output ON/OFF events are processed.
- This can look like "stuck on" or "not turning on" depending on current device state.

## Fix
1. Copy updated plugins into the app bundle (if needed).
2. Re-sign the app bundle:

```bash
sudo codesign --force --deep --sign - "/Applications/VPinballX_BGFX.app"
```

3. Verify signature:

```bash
codesign --verify --deep --strict --verbose=2 "/Applications/VPinballX_BGFX.app"
```

4. Fully quit and relaunch `VPinballX_BGFX.app`.

5. When you launch the `VPX DOF.app` helper, run it through `sudo` and pass the DOF environment bits so macOS can open the DudesCab HID interfaces:

```bash
sudo DOF_TRACE_INPUT=1 DOF_FORCE_OFF_MS=1200 "/Applications/VPinballX_BGFX.app/Contents/MacOS/VPinballX_BGFX" "/Users/MF/Desktop/vpinball/Attack from Mars (Bally 1995)/Attack from Mars G5K.vpx"
```

`VPX DOF.app` simply wraps that binary, so running it via `sudo` is the same as launching the bundled executable as root. Keep using the environment vars above whenever you need the DOF watchdog/trace features enabled.

Alternatively, run the helper script `launch_vpx_dof.sh` from this repo—it wraps the `sudo DOF_TRACE_INPUT=1 DOF_FORCE_OFF_MS=1200 ...` command for you and can be double-clicked (or executed in Terminal) whenever you need a consistent DOF launch.

## Validation
- Check log file:
  - `~/Library/Application Support/VPinballX/10.8/vpinball.log`
- Confirm there is no `Plugin DOF failed to load library` line.
- Confirm LED output now follows key press/release normally.
