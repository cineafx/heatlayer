# SPDX-License-Identifier: MIT
"""cameras — the thermal cameras heatlayer knows how to open and decode.

Each profile describes the USB device and the UVC stream selection.  The actual frame decoding
lives in p2thermal (P2 Pro) and thermalt3s (T3S); frames are identified by their size.
"""
import os

import p2thermal
import thermalt3s

PROFILES = (
    dict(name="p2pro", label="InfiRay P2 Pro", vid=0x0BDA, pid=0x5830, fmt=1, frame=2,
         interval=400000, zoom=None, width=p2thermal.W, height=p2thermal.H, frame_bytes=p2thermal.FRAME,
         settle=0.0, camera_file="camera-default.json"),
    dict(name="t3s", label="InfiRay T3S", vid=0x1514, pid=0x0001, fmt=1, frame=1,
         interval=400000, zoom=thermalt3s.CMD_MODE_TEMP, width=thermalt3s.W, height=thermalt3s.H,
         frame_bytes=thermalt3s.FRAME, settle=0.3, shutter_interval=180.0, shutter_settle=1.2,
         ntransfers=20, camera_file="camera-t3s.json"),
)


def by_name(name):
    for p in PROFILES:
        if p["name"] == name:
            return p
    raise KeyError(name)


def for_id(vid, pid):
    for p in PROFILES:
        if p["vid"] == vid and p["pid"] == pid:
            return p
    return None


def connected_profile():
    """The first known camera currently enumerated on USB (sysfs scan), or None. Set HEATLAYER_CAMERA_DETECT=0
    to turn this off (tests, or a machine with several thermal cameras)."""
    if os.environ.get("HEATLAYER_CAMERA_DETECT") == "0":
        return None
    root = "/sys/bus/usb/devices"
    try:
        names = os.listdir(root)
    except OSError:
        return None
    found = set()
    for name in names:
        try:
            with open(os.path.join(root, name, "idVendor")) as fh:
                vid = int(fh.read().strip(), 16)
            with open(os.path.join(root, name, "idProduct")) as fh:
                pid = int(fh.read().strip(), 16)
        except (OSError, ValueError):
            continue
        found.add((vid, pid))
    for p in PROFILES:
        if (p["vid"], p["pid"]) in found:
            return p
    return None


def open_camera(**kw):
    """Open whichever known camera is connected, as a uvclite.UvcCam with .profile set."""
    import uvclite
    connected = connected_profile()
    last = None
    for prof in ((connected,) if connected else PROFILES):
        cam = uvclite.UvcCam(prof["vid"], prof["pid"], fmt=prof["fmt"], frame=prof["frame"],
                             interval=prof["interval"], zoom=prof["zoom"], profile=prof,
                             settle=prof.get("settle", 0.0),
                             shutter_interval=prof.get("shutter_interval"),
                             shutter_settle=prof.get("shutter_settle", 1.2),
                             ntransfers=prof.get("ntransfers", 8), **kw)
        try:
            return cam.open()
        except uvclite.UsbError as ex:
            last = ex
            if connected or not str(ex).startswith("no "):   # present but failed: report that, don't hide it
                raise
    raise last
