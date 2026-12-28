"""Speaks with the real models, then transcribes the result to prove the words are there."""
import difflib
import re

import pytest

from app import audio, config, jobs, studio, voices
from app.engines import stt, tts

pytestmark = pytest.mark.real_models


def heard(path, lang=""):
    return stt.transcribe(audio.decode(path), lang)


def close(a, b):
    n = lambda s: re.sub(r"[\W_]", "", s.lower())  # noqa: E731
    return difflib.SequenceMatcher(None, n(a), n(b), autojunk=False).ratio()


@pytest.mark.parametrize("vid,lang,low", [("af_heart", "en", .9), ("bm_george", "en-gb", .9), ("ef_dora", "es", .85), ("ff_siwis", "fr", .8), ("if_sara", "it", .8),
                                          ("pf_dora", "pt", .75), ("turbo_f1", "en", .9), ("turbo_m1", "es", .85), ("turbo_f2", "ko", .55)])
def test_languages(app, vid, lang, low):
    r = heard(studio.preview(voices.LIBRARY[vid], lang))
    assert r["language"] == lang.split("-")[0]
    assert close(r["text"], voices.SAMPLES[lang]) >= low, r["text"]


def test_hindi_and_mandarin_words(app):
    for vid, lang, low in (("hf_alpha", "hi", .8), ("zf_xiaoxiao", "zh", .8)):
        r = heard(studio.preview(voices.LIBRARY[vid]))
        assert r["language"] == lang and close(r["text"], voices.SAMPLES[lang]) >= low, r["text"]


def test_unknown_words_are_spoken(app):
    x, _ = tts.speak(voices.LIBRARY["af_heart"], "Zyntrova.")
    assert len(x) > 12000


def test_speech_end_to_end(app, ana):
    body = "The quick brown fox jumps over the lazy dog. <break time=\"1s\"/> Every feature is completely free."
    gid = ana.post("/api/speech", json={"voice_id": "af_heart", "text": body}).json()["id"]
    live = ana.get(f"/api/generations/{gid}/media").content  # follows the file while it is being written
    g = ana.get(f"/api/generations/{gid}").json()
    assert g["status"] == "done" and g["duration"] > 4
    assert live == (config.FILES / f"{gid}.mp3").read_bytes()
    assert close(heard(config.FILES / f"{gid}.mp3")["text"], "The quick brown fox jumps over the lazy dog. Every feature is completely free.") > .9
    assert ana.get(f"/api/generations/{gid}/media?format=wav&download=1").content[:4] == b"RIFF"
    assert ana.delete(f"/api/generations/{gid}").status_code == 200
    assert not (config.FILES / f"{gid}.mp3").exists()


def test_v1_speech_and_stream(app, ana):
    h = {"xi-api-key": ana.post("/api/keys", json={}).json()["key"]}
    r = app.post("/v1/text-to-speech/turbo_m2?output_format=pcm_16000", headers=h, json={"text": "Hello from the API.", "model_id": "eleven_multilingual_v2"})
    assert r.status_code == 200 and len(r.content) > 16000
    s = app.post("/v1/text-to-speech/turbo_m2/stream", headers=h, json={"text": "Hello from the stream."})
    assert s.status_code == 200 and len(s.content) > 8000
    assert app.post("/v1/text-to-speech/turbo_m2?output_format=exe", headers=h, json={"text": "x"}).status_code == 400


def test_studio_project(app, ana):
    blocks = [{"voice_id": "af_heart", "text": "Good morning."}, {"voice_id": "turbo_m1", "text": "Nice to meet you."}]
    pid = ana.post("/api/projects", json={"title": "Chat", "blocks": blocks}).json()["id"]
    gid = ana.post(f"/api/projects/{pid}/render").json()["id"]
    if f := jobs.wait(gid):
        f.result(60)
    assert ana.get(f"/api/generations/{gid}").json()["status"] == "done"
    assert close(heard(config.FILES / f"{gid}.mp3")["text"], "Good morning. Nice to meet you.") > .85


def test_blended_voice(app, ana):
    mix = {"af_heart": 60, "am_michael": 40}
    assert len(ana.post("/api/voices/blend/preview", json={"mix": mix}).content) > 5000
    v = ana.post("/api/voices/blend", json={"mix": mix, "name": "Blend"}).json()
    assert close(heard(studio.preview(voices.resolve(ana.get("/api/me").json()["id"], v["id"])))["text"], voices.SAMPLES["en"]) > .9
