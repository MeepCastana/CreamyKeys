"""Low-latency click playback.

Everything expensive (decoding, trimming, building pitch variants) happens
once at startup. A key press only picks a pre-built pygame Sound and plays it.
"""

import os
import queue
import random
import threading
import time

import numpy as np

from . import keystate

SAMPLE_RATE = 44100
BUFFER_SAMPLES = 256          # request small; SDL/WASAPI may round up to the device period
MIXER_CHANNELS = 32           # fast typing must not steal voices
PITCH_SPREAD = 0.04           # +-4 % pitch variation in creamy mode
N_VARIANTS = 7
TARGET_PEAK = 0.5             # normalised peak, leaves headroom for overlaps
VELOCITY_RANGE = (0.82, 1.0)  # random per-press gain in creamy mode
AUDIO_EXTS = (".wav", ".ogg", ".mp3")
CLASSIC_STEM = "classic"      # the sample used when creamy mode is off

# kind -> (folder, base pitch, base gain, fallback (folder, pitch) if folder empty)
# Every file in sounds/<folder>/ joins that kind's pool; natural variation
# picks a random sample AND a random pitch variant per press.
SOUND_GROUPS = {
    keystate.KEY: ("key", 1.00, 1.00, None),
    keystate.SPACE: ("space", 1.00, 1.00, None),
    keystate.BACKSPACE: ("backspace", 1.00, 1.00, ("key", 0.97)),
    keystate.ENTER: ("enter", 1.00, 1.00, ("space", 0.88)),  # deeper "thock"
    keystate.MODIFIER: ("key", 0.94, 0.55, None),             # softer Shift/Ctrl/Alt
}


def list_samples(folder: str):
    """Audio files in ``folder``, the classic one first, then alphabetical."""
    try:
        names = [n for n in os.listdir(folder) if n.lower().endswith(AUDIO_EXTS)]
    except OSError:
        return []
    names.sort(key=lambda n: (os.path.splitext(n)[0].lower() != CLASSIC_STEM, n.lower()))
    return [os.path.join(folder, n) for n in names]


# --------------------------------------------------------------------------
# Pure signal processing (unit-tested)
# --------------------------------------------------------------------------

def trim(samples: np.ndarray, rate: int = SAMPLE_RATE, onset_threshold: float = 0.12,
         tail_threshold: float = 0.005, pre_ms: float = 0.3, fade_ms: float = 6.0) -> np.ndarray:
    """Cut everything before the click's transient, and the silent tail.

    The bundled MP3s start with ~55-60 ms of silence plus a few ms of quiet
    pre-noise before the actual hit, which made every click land late.
    Starting right at the transient makes it feel instant.
    Input/output: float32, shape (n, channels).
    """
    mag = np.abs(samples).max(axis=1)
    peak = float(mag.max()) if len(mag) else 0.0
    if peak == 0.0:
        return samples
    onset = int(np.argmax(mag > peak * onset_threshold))
    start = max(0, onset - int(rate * pre_ms / 1000))
    tail = len(mag) - int(np.argmax(mag[::-1] > peak * tail_threshold))
    fade = int(rate * fade_ms / 1000)
    end = min(len(mag), tail + fade)
    out = samples[start:end].astype(np.float32, copy=True)
    # Short fades so the cut points never click.
    fin = onset - start
    if fin > 0:
        out[:fin] *= np.linspace(0.0, 1.0, fin, dtype=np.float32)[:, None]
    fout = min(fade, len(out))
    if fout > 0:
        out[-fout:] *= np.linspace(1.0, 0.0, fout, dtype=np.float32)[:, None]
    return out


def normalize(samples: np.ndarray, target: float = TARGET_PEAK) -> np.ndarray:
    peak = float(np.abs(samples).max()) if samples.size else 0.0
    if peak == 0.0:
        return samples
    return (samples * (target / peak)).astype(np.float32)


def pitch_shift(samples: np.ndarray, factor: float) -> np.ndarray:
    """Resample so playback is ``factor`` times higher (and shorter)."""
    if factor == 1.0:
        return samples.copy()
    n_in = len(samples)
    n_out = max(1, int(round(n_in / factor)))
    src = np.arange(n_out, dtype=np.float64) * factor
    idx = np.arange(n_in, dtype=np.float64)
    out = np.empty((n_out, samples.shape[1]), dtype=np.float32)
    for ch in range(samples.shape[1]):
        out[:, ch] = np.interp(src, idx, samples[:, ch])
    return out


def pitch_factors(base: float = 1.0, spread: float = PITCH_SPREAD, n: int = N_VARIANTS):
    """Pitch factors for the variants. Index n // 2 is always exactly ``base``."""
    return [base * (1.0 + d) for d in np.linspace(-spread, spread, n)]


def to_int16(samples: np.ndarray, channels: int) -> np.ndarray:
    if samples.shape[1] != channels:
        samples = np.repeat(samples[:, :1], channels, axis=1)
    return np.ascontiguousarray(np.clip(samples * 32767.0, -32768, 32767).astype(np.int16))


def perceptual_volume(volume_percent: float) -> float:
    """Slider position to linear gain. Ears are logarithmic, so a plain
    linear slider does almost nothing in its top half."""
    v = max(0.0, min(100.0, float(volume_percent))) / 100.0
    return v ** 1.8


