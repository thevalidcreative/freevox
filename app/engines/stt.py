"""Speech to text: find speech, transcribe it, label speakers, build readable segments."""
import re
import threading
from functools import reduce

import numpy as np

from .. import config
from .runtime import once, path, slot

RATE = 16000
_diarizing = threading.Lock()
PARAKEET = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/"
WHISPER_BASE = "sherpa-onnx-whisper-base/base-"  # quick language check, and translation of last resort
VOICES = "wespeaker_en_voxceleb_CAM++.onnx"
PARAKEET_LANGS = set("bg hr cs da nl en et fi fr de el hu it lv lt mt pl pt ro ru sk sl es sv uk".split())


@once
def _parakeet():
    import sherpa_onnx as so
    return so.OfflineRecognizer.from_transducer(
        encoder=path(PARAKEET + "encoder.int8.onnx"), decoder=path(PARAKEET + "decoder.int8.onnx"), joiner=path(PARAKEET + "joiner.int8.onnx"),
        tokens=path(PARAKEET + "tokens.txt"), num_threads=config.THREADS, model_type="nemo_transducer")


@once
def _whisper_base(language: str, task: str):
    import sherpa_onnx as so
    return so.OfflineRecognizer.from_whisper(
        encoder=path(WHISPER_BASE + "encoder.int8.onnx"), decoder=path(WHISPER_BASE + "decoder.int8.onnx"), tokens=path(WHISPER_BASE + "tokens.txt"),
        num_threads=config.THREADS, language=language, task=task)


@once
def _whisper():
    """Accurate in every language, but slower than Parakeet and unable to translate."""
    from faster_whisper import WhisperModel
    path("whisper-turbo/model.bin")
    return WhisperModel(str(config.MODELS / "whisper-turbo"), device="cpu", compute_type="int8", cpu_threads=config.THREADS)


@once
def _diarizer(num_speakers: int):
    import sherpa_onnx as so
    return so.OfflineSpeakerDiarization(so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=path("sherpa-onnx-pyannote-segmentation-3-0/model.onnx")),
            num_threads=config.THREADS),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=path(VOICES), num_threads=config.THREADS),
        clustering=so.FastClusteringConfig(num_clusters=num_speakers or -1, threshold=0.8), min_duration_on=0.3, min_duration_off=0.5))


@once
def _voiceprinter():
    import sherpa_onnx as so
    return so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=path(VOICES), num_threads=config.THREADS))


def speech_regions(x: np.ndarray) -> list[tuple[float, float]]:
    """Start and end seconds of each stretch of speech, at most about 20 s long."""
    import sherpa_onnx as so
    c = so.VadModelConfig()
    c.silero_vad.model = path("silero_vad.onnx")
    c.silero_vad.threshold, c.silero_vad.min_silence_duration, c.silero_vad.max_speech_duration = 0.4, 0.4, 20
    c.sample_rate = RATE
    vad = so.VoiceActivityDetector(c, buffer_size_in_seconds=60)
    out, w = [], c.silero_vad.window_size

    def drain():
        while not vad.empty():
            s = vad.front
            out.append((s.start / RATE, (s.start + len(s.samples)) / RATE))
            vad.pop()
    for i in range(0, len(x) - w + 1, w):
        vad.accept_waveform(x[i:i + w])
        drain()
    vad.flush()
    drain()
    return out


def _decode(rec, x: np.ndarray, whisper: bool = False):
    st = rec.create_stream()
    if whisper:  # the default cuts off fast speech and non-Latin scripts
        st.set_option("max_tokens_per_second", "16")
    st.accept_waveform(RATE, x)
    with slot:
        rec.decode_stream(st)
    return st.result


def _listen(x: np.ndarray, language: str) -> str:
    """Whisper checks its own output, and tries again when it gets stuck repeating itself."""
    with slot:
        segs, _ = _whisper().transcribe(x, language=language, beam_size=2, without_timestamps=True, condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs if s.compression_ratio < 3)


