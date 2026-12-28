"""Text to speech. Three engines share one entry point: speak(voice, text, ...)."""
import threading

import numpy as np

from .. import audio, config
from .runtime import once, path, slot

KOKORO, SUPER, POCKET = "kokoro-multi-lang-v1_0/", "sherpa-onnx-supertonic-tts-int8-2026-03-06/", "sherpa-onnx-pocket-tts-int8-2026-01-26/"
ESPEAK = {"en": "en-us", "en-gb": "en-gb", "es": "es", "fr": "fr-fr", "hi": "hi", "it": "it", "pt": "pt-br"}
_espeak_lock = threading.Lock()  # espeak keeps global state


@once
def _kokoro():
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = config.THREADS
    s = ort.InferenceSession(path(KOKORO + "model.onnx"), so, providers=["CPUExecutionProvider"])
    names = s.get_modelmeta().custom_metadata_map["speaker_names"].split(",")
    styles = np.fromfile(path(KOKORO + "voices.bin"), dtype=np.float32).reshape(len(names), 510, 1, 256)
    tokens = {}
    for line in open(path(KOKORO + "tokens.txt"), encoding="utf8"):
        sym, i = line.rstrip("\n").rsplit(" ", 1)
        tokens[sym or " "] = int(i)
    return s, dict(zip(names, styles)), tokens, {n: i for i, n in enumerate(names)}


@once
def _espeak(lang: str):
    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper
    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    return EspeakBackend(ESPEAK[lang], preserve_punctuation=True, with_stress=True, language_switch="remove-flags")


def phonemes(text: str, lang: str) -> str:
    with _espeak_lock:
        return _espeak(lang).phonemize([text], strip=True)[0]


def _sherpa_tts(configure):
    import sherpa_onnx as so
    c = so.OfflineTtsConfig()
    c.model.num_threads = config.THREADS
    configure(so, c.model)
    return so.OfflineTts(c)


@once
def _mandarin():
    """Mandarin needs sherpa's Chinese dictionary; espeak's Chinese is poor."""
    d = path(KOKORO)

    def conf(so, m):
        m.kokoro = so.OfflineTtsKokoroModelConfig(model=f"{d}/model.onnx", voices=f"{d}/voices.bin", tokens=f"{d}/tokens.txt",
                                                 lexicon=f"{d}/lexicon-us-en.txt,{d}/lexicon-zh.txt", data_dir=f"{d}/espeak-ng-data")
    return _sherpa_tts(conf)


@once
def _supertonic():
    d = path(SUPER)

    def conf(so, m):
        m.supertonic = so.OfflineTtsSupertonicModelConfig(
            duration_predictor=f"{d}/duration_predictor.int8.onnx", text_encoder=f"{d}/text_encoder.int8.onnx",
            vector_estimator=f"{d}/vector_estimator.int8.onnx", vocoder=f"{d}/vocoder.int8.onnx",
            tts_json=f"{d}/tts.json", unicode_indexer=f"{d}/unicode_indexer.bin", voice_style=f"{d}/voice.bin")
    return _sherpa_tts(conf)


@once
def _pocket():
    d = path(POCKET)

    def conf(so, m):
        m.pocket = so.OfflineTtsPocketModelConfig(
            lm_flow=f"{d}/lm_flow.int8.onnx", lm_main=f"{d}/lm_main.int8.onnx", encoder=f"{d}/encoder.onnx",
            decoder=f"{d}/decoder.int8.onnx", text_conditioner=f"{d}/text_conditioner.onnx",
            vocab_json=f"{d}/vocab.json", token_scores_json=f"{d}/token_scores.json")
    return _sherpa_tts(conf)


def _run_kokoro(text: str, lang: str, mix: dict[str, float], speed: float) -> tuple[np.ndarray, int]:
    sess, styles, tokens, _ = _kokoro()
    total = sum(mix.values())
    style = sum(styles[n] * (w / total) for n, w in mix.items())
    ids = [tokens[c] for c in phonemes(text, lang) if c in tokens]
    out = []
    while ids:  # the model takes at most 510 symbols at once
        part, ids = ids[:505], ids[505:]
        with slot:
            out.append(sess.run(None, {"tokens": np.array([[0, *part, 0]], dtype=np.int64),
                                       "style": style[len(part)].astype(np.float32),
                                       "speed": np.array([speed], dtype=np.float32)})[0].squeeze())
    return (np.concatenate(out) if out else np.zeros(1, np.float32)), 24000


def _run_sherpa(engine, text: str, **opts) -> tuple[np.ndarray, int]:
    import sherpa_onnx as so
    g = so.GenerationConfig()
    for k, v in opts.items():
        setattr(g, k, v)
    with slot:
        a = engine.generate(text, g)
    return np.array(a.samples, dtype=np.float32), a.sample_rate


def _run_clone(text: str, sample: str, speed: float) -> tuple[np.ndarray, int]:
    ref = _sample(sample)
    # The cloning model occasionally rambles on past the text, so an implausibly long take is redone.
    longest = 4 + len(text) / 7
    best = None
    for _ in range(3):
        x, sr = _run_sherpa(_pocket(), text, reference_audio=ref, reference_sample_rate=24000, num_steps=5)
        if len(x) and (best is None or len(x) < len(best)):
            best = x
        if len(x) and len(x) / sr <= longest:
            break
    if best is None:
        raise RuntimeError("The cloning model returned no audio")
    return audio.tempo(best[:int(longest * 2 * sr)], sr, speed), sr


@once
def _sample(file: str) -> np.ndarray:
    return audio.decode(config.UPLOADS / file, 24000)


def speak(voice: dict, text: str, lang: str | None = None, speed: float = 1.0) -> tuple[np.ndarray, int]:
    """voice comes from voices.resolve(). Returns mono float32 samples and their sample rate."""
    lang = lang if lang in voice["languages"] else voice["languages"][0]
    speed = min(max(speed, 0.5), 2.0)
    if voice["engine"] == "pocket":
        x, sr = _run_clone(text, voice["sample"], speed)
    elif voice["engine"] == "supertonic":
        x, sr = _run_sherpa(_supertonic(), text, sid=voice["sid"], speed=speed, num_steps=8, extra={"lang": lang})
    elif lang == "zh":
        name = max(voice["mix"], key=voice["mix"].get)
        x, sr = _run_sherpa(_mandarin(), text, sid=_kokoro()[3][name], speed=speed)
    else:
        x, sr = _run_kokoro(text, lang, voice["mix"], speed)
    if not len(x) or not np.isfinite(x).all():
        raise RuntimeError("The voice model returned no usable audio")
    return x, sr
