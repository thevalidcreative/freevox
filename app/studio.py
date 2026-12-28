"""What each feature does, written as job functions on top of the engines."""
import time

import numpy as np

from . import audio, config, db, jobs, text, voices
from .engines import enhance, stt, translate, tts
from .engines.runtime import once

OUT_RATE = 44100


def _level(x: np.ndarray) -> np.ndarray:
    """Bring different engines to a similar loudness without clipping."""
    loud = np.abs(x) > 0.01
    if not loud.any():
        return x
    rms = float(np.sqrt(np.mean(x[loud] ** 2)))
    return x * min(0.1 / rms, 0.97 / float(np.abs(x).max()))


def speech(user_id: str, voice_id: str, body: str, lang: str | None = None, speed: float = 1.0) -> str:
    voice = voices.resolve(user_id, voice_id)
    items = text.chunks(body)

    def run(ctx: jobs.Context):
        _, path = ctx.file("mp3")
        out = None
        try:
            for i, (kind, val) in enumerate(items):
                if kind == "say":
                    x, sr = tts.speak(voice, val, lang, speed)
                    x = _level(x)
                    out = out or audio.Mp3Writer(path, sr, body)
                    out.write(x)
                elif out:
                    out.write(np.zeros(int(val * out.rate), np.float32))
                ctx.progress((i + 1) / len(items))
            return {"duration": out.close()}
        except BaseException:
            if out:
                out.abort()
            raise
    return jobs.submit(user_id, "tts", body, run, pool="quick", file="mp3",
                       params={"voice_id": voice_id, "voice": voice["name"], "language": lang, "speed": speed, "text": body})


def project(user_id: str, title: str, blocks: list[dict], gap: float) -> str:
    """A script with a voice for each block, rendered as one file."""
    plan = [(voices.resolve(user_id, b["voice_id"]), text.chunks(b["text"]), b.get("language"), b.get("speed", 1.0)) for b in blocks if b["text"].strip()]

    def run(ctx: jobs.Context):
        _, path = ctx.file("mp3")
        total, done = sum(len(p[1]) for p in plan), 0
        out = audio.Mp3Writer(path, OUT_RATE, title)
        try:
            for n, (voice, items, lang, speed) in enumerate(plan):
                if n:
                    out.write(np.zeros(int(gap * OUT_RATE), np.float32))
                for kind, val in items:
                    if kind == "say":
                        x, sr = tts.speak(voice, val, lang, speed)
                        out.write(audio.resample(_level(x), sr, OUT_RATE))
                    else:
                        out.write(np.zeros(int(val * OUT_RATE), np.float32))
                    done += 1
                    ctx.progress(done / total)
            return {"duration": out.close()}
        except BaseException:
            out.abort()
            raise
    return jobs.submit(user_id, "studio", title, run, file="mp3")


def transcription(user_id: str, source: str, name: str, language: str, speakers: bool, num_speakers: int) -> str:
    def run(ctx: jobs.Context):
        ctx.progress(0.02, "Reading audio")
        x = audio.decode(config.UPLOADS / source)
        ctx.progress(0.05, "Transcribing")
        r = stt.transcribe(x, language, speakers, num_speakers, progress=ctx.part(0.05, 0.98))
        if not r["words"]:
            raise audio.AudioError("We couldn't hear any speech in that file.")
        return {"result": r, "duration": len(x) / stt.RATE}
    return jobs.submit(user_id, "transcript", name, run, source=source)


def isolation(user_id: str, source: str, name: str, mode: str) -> str:
    def run(ctx: jobs.Context):
        ctx.progress(0.02, "Reading audio")
        fname, path = ctx.file("mp3")
        if mode == "music":
            x = audio.decode(config.UPLOADS / source, 44100, 2)
            ctx.progress(0.05, "Separating the voice")
            v, _ = enhance.split_voice(x, ctx.part(0.05, 0.95))
            return {"file": fname, "duration": audio.write_mp3(path, v, 44100, name)}
        x = audio.decode(config.UPLOADS / source)
        ctx.progress(0.1, "Removing noise")
        out, step = [], 60 * stt.RATE
        for i in range(0, len(x), step):
            y, sr = enhance.denoise(x[i:i + step])
            out.append(y)
            ctx.progress(0.1 + 0.85 * min(1, (i + step) / len(x)))
        return {"file": fname, "duration": audio.write_mp3(path, np.concatenate(out), sr, name)}
    return jobs.submit(user_id, "isolation", name, run, source=source, params={"mode": mode})


