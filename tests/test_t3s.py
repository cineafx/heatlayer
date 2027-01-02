# SPDX-License-Identifier: MIT
"""T3S/Xtherm support on synthetic data (no camera needed)."""
import array
import contextlib
import io
import os
import shutil
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "lib"))
sys.path.insert(0, HERE)
import p2thermal as p2  # noqa: E402
import thermalt3s as t3  # noqa: E402
import uvclite  # noqa: E402
from test_heatlayer import load_cli  # noqa: E402


def synthetic_t3s(hot=(204, 48), cold=(383, 285), base=5597):
    """A raw-mode T3S frame with the metadata shape captured from a real T3S-A13."""
    words = array.array("H", [base] * (t3.W * t3.H))
    words[hot[1] * t3.W + hot[0]] = 5636
    words[cold[1] * t3.W + cold[0]] = 5507
    words[t3.W * t3.H // 2 + t3.W // 2] = 5619             # centre
    meta = array.array("H", [0] * t3.METADATA_WORDS)
    # indices 0..15: FPA temp/average, max/min raw + xy, etc.
    meta[0], meta[1] = 4679, 7524
    meta[2], meta[3], meta[4] = hot[0], hot[1], 5636
    meta[5], meta[6], meta[7] = cold[0], cold[1], 5507
    meta[8], meta[12] = base, 5619
    oc = t3.OFFSET_CAL
    meta[oc] = 6000                                        # cal00 / reference pixel
    meta[oc + 1] = 3008                                    # shutter temp, tenths C
    meta[oc + 2] = 2985                                    # core temp, tenths C
    for word, value in ((3, 0.2705), (5, 35.992), (7, 6e-5), (9, 0.0052), (11, 0.8951),
                        (0x7f, 0.0), (0x81, 25.0), (0x83, 25.0), (0x85, 0.45), (0x87, 0.98)):
        struct.pack_into("<f", meta, (oc + word) * 2, value)
    meta[oc + 0x89] = 1                                    # distance
    meta_buf = bytearray(meta.tobytes())
    meta_buf[0x950:0x950 + 8] = b"T3S-A13\0"
    data = words.tobytes() + bytes(meta_buf)
    assert len(data) == t3.FRAME
    return data


class T3SFrame(unittest.TestCase):
    def test_decodes_counts_and_metadata(self):
        f = t3.Frame(synthetic_t3s())
        self.assertEqual((f.width, f.height), (384, 288))
        s = f.stats()
        self.assertEqual(tuple(s["max_xy"]), (204, 48))
        self.assertEqual(tuple(s["min_xy"]), (383, 285))
        self.assertAlmostEqual(s["max"], 23.93, delta=0.2)     # values from the real T3S capture
        self.assertAlmostEqual(s["min"], 20.95, delta=0.2)
        self.assertAlmostEqual(s["centre"], 23.55, delta=0.2)
        self.assertEqual(len(f.luma), t3.W * t3.H)
        self.assertEqual(f.stats(), s)                         # cached

    def test_rejects_non_temperature_frames(self):
        bad = bytearray(synthetic_t3s())
        struct.pack_into("<H", bad, 0, 0x8000)                 # YUYV bytes / mode-transition frame
        with self.assertRaises(ValueError):
            t3.Frame(bytes(bad))

    def test_make_frame_by_size(self):
        f = p2.make_frame(synthetic_t3s(), 1.5)
        self.assertIsInstance(f, t3.Frame)
        self.assertEqual(f.t, 1.5)
        with self.assertRaises(ValueError):
            p2.make_frame(b"x" * 123)

    def test_texture_is_384_wide(self):
        f = p2.make_frame(synthetic_t3s())
        w, h, rgba = p2.texture(f, markers=True, readout=True)
        self.assertEqual((w, h), (t3.W, t3.H + p2.STRIP))
        self.assertEqual(len(rgba), w * h * 4)
        _, _, off = p2.texture(f, markers=False, readout=False)
        n = t3.W * t3.H * 4
        self.assertEqual(max(off[n + 3::4]), 0)
        self.assertNotEqual(rgba[:n], off[:n])                 # crosses are drawn

    def test_view_geometry_follows_picture_width(self):
        home = tempfile.mkdtemp()
        m = load_cli(home)
        try:
            st = dict(m.DEFAULTS)
            p256 = m.panel_pose(st, 2.0, 256)
            p384 = m.panel_pose(st, 2.0, 384)
            self.assertLess(abs(p384[1]), abs(p256[1]))        # smaller strip drop for a wider picture
            self.assertEqual([int(x) for x in m.view_line(st, 384, 288).split()[7:]], [384, 288])
        finally:
            shutil.rmtree(home)


class T3SProfile(unittest.TestCase):
    def test_profiles(self):
        import cameras
        t3s = cameras.for_id(0x1514, 0x0001)
        self.assertEqual((t3s["name"], t3s["frame"], t3s["zoom"]), ("t3s", 1, 0x8004))
        p2p = cameras.for_id(0x0BDA, 0x5830)
        self.assertEqual((p2p["name"], p2p["frame"], p2p["zoom"]), ("p2pro", 2, None))
        self.assertEqual(len(cameras.PROFILES), 2)
        self.assertEqual((t3s["camera_file"], p2p["camera_file"]), ("camera-t3s.json", "camera-default.json"))

    def test_t3s_model_is_chosen_when_no_user_file(self):
        home = tempfile.mkdtemp()
        m = load_cli(home)
        old_env = os.environ.pop("HEATLAYER_DEFAULT_CAMERA", None)
        old_conn = m.cameras.connected_profile
        try:
            m.DEFAULT_CAMERA = m.SHIPPED_DEFAULT_CAMERA
            m.cameras.connected_profile = lambda: m.cameras.by_name("t3s")
            path, source = m.camera_path()
            self.assertEqual((os.path.basename(path), source), ("camera-t3s.json", "default"))
            m.cameras.connected_profile = lambda: m.cameras.by_name("p2pro")
            path, source = m.camera_path()
            self.assertEqual((os.path.basename(path), source), ("camera-default.json", "default"))
        finally:
            m.cameras.connected_profile = old_conn
            if old_env is not None:
                os.environ["HEATLAYER_DEFAULT_CAMERA"] = old_env
            shutil.rmtree(home)

    def test_parse_terminal(self):
        vc = bytes([9, 4, 0, 0, 1, 14, 1, 0, 0])          # VideoControl interface
        terminal = bytes([8, 0x24, 2, 7, 1, 0, 0, 0])     # VC INPUT_TERMINAL, id 7
        vs = bytes([9, 4, 1, 0, 1, 14, 2, 0, 0])          # VideoStreaming interface
        vs_output = bytes([9, 0x24, 2, 9, 1, 0, 7, 0, 0]) # VS OUTPUT_TERMINAL, not the camera control terminal
        self.assertEqual(uvclite.parse_terminal(vc + terminal + vs + vs_output), 7)
        self.assertEqual(uvclite.parse_terminal(vs + vs_output), 1)


class T3SView(unittest.TestCase):
    def test_render_t3s_recording(self):
        home = tempfile.mkdtemp()
        old_argv = sys.argv
        try:
            m = load_cli(home)
            rec = os.path.join(home, "t3s.p2rec")
            with open(rec, "wb") as fh:
                p2.write_header(fh)
                p2.write_frame(fh, synthetic_t3s(), 0.0)
            out = os.path.join(home, "t3s.png")
            sys.argv = ["heatlayer", "render", rec, "--png", out]
            with contextlib.redirect_stdout(io.StringIO()) as so:
                rc = m.main()
            self.assertEqual(rc, 0)
            self.assertIn("384 310", so.getvalue())
            self.assertTrue(os.path.exists(out))
        finally:
            sys.argv = old_argv
            shutil.rmtree(home)


if __name__ == "__main__":
    unittest.main()
