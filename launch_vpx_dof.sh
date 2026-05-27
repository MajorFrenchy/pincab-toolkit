#!/bin/zsh
set -euo pipefail

DOF_TRACE_INPUT=1
DOF_FORCE_OFF_MS=1200
APP="/Applications/VPinballX_BGFX.app/Contents/MacOS/VPinballX_BGFX"
TABLE="/Users/MF/Desktop/vpinball/Attack from Mars (Bally 1995)/Attack from Mars G5K.vpx"

echo "Running VPX DOF with elevated HID access..."
sudo DOF_TRACE_INPUT=$DOF_TRACE_INPUT DOF_FORCE_OFF_MS=$DOF_FORCE_OFF_MS "$APP" "$TABLE"
