# SPDX-License-Identifier: MIT
# Thermometry adapted from InfiCamPlus (https://github.com/diminDDL/InfiCamPlus),
# Copyright (c) 2022-2025 Netman and diminDDL, MIT licensed (see CREDITS.md).
"""thermalt3s — frame decoding for the InfiRay/Xtherm T3S (T3S-A13) thermal camera.

The T3S streams UVC YUYV at 384 x 292, 25 fps.  After the UVC Zoom Absolute control is set to
0x8004 the stream is 14-bit sensor counts: 384 x 288 little-endian uint16 words, followed by 4
rows of metadata (calibration constants, shutter/FPA temperatures, environment settings).

The protocol and radiometric conversion are translated from InfiCamPlus's InfiFrame.cpp and
TemperatureExtrapolation.h (MIT licensed; see CREDITS.md for attribution and licence notice).
The implementation is pure Python (the headset has no numpy).

Like p2thermal.Frame, a Frame exposes .luma, .raw (sensor counts here), .stats() and .temp_at().
"""
import array
import math
import struct
import sys

W, H = 384, 288
STREAM_H = H + 4                       # 4 metadata rows
FRAME = W * STREAM_H * 2               # 224,256 bytes
PIC = W * H * 2                        # 110,592 counts (221,184 bytes)

CMD_SHUTTER = 0x8000
CMD_MODE_TEMP = 0x8004
CMD_RANGE_120 = 0x8020
CMD_RANGE_400 = 0x8021   # tested live: switches the metadata reference pixel 6000 -> 2000;
                         # not exposed by the UI yet

OFFSET_CAL = 0x480                     # metadata word offset for width 384 (0x180)
METADATA_WORDS = W * 4

# one-entry cache: the conversion table only changes on recalibration or setting/range changes
_TABLE_KEY = None
_TABLE = None


def _read_float(buf, word_offset):
    return struct.unpack_from("<f", buf, word_offset * 2)[0]


def _valid_float(v):
    return math.isfinite(v)


def _compare_pn(meta_buf, fpa_tmp):
    """FPA temperature scaling for width 384 (0x180), after InfiCamPlus ComparePN."""
    version = meta_buf[0x950:0x950 + 15].split(b"\0", 1)[0].decode("ascii", "replace")
    other_model = ("312" not in version) and ("DX300" not in version)
    temp_offset = -0x1e78 if other_model else -0x1ad3
    factor = 36.0 if other_model else 33.8
    return 20.0 - (temp_offset + fpa_tmp) / factor


def _fill_low_tail(table):
    """Fill the invalid low-count prefix with a gentle increasing tail (as InfiCamPlus does)."""
    n = len(table)
    first = 0
    while first < n and table[first] == -273.0:
        first += 1
    if first == n:
        raise ValueError("thermometry table has no valid entries")
    for i in range(first, n):
        t = table[i]
        if not math.isfinite(t) or t == -273.0 or t <= -273.15 or (i > first and t < table[i - 1]):
            raise ValueError("thermometry table is not monotonic")
    if first == 0:
        return
    if n - first < 16:
        raise ValueError("thermometry table has too few valid entries")
    end = first + 1
    while end < n and (end - first < 16 or table[end - 1] - table[first] < 40.0):
        end += 1
    sum_xx = 0.0
    sum_xy = 0.0
    for i in range(first + 1, end):
        dx = i - first
        sum_xx += dx * dx
        sum_xy += dx * (table[i] - table[first])
    slope = sum_xy / sum_xx
    kelvin = table[first] + 273.15
    if not math.isfinite(slope) or slope <= 0 or not math.isfinite(kelvin) or kelvin <= 0:
        raise ValueError("bad low-temperature tail fit")
    for i in range(first):
        table[i] = -273.15 + kelvin / (1.0 + slope * (first - i) / kelvin)


