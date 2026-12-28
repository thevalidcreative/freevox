"""Cloning, transcription, isolation, voice changing and dubbing, on audio made by the library voices."""
import subprocess

import numpy as np
import pytest

from app import audio, config, jobs, voices
from app.engines import stt, tts
from tests.test_real_voices import close, heard

pytestmark = pytest.mark.real_models
LINES = [("af_bella", "Good morning, and thank you for joining the show today."), ("am_michael", "Thanks for having me, it is great to be here with you."),
         ("af_bella", "So tell us about your new book and why you wrote it."), ("am_michael", "Well, it began three years ago when I moved to the coast.")]


@pytest.fixture(scope="module")
def talk(tmp_path_factory):
    """A two-person conversation."""
    x = np.concatenate([np.concatenate([tts.speak(voices.LIBRARY[v], t)[0], np.zeros(9600, np.float32)]) for v, t in LINES])
    p = tmp_path_factory.mktemp("a") / "talk.mp3"
    audio.write_mp3(p, x, 24000)
    return p


def run(c, url, path, **data):
    r = c.post(url, data=data, files={"file": (path.name, path.read_bytes())})
    assert r.status_code == 200, r.text
    return done(c, r.json()["id"])


def done(c, gid):
    if f := jobs.wait(gid):
        f.result(100)
    g = c.get(f"/api/generations/{gid}").json()
    assert g["status"] == "done", g["error"]
    return g


def voiceprint(x, sr):
    import sherpa_onnx as so
    ex = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(config.MODELS / "wespeaker_en_voxceleb_CAM++.onnx")))
    st = ex.create_stream()
    st.accept_waveform(sr, x)
    st.input_finished()
    v = np.array(ex.compute(st))
    return v / np.linalg.norm(v)


def test_transcript_with_speakers(app, ana, talk):
    g = run(ana, "/api/transcripts", talk, speakers="true")
    r = g["result"]
    assert close(r["text"], " ".join(t for _, t in LINES)) > .93
    assert r["speakers"] == 2 and [s["speaker"] for s in r["segments"]] == [0, 1, 0, 1]
    assert all(a["start"] <= b["start"] for a, b in zip(r["words"], r["words"][1:]))
    assert "Speaker 2:" in ana.get(f"/api/generations/{g['id']}/transcript.srt").text


def test_one_person_is_one_speaker(app):
    """A microphone still adjusting its volume used to turn the first word into a second speaker."""
    x, sr = tts.speak(voices.LIBRARY["af_heart"], "Good morning. Tomorrow we will talk about gardening and the weather in spring.")
    loop = np.concatenate([audio.resample(x, sr, 16000)] * 3)
    for start in (0.75, 3.0, 3.25, 4.25, 4.5):
        clip = loop[int(start * 16000):int((start + 8) * 16000)].copy()
        clip[:16000] *= np.linspace(.05, 1, 16000, dtype=np.float32)
        assert len({k for *_, k in stt.diarize(clip)}) == 1, start


def test_silence_and_junk_give_clear_errors(app, ana, tmp_path):
    quiet = tmp_path / "quiet.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=d=3", str(quiet)], check=True)
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(b"not audio" * 500)
    for p, msg in ((quiet, "couldn't hear any speech"), (junk, "no audio we can read")):
        gid = ana.post("/api/transcripts", files={"file": (p.name, p.read_bytes())}).json()["id"]
        if f := jobs.wait(gid):
            f.result(60)
        assert msg in ana.get(f"/api/generations/{gid}").json()["error"]


def test_noise_removal(app, ana, tmp_path):
    x, sr = tts.speak(voices.LIBRARY["af_heart"], LINES[0][1])
    x = np.concatenate([np.zeros(sr, np.float32), x])
    noise = np.random.default_rng(0).normal(0, 0.03, len(x)).astype(np.float32)
    p = tmp_path / "noisy.wav"
    audio.write_mp3(p.with_suffix(".mp3"), x + noise, sr)
    g = run(ana, "/api/isolations", p.with_suffix(".mp3"), mode="noise")
    y = audio.decode(config.FILES / f"{g['id']}.mp3")
    assert np.sqrt(np.mean(y[1600:12000] ** 2)) < 0.005  # the quiet lead-in started at 0.03
    assert close(heard(config.FILES / f"{g['id']}.mp3")["text"], LINES[0][1]) > .85


