"""Voice isolation: remove noise from speech, or lift a voice out of music."""
import numpy as np

from .. import config
from .runtime import once, path, slot


@once
def _denoiser():
    import sherpa_onnx as so
    return so.OfflineSpeechDenoiser(so.OfflineSpeechDenoiserConfig(model=so.OfflineSpeechDenoiserModelConfig(
        gtcrn=so.OfflineSpeechDenoiserGtcrnModelConfig(model=path("gtcrn_simple.onnx")), num_threads=config.THREADS)))


@once
def _separator():
    import sherpa_onnx as so
    return so.OfflineSourceSeparation(so.OfflineSourceSeparationConfig(model=so.OfflineSourceSeparationModelConfig(
        uvr=so.OfflineSourceSeparationUvrModelConfig(model=path("UVR-MDX-NET-Voc_FT.onnx")), num_threads=config.THREADS)))


def denoise(x16k: np.ndarray) -> tuple[np.ndarray, int]:
    with slot:
        a = _denoiser().run(x16k, 16000)
    return np.array(a.samples, dtype=np.float32), a.sample_rate


def split_voice(x: np.ndarray, progress=lambda p: None) -> tuple[np.ndarray, np.ndarray]:
    """44.1 kHz stereo in; (voice, everything else) out, same shape.

    Works through 30 s pieces with a 1 s crossfade so long files don't hold the machine or fill memory.
    """
    sr, n = 44100, x.shape[1]
    size, fade = 30 * sr, sr
    voice = np.zeros_like(x)
    pos = 0
    while pos < n:
        piece = x[:, pos:pos + size + fade]
        with slot:
            v = np.array(_separator().process(sample_rate=sr, samples=np.ascontiguousarray(piece)).stems[0].data, dtype=np.float32)
        v = v[:, :piece.shape[1]]
        v = np.pad(v, ((0, 0), (0, piece.shape[1] - v.shape[1])))
        k = min(fade, v.shape[1]) if pos else 0
        if k:
            ramp = np.linspace(0, 1, k, dtype=np.float32)
            voice[:, pos:pos + k] = voice[:, pos:pos + k] * (1 - ramp) + v[:, :k] * ramp
        voice[:, pos + k:pos + v.shape[1]] = v[:, k:]
        pos += size
        progress(min(pos / n, 1))
    return voice, x - voice