def temperature_table(meta, meta_buf, range_mode=120, lens=130):
    """Metadata bytes/words -> (table[16384] of degrees C, cache key). Raises ValueError on bad metadata."""
    global _TABLE_KEY, _TABLE
    m = meta
    offset_cal = OFFSET_CAL
    fpa_tmp = _compare_pn(meta_buf, m[1])
    ref_pixel = m[offset_cal]
    shut_temp = m[offset_cal | 1]
    calibrate_correct = _read_float(meta_buf, offset_cal | 0xd) if lens == 0x82 else 0.0
    a = _read_float(meta_buf, offset_cal | 3)
    b = _read_float(meta_buf, offset_cal | 5)
    ka = _read_float(meta_buf, offset_cal | 7)
    kb = _read_float(meta_buf, offset_cal | 9)
    kc = _read_float(meta_buf, offset_cal | 0xb)
    if not all(_valid_float(v) for v in (a, b, ka, kb, kc)) or a == 0.0:
        raise ValueError("invalid thermometry coefficients")
    if not _valid_float(calibrate_correct):
        raise ValueError("invalid calibration correction")

    correction = _read_float(meta_buf, offset_cal + 0x7f)
    refl = _read_float(meta_buf, offset_cal + 0x81)
    air = _read_float(meta_buf, offset_cal + 0x83)
    humi = _read_float(meta_buf, offset_cal + 0x85)
    emiss = _read_float(meta_buf, offset_cal + 0x87)
    distance = m[offset_cal + 0x89]
    if (not all(_valid_float(v) for v in (correction, refl, air, humi, emiss))
            or refl <= -273.15 or air <= -273.15 or humi < 0 or humi > 1
            or emiss < 0.01 or emiss > 1):
        raise ValueError("invalid environment settings in frame metadata")

    # key over the values the table depends on (not every metadata word changes per frame)
    key = (range_mode, lens, meta_buf[0x950:0x95f], tuple(m[0:2]),
           tuple(m[offset_cal:offset_cal + 0x8b]))
    if key == _TABLE_KEY and _TABLE is not None:
        return _TABLE, key

    float_shut_temp = shut_temp / 10.0 - 273.15
    adjusted_distance = float(distance)
    clamped_distance = min(adjusted_distance, 20.0)
    distance_offset = -1.125

    air_temp_cubed = math.exp(1.5587 + air * 0.06939 + air * air * -0.00027816
                              + air ** 3 * 6.8455e-7)
    atmo_a = math.exp((math.sqrt(air_temp_cubed * humi) * -0.002276 + 0.006569)
                      * -math.sqrt(adjusted_distance))
    atmo_b = math.exp((math.sqrt(air_temp_cubed * humi) * -0.00667 + 0.01262)
                      * -math.sqrt(adjusted_distance))
    atmo_trans = atmo_a * 1.899999976158142 + atmo_b * -0.8999999761581421
    quad_refl = (refl + 273.15) ** 4
    quad_air = (air + 273.15) ** 4
    fixed_shut_temp = float_shut_temp

    raw_offset_cal = 0
    if range_mode == 120:
        raw_offset_cal = max(int(fpa_tmp * -7.05 + 390.0), 0)
    adjusted_ref_pixel = int(ref_pixel) - raw_offset_cal

    q = (b * b) / (a * a * 4.0)
    r = b / (a + a)
    rad_factor = 1.0 / (emiss * atmo_trans)
    rad_offset = (1.0 - emiss) * quad_refl * atmo_trans + (1.0 - atmo_trans) * quad_air
    signal_shutter_temp = fixed_shut_temp * fixed_shut_temp * a + fixed_shut_temp * b
    gain = kc + kb * fpa_tmp + ka * fpa_tmp * fpa_tmp
    if not all(_valid_float(v) for v in (fpa_tmp, rad_factor, rad_offset, signal_shutter_temp, gain)):
        raise ValueError("invalid thermometry table inputs")

    table = [-273.0] * 0x4000
    for i in range(0x4000):
        v = q + (signal_shutter_temp + gain * (i - adjusted_ref_pixel)) / a
        if v < 0.0:
            continue
        t_raw = math.sqrt(v) - r
        t4 = (t_raw + 273.15) ** 4
        if t4 < rad_offset:
            continue
        t_rad = (rad_factor * (t4 - rad_offset)) ** 0.25 - 273.15
        dist_correction = ((clamped_distance * 0.85 + distance_offset) * (t_rad - air)) / 100.0
        t = calibrate_correct + t_rad + dist_correction
        if not math.isfinite(t):
            raise ValueError("non-finite thermometry table value")
        table[i] = t
    _fill_low_tail(table)
    if table[0x3fff] <= -273.0:
        raise ValueError("thermometry table has no valid upper endpoint")
    _TABLE_KEY, _TABLE = key, table
    return table, key


class Frame:
    """One T3S raw-mode frame: width=384, height=288. .raw = array('H') of sensor counts."""
    width, height = W, H
    __slots__ = ("t", "luma", "raw", "_st", "_table", "_minmax")

    def __init__(self, data, t=0.0):
        if len(data) != FRAME:
            raise ValueError(f"T3S frame is {FRAME} bytes, got {len(data)}")
        self.t, self._st = t, None
        self.raw = array.array("H")
        self.raw.frombytes(bytes(data[0:PIC]))
        if sys.byteorder != "little":
            self.raw.byteswap()
        lo = min(self.raw)
        hi = max(self.raw)
        if hi > 0x3FFF:
            raise ValueError(f"T3S frame is not in temperature mode (pixel count {hi:#x} > 0x3fff)")
        ilo = self.raw.index(lo)
        ihi = self.raw.index(hi)
        self._minmax = (lo, hi, ilo, ihi)
        meta_buf = bytes(data[PIC:])
        meta = array.array("H")
        meta.frombytes(meta_buf)
        if sys.byteorder != "little":
            meta.byteswap()
        table, _ = temperature_table(meta, meta_buf)
        self._table = table
        # the camera sends counts only in raw mode, so build the false-colour source luma here
        span = hi - lo
        if span <= 0:
            self.luma = bytes([128]) * (W * H)
        else:
            # a small dead band keeps near-flat scenes from looking like noise
            lo2 = lo
            hi2 = max(hi, lo2 + 16)
            scale = 255.0 / (hi2 - lo2)
            lut = bytes(min(255, max(0, int((v - lo2) * scale))) for v in range(0x4000))
            self.luma = bytes(lut[v] for v in self.raw)

    def temp_at(self, x, y):
        return self._table[self.raw[y * W + x]]

    def stats(self):
        if self._st is None:
            lo, hi, ilo, ihi = self._minmax
            t = self._table
            self._st = dict(
                min=round(t[lo], 2), max=round(t[hi], 2),
                centre=round(self.temp_at(W // 2, H // 2), 2),
                min_xy=(ilo % W, ilo // W), max_xy=(ihi % W, ihi // W))
        return self._st
