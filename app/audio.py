"""Everything that touches ffmpeg: decoding uploads, encoding results, stretching and mixing."""
import subprocess
from pathlib import Path

import numpy as np

from . import config

# Uploads are untrusted. Only real media containers are opened, so playlist formats
# cannot be used to make ffmpeg read other files or fetch URLs.
_SAFE_IN = ["-protocol_whitelist", "file,pipe", "-format_whitelist",
            "mp3,wav,flac,ogg,aac,aiff,amr,avi,w64,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2"]
FORMATS = {"mp3": "audio/mpeg", "wav": "audio/wav", "pcm": "audio/pcm", "mp4": "video/mp4"}


class AudioError(ValueError):
    """A problem with the user's file, worded for the user."""


def decode(path: Path | str, rate: int = 16000, channels: int = 1) -> np.ndarray:
    """Float32 samples: shape (n,) for mono, (channels, n) otherwise."""
    limit = config.MAX_AUDIO_MINUTES * 60
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *_SAFE_IN, "-i", str(path), "-vn", "-map", "0:a:0", "-t", str(limit + 1),
                        "-ac", str(channels), "-ar", str(rate), "-f", "f32le", "pipe:1"], capture_output=True)
    x = np.frombuffer(p.stdout, dtype=np.float32)
    if p.returncode or x.size < rate * channels // 10:
        raise AudioError("That file has no audio we can read. Try an MP3, WAV, M4A, OGG, FLAC, MP4 or WebM file.")
    if x.size > limit * rate * channels:
        raise AudioError(f"That file is longer than {config.MAX_AUDIO_MINUTES} minutes, the limit on this server.")
    return x.copy() if channels == 1 else x.reshape(-1, channels).T.copy()


def has_video(path: Path | str) -> bool:
    p = subprocess.run(["ffprobe", "-v", "error", *_SAFE_IN, "-select_streams", "V", "-show_entries", "stream=codec_type",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return "video" in p.stdout


class Mp3Writer:
    """Encodes to MP3 as samples arrive, so a file can be played while it is still being made."""

    def __init__(self, path: Path, rate: int, title: str = ""):
        self.rate, self.samples = rate, 0
        self.p = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0",
             "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", "-write_xing", "0", "-flush_packets", "1",
             "-metadata", f"title={title[:80]}", "-metadata", "comment=AI-generated speech (Freevox)", str(path)],
            stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def write(self, x: np.ndarray) -> None:
        x = np.clip(np.asarray(x, dtype=np.float32), -1, 1)
        self.samples += len(x)
        self.p.stdin.write(x.tobytes())
        self.p.stdin.flush()

    def close(self) -> float:
        self.p.stdin.close()
        if self.p.wait():
            raise RuntimeError("ffmpeg could not encode the audio")
        return self.samples / self.rate

    def abort(self) -> None:
        self.p.kill()
        self.p.wait()


def write_mp3(path: Path, x: np.ndarray, rate: int, title: str = "") -> float:
    """x is mono (n,) or stereo (2, n)."""
    ch = 1 if x.ndim == 1 else x.shape[0]
    raw = np.clip(x if ch == 1 else x.T, -1, 1).astype(np.float32).tobytes()
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", str(ch), "-i", "pipe:0",
                    "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", "-metadata", f"title={title[:80]}", str(path)],
                   input=raw, check=True, capture_output=True)
    return x.shape[-1] / rate


def convert(path: Path, fmt: str) -> bytes:
    """fmt: wav, or ElevenLabs-style names such as mp3_44100_128 and pcm_16000."""
    kind, _, rest = fmt.partition("_")
    rate = rest.split("_")[0] or "44100"
    if kind not in ("mp3", "pcm", "wav") or rate not in ("8000", "16000", "22050", "24000", "32000", "44100", "48000"):
        raise AudioError(f"Unknown output format: {fmt}")
    out = {"mp3": ["-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3"], "pcm": ["-f", "s16le"], "wav": ["-f", "wav"]}[kind]
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", rate, *out, "pipe:1"],
                          capture_output=True, check=True).stdout


def tempo(x: np.ndarray, rate: int, factor: float) -> np.ndarray:
    """Change speed without changing pitch."""
    if abs(factor - 1) < 0.02 or not len(x):
        return x
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0",
                        "-af", f"atempo={min(max(factor, 0.5), 2.0)}", "-f", "f32le", "pipe:1"],
                       input=x.astype(np.float32).tobytes(), capture_output=True, check=True)
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst:
        return x
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(src), "-ac", "1", "-i", "pipe:0",
                        "-ar", str(dst), "-f", "f32le", "pipe:1"], input=x.astype(np.float32).tobytes(), capture_output=True, check=True)
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def mux_video(video: Path, audio: Path, out: Path) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *_SAFE_IN, "-i", str(video), "-i", str(audio), "-map", "0:V:0", "-map", "1:a:0",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", str(out)], check=True, capture_output=True)