def test_voice_from_music(app, ana, tmp_path):
    v, sr = tts.speak(voices.LIBRARY["am_michael"], LINES[1][1])
    v = audio.resample(v, sr, 44100)
    t = np.arange(len(v)) / 44100
    music = sum(0.05 * np.sin(2 * np.pi * f * t) for f in (220, 277, 330, 440)).astype(np.float32)
    p = tmp_path / "song.mp3"
    audio.write_mp3(p, np.stack([v + music] * 2), 44100)
    g = run(ana, "/api/isolations", p, mode="music")
    y = audio.decode(config.FILES / f"{g['id']}.mp3", 44100)
    tone = lambda s: np.abs(np.fft.rfft(s[:44100 * 2]))[int(330 * 2)]  # noqa: E731
    assert tone(y) < 0.15 * tone(v + music)
    assert close(heard(config.FILES / f"{g['id']}.mp3")["text"], LINES[1][1]) > .85


def test_clone_and_voice_change(app, ana, ben, talk, tmp_path):
    ref, sr = tts.speak(voices.LIBRARY["am_michael"], LINES[1][1] + " " + LINES[3][1] + " I like long walks by the sea.")
    p = tmp_path / "me.mp3"
    audio.write_mp3(p, ref, sr)
    r = ana.post("/api/voices/clone", data={"name": "Me", "consent": "true"}, files={"files": ("me.mp3", p.read_bytes())})
    assert r.status_code == 200, r.text
    vid = r.json()["id"]
    assert ben.get(f"/api/voices/{vid}/preview").status_code == 404  # clones are private
    said = "Tomorrow we will talk about gardening and the weather in spring."
    x, s2 = tts.speak(voices.resolve(ana.get("/api/me").json()["id"], vid), said)
    other, s3 = tts.speak(voices.LIBRARY["af_bella"], said)
    me, clone, bella = voiceprint(ref, sr), voiceprint(x, s2), voiceprint(other, s3)
    assert me @ clone > 0.25 and me @ clone > bella @ clone + 0.1
    g = run(ana, "/api/voice-changes", talk, voice_id="turbo_f1")
    assert abs(g["duration"] - len(audio.decode(talk)) / 16000) < 2
    assert close(heard(config.FILES / f"{g['id']}.mp3")["text"], " ".join(t for _, t in LINES)) > .85
    sample = voices.resolve(ana.get("/api/me").json()["id"], vid)["sample"]
    assert ana.delete(f"/api/voices/{vid}").status_code == 200
    assert not (config.UPLOADS / sample).exists()


def test_dub_video_spanish_to_english(app, ana, tmp_path):
    x, sr = tts.speak(voices.LIBRARY["ef_dora"], "Hola, bienvenidos a mi casa. Hoy vamos a cocinar una sopa de tomate.")
    audio.write_mp3(tmp_path / "es.mp3", x, sr)
    v = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=10:duration={len(x) / sr}", "-i", str(tmp_path / "es.mp3"),
                    "-pix_fmt", "yuv420p", "-shortest", str(v)], check=True)
    d = run(ana, "/api/dubs", v, target="en")
    r = d["result"]
    assert r["language"] == "es" and r["video"] and r["translated"]
    assert "tomato" in " ".join(s["text"] for s in r["segments"]).lower()
    body = {"segments": r["segments"], "voices": ["af_heart"] * r["speakers"], "keep_background": True}
    assert ana.post(f"/api/dubs/{d['id']}/render", json=body | {"voices": ["ff_siwis"] * r["speakers"]}).status_code == 400
    g = done(ana, ana.post(f"/api/dubs/{d['id']}/render", json=body).json()["id"])
    assert g["media"] == "video" and audio.has_video(config.FILES / f"{g['id']}.mp4")
    h = heard(config.FILES / f"{g['id']}.mp4")
    assert h["language"] == "en" and "tomato" in h["text"].lower()


def test_dub_english_to_every_language(app, ana, talk):
    from app.engines import translate
    for lang in ("es", "fr", "hi", "it", "pt", "zh", "ko"):
        back = translate.translate(translate.translate([LINES[2][1]], "en", lang), lang, "en")[0].lower()
        assert "book" in back, (lang, back)
    d = run(ana, "/api/dubs", talk, target="es")
    r = d["result"]
    assert r["translated"] and "libro" in " ".join(s["text"] for s in r["segments"]).lower()
    g = done(ana, ana.post(f"/api/dubs/{d['id']}/render", json={"segments": r["segments"], "voices": ["ef_dora", "em_alex"], "keep_background": False}).json()["id"])
    h = heard(config.FILES / f"{g['id']}.mp3")
    assert h["language"] == "es" and "libro" in h["text"].lower()