def detect_language(x: np.ndarray, regions) -> str:
    a, b = max(regions[:5], key=lambda r: r[1] - r[0])
    clip = x[int(a * RATE):int(b * RATE)]
    quick = _decode(_whisper_base("", "transcribe"), clip, True).lang or "en"
    # The quick model confuses some pairs, such as Hindi and Urdu.
    if quick in PARAKEET_LANGS:
        return quick
    with slot:
        return _whisper().detect_language(clip)[0]


def _join(a: str, b: str) -> str:
    """Chinese and Japanese are written without spaces."""
    return a + ("" if ord(b[0]) > 0x3000 and not 0xAC00 <= ord(b[0]) <= 0xD7A3 else " ") + b


def _exact_words(result, t0: float, t1: float) -> list[dict]:
    """Words with the timings the model gave them."""
    words, durs = [], getattr(result, "durations", None) or [0.1] * len(result.tokens)
    for tok, ts, d in zip(result.tokens, result.timestamps, durs):
        if tok.startswith((" ", "▁")) or not words:
            words.append({"text": "", "start": t0 + ts, "end": 0})
        words[-1]["text"] += tok.strip(" ▁")
        words[-1]["end"] = min(t0 + ts + d, t1 + 0.2)
    return [w for w in words if w["text"]]


def _spread_words(text: str, t0: float, t1: float) -> list[dict]:
    """Words sharing out the time between t0 and t1 by length."""
    text = re.sub(r"(?<=[,.!?;:])(?=[\u3040-\u9fff])", " ", text.strip())
    parts = re.findall(r"[^\s。！？，、；]+[。！？，、；]*", text)
    total, pos, out = sum(len(p) + 1 for p in parts), 0, []
    for p in parts:
        s = t0 + (t1 - t0) * pos / total
        pos += len(p) + 1
        out.append({"text": p, "start": s, "end": t0 + (t1 - t0) * pos / total})
    return out


def _join_same_voices(x: np.ndarray, turns: list[tuple[float, float, int]]) -> list[tuple[float, float, int]]:
    """Short recordings often split one person in two, so voices that sound alike become one speaker."""
    def voiceprint(k):
        clips = [x[int(a * RATE):int(b * RATE)] for a, b, s in turns if s == k]
        st = _voiceprinter().create_stream()
        st.accept_waveform(RATE, np.concatenate(clips)[:30 * RATE])
        st.input_finished()
        v = np.array(_voiceprinter().compute(st))
        return v / np.linalg.norm(v), sum(map(len, clips)) / RATE

    def needed(seconds):  # a voice heard for only a moment gives a rougher print, and under 0.7 s says nothing about who it is
        return 0.55 if seconds >= 1.5 else 0.3 if seconds >= 0.7 else -1
    prints = {k: voiceprint(k) for k in {t[2] for t in turns}}
    while len(prints) > 1:
        # In real meetings the same person scored 0.55 or more and different people up to 0.5.
        extra, a, b = max((float(prints[a][0] @ prints[b][0]) - needed(min(prints[a][1], prints[b][1])), a, b)
                          for a in prints for b in prints if a < b)
        if extra < 0:
            break
        turns = [(s, e, a if k == b else k) for s, e, k in turns]
        del prints[b]
        prints[a] = voiceprint(a)
    return turns


def diarize(x: np.ndarray, num_speakers: int = 0, progress=lambda p: None) -> list[tuple[float, float, int]]:
    def tick(done, total):
        progress(done / max(total, 1))
        return 0
    with _diarizing:  # not the shared slot: a long meeting takes minutes, and speech requests shouldn't wait for it
        turns = [(t.start, t.end, t.speaker) for t in _diarizer(num_speakers).process(x, tick).sort_by_start_time()]
        if not num_speakers:
            turns = _join_same_voices(x, turns)
    talk: dict[int, float] = {}
    for a, b, k in turns:
        talk[k] = talk.get(k, 0) + b - a
    if not num_speakers:  # laughter and noise can look like extra people who barely speak
        turns = [t for t in turns if talk[t[2]] >= 0.02 * sum(talk.values())]
    order: dict[int, int] = {}
    return [(a, b, order.setdefault(k, len(order))) for a, b, k in turns]


