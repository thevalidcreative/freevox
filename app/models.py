"""Downloads the open models once. Run with: python -m app.models"""
import hashlib
import shutil
import sys
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
M2M100 = "https://huggingface.co/gn64/M2M100_418M_CTranslate2/resolve/18e406c615ef2991fa74d53734bf66b0a6b10cb4"
# (release or base URL, asset, path that must exist afterwards, sha256 of the asset, purpose, licence)
MANIFEST = [
    ("tts-models", "kokoro-multi-lang-v1_0.tar.bz2", "kokoro-multi-lang-v1_0/model.onnx", "554078e536e7f426be00f3bda601307dbc26b3baa3607af962abe61fe167c25c", "Main voices (Kokoro)", "Apache-2.0"),
    ("tts-models", "sherpa-onnx-supertonic-tts-int8-2026-03-06.tar.bz2", "sherpa-onnx-supertonic-tts-int8-2026-03-06/vocoder.int8.onnx", "8c74359f63edd5045d47747f65331f0f6dbcbc91d7e898dd756d631295fe3259", "Turbo voices (Supertonic)", "OpenRAIL-M"),
    ("tts-models", "sherpa-onnx-pocket-tts-int8-2026-01-26.tar.bz2", "sherpa-onnx-pocket-tts-int8-2026-01-26/lm_main.int8.onnx", "f4da7c7bd465f7b91e89191487fe90504396a51d6f0bcf94d0787633e2657293", "Voice cloning (Kyutai Pocket TTS)", "CC-BY-4.0"),
    ("asr-models", "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2", "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/joiner.int8.onnx", "45894326b0394a80b928be7f80dad937e94275acd0ebbd8de356c95f4d539f9d", "Speech to text, 25 languages (NVIDIA Parakeet)", "CC-BY-4.0"),
    ("asr-models", "sherpa-onnx-whisper-base.tar.bz2", "sherpa-onnx-whisper-base/base-decoder.int8.onnx", "911b2083efd7c0dca2ac3b358b75222660dc09fb716d64fbfc417ba6c99ff3de", "Detects the spoken language (OpenAI Whisper base)", "MIT"),
    ("asr-models", "sherpa-onnx-whisper-turbo.tar.bz2", "sherpa-onnx-whisper-turbo/turbo-decoder.int8.onnx", "b11acbbcd660b44a8e0df33724feb5aaa709cf65668f2823d59f656312544f22", "Speech to text, other languages (OpenAI Whisper large-v3-turbo)", "MIT"),
    ("asr-models", "silero_vad.onnx", "silero_vad.onnx", "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6", "Finds speech in audio (Silero VAD)", "MIT"),
    ("speech-enhancement-models", "gtcrn_simple.onnx", "gtcrn_simple.onnx", "e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534", "Noise removal (GTCRN)", "MIT"),
    ("source-separation-models", "UVR-MDX-NET-Voc_FT.onnx", "UVR-MDX-NET-Voc_FT.onnx", "e411182ce2c53541fefdcc99a8f46f2fe03978eb22038b9497c1d9d95a00fad4", "Separates voice from music (Ultimate Vocal Remover)", "MIT"),
    ("speaker-segmentation-models", "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2", "sherpa-onnx-pyannote-segmentation-3-0/model.onnx", "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488", "Finds speaker changes (pyannote)", "MIT"),
    ("speaker-recongition-models", "wespeaker_en_voxceleb_resnet34_LM.onnx", "wespeaker_en_voxceleb_resnet34_LM.onnx", "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b", "Tells speakers apart (WeSpeaker)", "CC-BY-4.0"),
    (M2M100, "model.bin", "m2m100-418m/model.bin", "a1826980fc5c037e69c7ac94fcb56c03001a66f380eb71863cc0a3879e71421b", "Translation for dubbing (Meta M2M100)", "MIT"),
    (M2M100, "config.json", "m2m100-418m/config.json", "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af", "Translation for dubbing (Meta M2M100)", "MIT"),
    (M2M100, "shared_vocabulary.json", "m2m100-418m/shared_vocabulary.json", "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e", "Translation for dubbing (Meta M2M100)", "MIT"),
    (M2M100, "sentencepiece.bpe.model", "m2m100-418m/sentencepiece.bpe.model", "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a", "Translation for dubbing (Meta M2M100)", "MIT"),
]


def missing() -> list[tuple]:
    return [m for m in MANIFEST if not (config.MODELS / m[2]).exists()]


def _fetch(item: tuple) -> str:
    release, asset, dest, sha, *_ = item
    url = f"{release if release.startswith('https:') else f'{BASE}/{release}'}/{asset}"
    (config.MODELS / dest).parent.mkdir(parents=True, exist_ok=True)
    tmp = config.MODELS / (asset + ".part")
    h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
        while block := r.read(1 << 20):
            h.update(block)
            f.write(block)
    if h.hexdigest() != sha:
        tmp.unlink()
        raise RuntimeError(f"{asset}: checksum mismatch, got {h.hexdigest()}")
    if asset.endswith(".tar.bz2"):
        # Unpack beside the target, then move, so an interrupted unpack is never mistaken for a finished one.
        stage = config.MODELS / (asset + ".unpack")
        shutil.rmtree(stage, ignore_errors=True)
        with tarfile.open(tmp) as t:
            t.extractall(stage, filter="data")
        for d in stage.iterdir():
            dest = config.MODELS / d.name
            shutil.rmtree(dest, ignore_errors=True)
            d.rename(dest)
        stage.rmdir()
        tmp.unlink()
    else:
        tmp.rename(config.MODELS / dest)
    return asset


def download() -> None:
    config.MODELS.mkdir(parents=True, exist_ok=True)
    todo = missing()
    if not todo:
        print("All models are ready.")
        return
    print(f"Downloading {len(todo)} files to {config.MODELS} (about 2 GB in total, one time only)")
    with ThreadPoolExecutor(4) as ex:
        for name in ex.map(_fetch, todo):
            print("  ready:", name, flush=True)


if __name__ == "__main__":
    try:
        download()
    except Exception as e:
        sys.exit(f"Download failed: {e}\nRun the same command again to continue.")