def _render_timed(segs: list[dict], pick, total: float, lang: str | None, progress) -> np.ndarray:
    """Speak each segment at its original time. Speech that runs long is sped up a little, then allowed to push later lines back."""
    out = np.zeros(int((total + 30) * OUT_RATE), np.float32)
    free = 0.0
    for i, s in enumerate(segs):
        progress(i / len(segs))
        parts = [tts.speak(pick(s), c, lang) for k, c in text.chunks(s["text"]) if k == "say"]
        if not parts:
            continue
        x = _level(audio.resample(np.concatenate([p[0] for p in parts]), parts[0][1], OUT_RATE))
        nxt = segs[i + 1]["start"] if i + 1 < len(segs) else total + 1
        start = max(s["start"], free)
        room = max(nxt - start - 0.05, 0.4)
        x = audio.tempo(x, OUT_RATE, min(max(len(x) / OUT_RATE / room, 1.0), 1.35))
        a = int(start * OUT_RATE)
        x = x[:len(out) - a]
        out[a:a + len(x)] += x
        free = start + len(x) / OUT_RATE
    return out[:int(max(total, free) * OUT_RATE)]


def voice_change(user_id: str, voice_id: str, source: str, name: str) -> str:
    voice = voices.resolve(user_id, voice_id)

    def run(ctx: jobs.Context):
        ctx.progress(0.02, "Reading audio")
        x = audio.decode(config.UPLOADS / source)
        ctx.progress(0.05, "Listening")
        r = stt.transcribe(x, progress=ctx.part(0.05, 0.4))
        if not r["segments"]:
            raise audio.AudioError("We couldn't hear any speech in that file.")
        if r["language"] not in {l.split("-")[0] for l in voice["languages"]}:
            names = ", ".join(voices.LANGUAGES[l] for l in voice["languages"])
            raise audio.AudioError(f"{voice['name']} speaks {names}, but this recording is in another language. Pick a voice that matches.")
        ctx.progress(0.4, "Speaking in the new voice")
        y = _render_timed(r["segments"], lambda s: voice, len(x) / stt.RATE, r["language"], ctx.part(0.4, 0.95))
        fname, path = ctx.file("mp3")
        return {"file": fname, "duration": audio.write_mp3(path, y, OUT_RATE, name)}
    return jobs.submit(user_id, "voice_change", name, run, source=source, params={"voice_id": voice_id, "voice": voice["name"]})


def dub_draft(user_id: str, source: str, name: str, language: str, target: str, num_speakers: int) -> str:
    """Step one of dubbing: a timed transcript the user can translate or correct."""
    def run(ctx: jobs.Context):
        ctx.progress(0.02, "Reading audio")
        x = audio.decode(config.UPLOADS / source)
        ctx.progress(0.05, "Transcribing")
        r = stt.transcribe(x, language, True, num_speakers, progress=ctx.part(0.05, 0.7))
        if not r["segments"]:
            raise audio.AudioError("We couldn't hear any speech in that file.")
        segs, base = r["segments"], target.split("-")[0]
        same = base == r["language"]
        whisper = base == "en" and not same  # hears the audio itself, so it beats translating the transcript
        written = not same and not whisper and translate.supports(r["language"], base)
        ctx.progress(0.7, "Preparing" if same else "Translating")
        if written:
            lines = translate.translate([s["text"] for s in segs], r["language"], base, ctx.part(0.7, 0.98))
        for i, s in enumerate(segs):
            s["source"] = s["text"]
            if whisper:
                clip = x[int(max(0, s["start"] - 0.1) * stt.RATE):int((s["end"] + 0.1) * stt.RATE)]
                s["text"] = stt._decode(stt._whisper(r["language"], "translate"), clip, True).text.strip()
            elif written:
                s["text"] = lines[i]
            elif not same:
                s["text"] = ""  # no translation available: the user writes it
            if not written:
                ctx.progress(0.7 + 0.28 * (i + 1) / len(segs))
        return {"duration": len(x) / stt.RATE, "result": {
            "language": r["language"], "target": target, "speakers": r["speakers"], "segments": segs, "translated": same or whisper or written,
            "video": audio.has_video(config.UPLOADS / source)}}
    return jobs.submit(user_id, "dub_draft", name, run, source=source, params={"target": target})