def _speaker_of(w: dict, turns) -> int:
    overlap: dict[int, float] = {}
    for s, e, k in turns:
        o = min(e, w["end"]) - max(s, w["start"])
        if o > 0:
            overlap[k] = overlap.get(k, 0) + o
    if overlap:
        return max(overlap, key=overlap.get)
    mid = (w["start"] + w["end"]) / 2
    return min(turns, key=lambda t: min(abs(t[0] - mid), abs(t[1] - mid)))[2] if turns else 0


def segments(words: list[dict]) -> list[dict]:
    """Group words into lines, breaking at speaker changes, pauses and sentence ends."""
    out: list[dict] = []
    for w in words:
        cur = out[-1] if out else None
        if (cur is None or w["speaker"] != cur["speaker"] or w["start"] - cur["end"] > 0.8
                or (cur["text"][-1] in ".!?。！？।" and cur["end"] - cur["start"] > 2.5) or cur["end"] - cur["start"] > 12):
            out.append({"start": w["start"], "end": w["end"], "speaker": w["speaker"], "text": w["text"]})
        else:
            cur["text"] = _join(cur["text"], w["text"])
            cur["end"] = w["end"]
    return [s | {"start": round(s["start"], 2), "end": round(s["end"], 2)} for s in out]


def transcribe(x: np.ndarray, language: str = "", speakers: bool = False, num_speakers: int = 0, translate: bool = False, progress=lambda p: None) -> dict:
    """x is 16 kHz mono. translate=True returns English text whatever the spoken language."""
    regions = speech_regions(x)
    if not regions:
        return {"language": language or "", "text": "", "words": [], "segments": [], "speakers": 0, "exact_timing": True}
    if language not in PARAKEET_LANGS and language not in _whisper().supported_languages:
        language = detect_language(x, regions)  # none given, or not one we know
    fast = language in PARAKEET_LANGS and not translate
    words = []
    for n, (a, b) in enumerate(regions):
        a, b = max(0, a - 0.1), min(len(x) / RATE, b + 0.1)
        clip = x[int(a * RATE):int(b * RATE)]
        if fast:
            words += _exact_words(_decode(_parakeet(), clip), a, b)
        else:
            words += _spread_words(_decode(_whisper_base(language, "translate"), clip, True).text if translate else _listen(clip, language), a, b)
        progress((n + 1) / len(regions) * (0.5 if speakers else 1))
    turns = diarize(x, num_speakers, lambda p: progress(0.5 + p / 2)) if speakers and words else []
    for w in words:
        w["speaker"] = _speaker_of(w, turns)
        w["start"], w["end"] = round(w["start"], 3), round(max(w["end"], w["start"]), 3)
    return {"language": language, "text": reduce(_join, (w["text"] for w in words)) if words else "", "words": words, "segments": segments(words),
            "speakers": len({w["speaker"] for w in words}), "exact_timing": fast}


def _clock(t: float, sep: str) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}{sep}{ms % 1000:03}"


def export(result: dict, fmt: str) -> str:
    segs, many = result["segments"], result.get("speakers", 1) > 1
    tag = lambda s: f"Speaker {s['speaker'] + 1}: " if many else ""  # noqa: E731
    if fmt == "srt":
        return "\n".join(f"{i}\n{_clock(s['start'], ',')} --> {_clock(s['end'], ',')}\n{tag(s)}{s['text']}\n" for i, s in enumerate(segs, 1))
    if fmt == "vtt":
        return "WEBVTT\n\n" + "\n".join(f"{_clock(s['start'], '.')} --> {_clock(s['end'], '.')}\n{tag(s)}{s['text']}\n" for s in segs)
    return "\n".join(tag(s) + s["text"] for s in segs)
