import os
import tempfile
import unittest

import numpy as np

from creamykeys import audio, keystate
from creamykeys.keystate import KeyState, classify
from creamykeys.settings import Settings

VK_A = 0x41


class KeyStateTests(unittest.TestCase):
    def test_simple_press_release(self):
        k = KeyState()
        self.assertTrue(k.down(VK_A, 0.0))
        k.up(VK_A)
        self.assertTrue(k.down(VK_A, 0.1))

    def test_autorepeat_is_silent(self):
        k = KeyState()
        self.assertTrue(k.down(VK_A, 0.0))
        # Windows auto-repeat: ~500 ms delay then every ~33 ms, for seconds.
        t = 0.5
        while t < 5.0:
            self.assertFalse(k.down(VK_A, t))
            t += 0.033
        k.up(VK_A)
        self.assertEqual(k.held_count, 0)

    def test_shift_released_first_does_not_stick(self):
        # Old bug: names were "A" on down and "a" on up, so "A" stuck forever.
        k = KeyState()
        self.assertTrue(k.down(keystate.VK_LSHIFT, 0.0))
        self.assertTrue(k.down(VK_A, 0.05))
        k.up(keystate.VK_LSHIFT)
        k.up(VK_A)
        self.assertEqual(k.held_count, 0)
        self.assertTrue(k.down(VK_A, 0.2))

    def test_missed_key_up_self_heals(self):
        # Key-up lost (lock screen, UAC prompt, elevated window).
        k = KeyState(repeat_timeout=1.2)
        self.assertTrue(k.down(VK_A, 0.0))
        # ... no up event ...
        self.assertTrue(k.down(VK_A, 10.0), "stale held key must play again")

    def test_classify(self):
        self.assertEqual(classify(keystate.VK_SPACE), keystate.SPACE)
        self.assertEqual(classify(keystate.VK_BACK), keystate.BACKSPACE)
        self.assertEqual(classify(keystate.VK_DELETE), keystate.BACKSPACE)
        self.assertEqual(classify(keystate.VK_RETURN), keystate.ENTER)
        self.assertEqual(classify(keystate.VK_LSHIFT), keystate.MODIFIER)
        self.assertEqual(classify(VK_A), keystate.KEY)


class AudioProcessingTests(unittest.TestCase):
    def _click(self, lead_ms=60, rate=44100):
        lead = np.zeros((int(rate * lead_ms / 1000), 2), np.float32)
        t = np.arange(int(rate * 0.1)) / rate
        body = (np.sin(2 * np.pi * 900 * t) * np.exp(-t * 40)).astype(np.float32)
        tail = np.zeros((int(rate * 0.2), 2), np.float32)
        return np.concatenate([lead, np.stack([body, body], 1), tail])

    def test_trim_removes_leading_silence(self):
        out = audio.trim(self._click(lead_ms=60))
        onset = int(np.argmax(np.abs(out).max(axis=1) > 0.04))
        self.assertLess(onset / 44.1, 2.0, "onset should be within ~1 ms of start")

    def test_trim_removes_silent_tail_and_fades(self):
        src = self._click()
        out = audio.trim(src)
        self.assertLess(len(out), len(src))
        self.assertAlmostEqual(float(np.abs(out[-1]).max()), 0.0, places=4)

    def test_normalize(self):
        out = audio.normalize(self._click() * 0.1, 0.5)
        self.assertAlmostEqual(float(np.abs(out).max()), 0.5, places=4)

    def test_pitch_shift_changes_length(self):
        src = self._click()
        self.assertEqual(len(audio.pitch_shift(src, 1.04)), round(len(src) / 1.04))
        self.assertEqual(len(audio.pitch_shift(src, 1.0)), len(src))

    def test_pitch_factors_center_is_exact(self):
        f = audio.pitch_factors(0.9)
        self.assertEqual(len(f), audio.N_VARIANTS)
        self.assertAlmostEqual(f[len(f) // 2], 0.9)
        self.assertEqual(f, sorted(f))

    def test_to_int16_shapes(self):
        x = np.full((10, 2), 2.0, np.float32)  # clipped
        y = audio.to_int16(x, 2)
        self.assertEqual(y.dtype, np.int16)
        self.assertEqual(int(y.max()), 32767)
        self.assertEqual(audio.to_int16(x, 1).shape, (10, 1))

    def test_perceptual_volume(self):
        self.assertEqual(audio.perceptual_volume(0), 0.0)
        self.assertEqual(audio.perceptual_volume(100), 1.0)
        self.assertLess(audio.perceptual_volume(50), 0.5)
        self.assertEqual(audio.perceptual_volume(150), 1.0)


class SamplePoolTests(unittest.TestCase):
    def test_list_samples_classic_first_and_filters(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("b.wav", "classic.mp3", "a.ogg", "notes.txt"):
                open(os.path.join(d, n), "w").close()
            names = [os.path.basename(x) for x in audio.list_samples(d)]
            self.assertEqual(names, ["classic.mp3", "a.ogg", "b.wav"])
        self.assertEqual(audio.list_samples("does/not/exist"), [])

    def test_match_loudness_equalises_attack(self):
        rate = 44100
        t = np.arange(int(rate * 0.1)) / rate
        hit = (np.sin(2 * np.pi * 300 * t) * np.exp(-t * 30)).astype(np.float32)
        quiet = np.stack([hit * 0.05] * 2, 1)
        loud = np.stack([hit * 0.8] * 2, 1)
        n = int(rate * 0.04)
        rms = lambda x: float(np.sqrt(np.mean(x[:n] ** 2)))
        a, b = audio.match_loudness(quiet), audio.match_loudness(loud)
        self.assertAlmostEqual(rms(a), rms(b), places=4)
        self.assertLessEqual(float(np.abs(audio.match_loudness(loud, target_rms=5.0)).max()), 0.9001)

    def test_bundled_sounds_present(self):
        root = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sounds")
        for group in ("key", "space", "backspace"):
            files = audio.list_samples(os.path.join(root, group))
            self.assertTrue(files, group)
            self.assertTrue(os.path.basename(files[0]).startswith("classic"), group)


class SettingsTests(unittest.TestCase):
    def test_round_trip_and_bad_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "settings.json")
            self.assertEqual(Settings.load(path), Settings())  # missing file
            s = Settings(volume=33, muted=True, creamy=False, first_run=False)
            s.save(path)
            self.assertEqual(Settings.load(path), s)
            with open(path, "w") as f:
                f.write("{not json")
            self.assertEqual(Settings.load(path), Settings())
            with open(path, "w") as f:
                f.write('{"volume": 999, "unknown": 1}')
            self.assertEqual(Settings.load(path).volume, 100)


if __name__ == "__main__":
    unittest.main()