def dub_render(user_id: str, draft: dict, segs: list[dict], speaker_voices: list[str], keep_background: bool) -> str:
    """Step two: speak the translation, put it back over the original background, and rebuild the video."""
    cast = [voices.resolve(user_id, v) for v in speaker_voices]
    info, source = draft["result"], draft["source"]

    def run(ctx: jobs.Context):
        ctx.progress(0.02, "Reading audio")
        src = config.UPLOADS / source
        bed = None
        if keep_background:
            ctx.progress(0.05, "Separating the background")
            _, bed = enhance.split_voice(audio.decode(src, OUT_RATE, 2), ctx.part(0.05, 0.4))
        ctx.progress(0.4, "Speaking")
        y = _render_timed(segs, lambda s: cast[s["speaker"]], draft["duration"], info["target"], ctx.part(0.4, 0.9))
        if bed is not None:
            n = max(len(y), bed.shape[1])
            y = np.pad(y, (0, n - len(y))) + np.pad(bed, ((0, 0), (0, n - bed.shape[1])))
        ctx.progress(0.92, "Saving")
        fname, path = ctx.file("mp3")
        dur = audio.write_mp3(path, y, OUT_RATE, draft["title"])
        if info["video"]:
            fname, video = ctx.file("mp4")
            audio.mux_video(src, path, video)
            path.unlink()
        return {"file": fname, "duration": dur}
    return jobs.submit(user_id, "dub", draft["title"], run, source=source, params={"target": info["target"]})


def clone(user_id: str, name: str, description: str, uploads: list[str], clean: bool) -> dict:
    """Keep up to 15 s of clean speech from the samples as the voice's reference."""
    pieces, got = [], 0.0
    for f in uploads:
        x = audio.decode(config.UPLOADS / f, 24000)
        x16 = audio.resample(x, 24000, 16000)
        if clean:
            y, sr = enhance.denoise(x16)
            x = audio.resample(y, sr, 24000)
        for a, b in stt.speech_regions(x16):
            pieces.append(x[int(max(0, a - 0.05) * 24000):int(min(b + 0.1, a + 15 - got) * 24000)])
            got += len(pieces[-1]) / 24000
            if got >= 14.9:
                break
        if got >= 14.9:
            break
    if got < 5:
        raise audio.AudioError(f"We found only {got:.0f} seconds of speech. Add a recording with at least 5 seconds; 10 to 15 works best.")
    x = _level(np.concatenate(pieces))
    sample = f"clone_{db.new_id()}.wav"
    import wave
    with wave.open(str(config.UPLOADS / sample), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return voices.create(user_id, name, "cloned", description, {"sample": sample, "seconds": round(got, 1), "consent_at": time.time()})


@once
def _preview_locks():
    from collections import defaultdict
    import threading
    return defaultdict(threading.Lock)


def preview(voice: dict, lang: str | None = None):
    lang = lang if lang in voice["languages"] else voice["languages"][0]
    path = config.PREVIEWS / (f"{voice['id']}.mp3" if lang == voice["languages"][0] else f"{voice['id']}.{lang}.mp3")
    with _preview_locks()[path.name]:
        if not path.exists():
            x, sr = tts.speak(voice, voices.SAMPLES[lang], lang)
            tmp = path.with_suffix(".tmp.mp3")
            audio.write_mp3(tmp, _level(x), sr, voice["name"])
            tmp.rename(path)
    return path


def blend_preview(mix: dict, lang: str) -> bytes:
    """Hear a voice blend before saving it."""
    import tempfile
    from pathlib import Path
    x, sr = tts.speak({"engine": "kokoro", "mix": mix, "languages": [lang]}, voices.SAMPLES[lang], lang)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "a.mp3"
        audio.write_mp3(p, _level(x), sr)
        return p.read_bytes()