def match_loudness(samples: np.ndarray, target_rms: float = 0.05, window_ms: float = 40.0,
                   max_peak: float = 0.9, rate: int = SAMPLE_RATE) -> np.ndarray:
    """Scale so the attack (first ``window_ms``) has the same RMS loudness
    as every other sample, with a peak ceiling. Peak-normalising alone makes
    recordings with different dynamics sound uneven when mixed in one pool."""
    n = max(1, int(rate * window_ms / 1000))
    rms = float(np.sqrt(np.mean(samples[:n] ** 2))) if samples.size else 0.0
    if rms == 0.0:
        return samples
    out = samples * (target_rms / rms)
    peak = float(np.abs(out).max())
    if peak > max_peak:
        out = out * (max_peak / peak)
    return out.astype(np.float32)


# --------------------------------------------------------------------------
# Engine
# --------------------------------------------------------------------------

class AudioEngine:
    """Owns the pygame mixer on a dedicated worker thread.

    ``press(kind)`` only enqueues and returns immediately, so it is safe to
    call from the keyboard hook. If the mixer dies (audio device unplugged,
    driver reset) the worker re-initialises it and rebuilds the sounds.
    """

    HEALTH_CHECK_SECONDS = 3.0

    def __init__(self, sounds_dir: str, get_settings):
        self._sounds_dir = sounds_dir
        self._get_settings = get_settings
        self._queue = queue.Queue(maxsize=256)
        self._pcm = {}        # kind -> list of (variants[float32], gain)
        self._sounds = {}     # kind -> list of (variants[Sound], gain)
        self._pygame = None
        self._thread = None
        self._stop = threading.Event()
        self.ready = threading.Event()
        self.last_error = None
        self.on_play = None   # optional callback(kind), called from worker thread

    # public ---------------------------------------------------------------
    def start(self):
        self._thread = threading.Thread(target=self._run, name="audio", daemon=True)
        self._thread.start()

    def press(self, kind: str):
        try:
            self._queue.put_nowait(kind)
        except queue.Full:
            pass  # drop rather than ever block the caller

    def stop(self):
        self._stop.set()
        self.press(None)
        if self._thread:
            self._thread.join(timeout=2)

    # worker ---------------------------------------------------------------
    def _run(self):
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame
        self._pygame = pygame
        self._ensure_mixer()
        last_check = time.monotonic()
        while not self._stop.is_set():
            try:
                kind = self._queue.get(timeout=self.HEALTH_CHECK_SECONDS)
            except queue.Empty:
                kind = None
            if self._stop.is_set():
                break
            now = time.monotonic()
            if kind is None or now - last_check > self.HEALTH_CHECK_SECONDS:
                last_check = now
                self._ensure_mixer()
            if kind is not None:
                self._play(kind)
        try:
            pygame.mixer.quit()
        except Exception:
            pass

    def _decode(self, path):
        arr = self._pygame.sndarray.array(self._pygame.mixer.Sound(path))
        if arr.ndim == 1:
            arr = arr[:, None]
        return match_loudness(trim(arr.astype(np.float32) / 32768.0))

    def _decode_all(self):
        """Decode every file once (needs an open mixer), build pitch variants."""
        cache = {}
        for kind, (group, pitch, gain, fallback) in SOUND_GROUPS.items():
            files = list_samples(os.path.join(self._sounds_dir, group))
            if not files and fallback:
                files = list_samples(os.path.join(self._sounds_dir, fallback[0]))
                pitch = pitch * fallback[1]
            pool = []
            for path in files:
                if path not in cache:
                    try:
                        cache[path] = self._decode(path)
                    except Exception as e:  # one bad file must not kill the app
                        cache[path] = None
                        self.last_error = f"{os.path.basename(path)}: {e}"
                if cache[path] is not None:
                    variants = [pitch_shift(cache[path], f) for f in pitch_factors(pitch)]
                    pool.append((variants, gain))
            if pool:
                self._pcm[kind] = pool

    def _ensure_mixer(self):
        pygame = self._pygame
        if pygame.mixer.get_init() and self._sounds:
            return
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.pre_init(SAMPLE_RATE, -16, 2, BUFFER_SAMPLES)
                pygame.mixer.init()
            if not self._pcm:
                self._decode_all()
            pygame.mixer.set_num_channels(MIXER_CHANNELS)
            channels = pygame.mixer.get_init()[2]
            self._sounds = {
                kind: [([pygame.sndarray.make_sound(to_int16(v, channels)) for v in variants], gain)
                       for variants, gain in pool]
                for kind, pool in self._pcm.items()
            }
            self.last_error = None
            self.ready.set()
        except Exception as e:  # pygame.error, no device, ...
            self.last_error = str(e)
            self._sounds = {}
            try:
                pygame.mixer.quit()
            except Exception:
                pass

    def _pick(self, kind, variation):
        pool = self._sounds.get(kind) or self._sounds.get(keystate.KEY)
        if not pool:
            return None, 1.0
        if variation:
            variants, gain = random.choice(pool)
            return random.choice(variants), gain * random.uniform(*VELOCITY_RANGE)
        variants, gain = pool[0]  # classic sample, unshifted pitch
        return variants[len(variants) // 2], gain

    def _play(self, kind: str):
        s = self._get_settings()
        if s.muted or s.volume <= 0 or not self._sounds:
            return
        snd, gain = self._pick(kind, s.creamy)
        if snd is None:
            return
        try:
            ch = snd.play()
            if ch is not None:
                # Per-channel volume: Sound.set_volume would also change copies
                # of this sound that are still ringing out.
                ch.set_volume(perceptual_volume(s.volume) * gain)
        except self._pygame.error as e:
            self.last_error = str(e)
            self._sounds = {}
            try:
                self._pygame.mixer.quit()
            except Exception:
                pass
            return
        if self.on_play:
            try:
                self.on_play(kind)
            except Exception:
                pass
