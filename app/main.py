"""HTTP layer: the browser API under /api, an ElevenLabs-style API under /v1, and the web app itself."""
import asyncio
import json
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import audio, auth, config, db, jobs, models, studio, text, voices
from .engines import stt

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_):
    db.init()
    yield


app = FastAPI(title="Freevox", description="Free, self-hosted voice platform. Send your key in the `xi-api-key` header.", lifespan=lifespan)
Account = Annotated[dict, Depends(auth.session_user)]
User = Annotated[dict, Depends(auth.any_user)]


@app.middleware("http")
async def security(request: Request, call_next):
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > config.MAX_UPLOAD_MB * 1_000_000 + 1_000_000:
        return JSONResponse({"detail": f"Files can be at most {config.MAX_UPLOAD_MB} MB."}, 413)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/docs", "/openapi")):
        r.headers["Content-Security-Policy"] = ("default-src 'self'; media-src 'self' blob:; img-src 'self' data:; "
                                                "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    return r


@app.exception_handler(audio.AudioError)
async def audio_error(_, e):
    return JSONResponse({"detail": str(e)}, 400)


# ---------- helpers ----------

async def save_upload(f: UploadFile) -> str:
    """Stored under a random name. The extension is only a hint and is never trusted."""
    ext = re.sub(r"[^a-z0-9]", "", Path(f.filename or "").suffix.lower())[:5] or "bin"
    name = f"{db.new_id()}.{ext}"
    path, size = config.UPLOADS / name, 0
    try:
        with open(path, "wb") as out:
            while block := await f.read(1 << 20):
                size += len(block)
                if size > config.MAX_UPLOAD_MB * 1_000_000:
                    raise HTTPException(413, f"Files can be at most {config.MAX_UPLOAD_MB} MB.")
                out.write(block)
        if not size:
            raise HTTPException(400, "That file is empty.")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return name


async def start_with_upload(f: UploadFile, start) -> str:
    name = await save_upload(f)
    try:
        return start(name, Path(f.filename or "Recording").stem or "Recording")
    except BaseException:
        (config.UPLOADS / name).unlink(missing_ok=True)
        raise


def check_text(t: str, limit: int | None = None) -> str:
    limit = limit or config.MAX_CHARS
    if len(t) > limit:
        raise HTTPException(400, f"Text can be at most {limit:,} characters at a time. This is {len(t):,}.")
    if not any(k == "say" for k, _ in text.chunks(t)):
        raise HTTPException(400, "Enter some text to speak.")
    return t


def check_lang(lang: str | None) -> str | None:
    if lang and lang not in voices.LANGUAGES:
        raise HTTPException(400, f"Unknown language: {lang}")
    return lang or None


def view(g: dict, full: bool = False) -> dict:
    out = {k: g[k] for k in ("id", "kind", "title", "status", "progress", "step", "error", "duration", "params", "created_at")}
    out["media"] = None if not g["file"] or g["status"] not in ("running", "done") else ("video" if g["file"].endswith("mp4") else "audio")
    if full:
        out["result"] = g["result"]
    else:
        out["params"] = {k: v for k, v in g["params"].items() if k != "text"}
    return out


async def follow(gid: str, path: Path):
    """Yield a file's bytes while it is still being written."""
    pos = 0
    while True:
        status = (await run_in_threadpool(db.one, "SELECT status FROM generations WHERE id=?", gid) or {}).get("status")
        if path.exists():
            with open(path, "rb") as f:
                f.seek(pos)
                while block := f.read(1 << 16):
                    pos += len(block)
                    yield block
        if status not in ("queued", "running"):
            return
        await asyncio.sleep(0.1)


async def finish(user_id: str, gid: str) -> dict:
    """Wait for a job, for API callers that want the result in the response."""
    if fut := jobs.wait(gid):
        await asyncio.wrap_future(fut)
    g = jobs.get(user_id, gid)
    if g["status"] != "done":
        raise HTTPException(422 if g["error"] else 409, g["error"] or "Cancelled.")
    return g


# ---------- accounts ----------

class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


@app.post("/api/auth/signup")
def signup(b: Credentials, request: Request, response: Response):
    return auth.signup(b.email, b.password, request, response)


@app.post("/api/auth/login")
def login(b: Credentials, request: Request, response: Response):
    return auth.login(b.email, b.password, request, response)


@app.post("/api/auth/verify")
def verify_email(request: Request, token: Annotated[str, Body(embed=True, max_length=200)]):
    auth.verify_email(token, request)
    return {"ok": True}


@app.post("/api/auth/forgot")
def forgot(request: Request, email: Annotated[str, Body(embed=True, max_length=254)]):
    auth.forgot_password(email, request)
    return {"ok": True}


class Reset(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=200)


@app.post("/api/auth/reset")
def reset(b: Reset, request: Request):
    auth.reset_password(b.token, b.password, request)
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    auth.logout(request, response)
    return {"ok": True}


@app.get("/api/config")
def public_config():
    return {"languages": voices.LANGUAGES, "max_chars": config.MAX_CHARS, "max_upload_mb": config.MAX_UPLOAD_MB,
            "max_audio_minutes": config.MAX_AUDIO_MINUTES, "signup": config.ALLOW_SIGNUP, "email": config.EMAIL_ON, "models_missing": [m[4] for m in models.missing()],
            "models": [{"purpose": p, "license": l} for p, l in dict.fromkeys((m[4], m[5]) for m in models.MANIFEST)]}


@app.get("/api/me")
def me(u: Account):
    return u


@app.get("/api/keys")
def keys(u: Account):
    return db.all("SELECT id, name, hint, created_at, last_used FROM api_keys WHERE user_id=? ORDER BY created_at DESC", u["id"])


@app.post("/api/keys")
def new_key(u: Account, name: Annotated[str, Body(embed=True, max_length=60)] = ""):
    return auth.create_key(u["id"], name)


@app.delete("/api/keys/{kid}")
def delete_key(kid: str, u: Account):
    if not db.run("DELETE FROM api_keys WHERE id=? AND user_id=?", kid, u["id"]):
        raise HTTPException(404, "That key doesn't exist.")
    return {"ok": True}


# ---------- voices ----------

class Blend(BaseModel):
    mix: dict[str, float]
    language: str = "en"
    name: str = Field("", max_length=60)
    description: str = Field("", max_length=300)


def _blend_lang(lang: str) -> str:
    if lang not in voices.LANGUAGES or lang in ("zh", "ko"):
        raise HTTPException(400, "Blended voices can't speak that language.")
    return lang


@app.get("/api/voices")
def list_voices(u: User):
    return [voices.public(v) for v in voices.for_user(u["id"])]


@app.get("/api/voices/{vid}/preview")
def voice_preview(vid: str, u: User, language: str | None = None):
    return FileResponse(studio.preview(voices.resolve(u["id"], vid), language), media_type="audio/mpeg")


@app.post("/api/voices/blend/preview")
def blend_preview(b: Blend, u: User):
    return Response(studio.blend_preview(voices.clean_mix(b.mix), _blend_lang(b.language)), media_type="audio/mpeg")


@app.post("/api/voices/blend")
def blend(b: Blend, u: User):
    return voices.public(voices.create(u["id"], b.name, "designed", b.description, {"mix": voices.clean_mix(b.mix), "languages": [_blend_lang(b.language)]}))


@app.post("/api/voices/clone")
async def clone(u: User, files: list[UploadFile] = File(), name: str = Form(max_length=60), description: str = Form("", max_length=300),
                consent: bool = Form(False), remove_background_noise: bool = Form(False)):
    if not consent:
        raise HTTPException(400, "Confirm that this is your voice, or that the speaker gave you permission.")
    if not name.strip():
        raise HTTPException(400, "Give the voice a name.")
    saved: list[str] = []
    try:
        for f in files[:5]:
            saved.append(await save_upload(f))
        return voices.public(await run_in_threadpool(studio.clone, u["id"], name, description, saved, remove_background_noise))
    finally:
        for s in saved:  # only the trimmed reference is kept
            (config.UPLOADS / s).unlink(missing_ok=True)


@app.delete("/api/voices/{vid}")
def delete_voice(vid: str, u: User):
    voices.delete(u["id"], vid)
    return {"ok": True}


# ---------- features ----------

class Speech(BaseModel):
    voice_id: str
    text: str
    language: str | None = None
    speed: float = Field(1.0, ge=0.5, le=2.0)


@app.post("/api/speech")
def speech(b: Speech, u: User):
    return {"id": studio.speech(u["id"], b.voice_id, check_text(b.text), check_lang(b.language), b.speed)}


@app.post("/api/transcripts")
async def transcripts(u: User, file: UploadFile, language: str = Form("", pattern=r"^([a-z]{2,3})?$"), speakers: bool = Form(True), num_speakers: int = Form(0, ge=0, le=20)):
    return {"id": await start_with_upload(file, lambda s, n: studio.transcription(u["id"], s, n, language, speakers, num_speakers))}


@app.post("/api/isolations")
async def isolations(u: User, file: UploadFile, mode: Literal["noise", "music"] = Form("noise")):
    return {"id": await start_with_upload(file, lambda s, n: studio.isolation(u["id"], s, n, mode))}


@app.post("/api/voice-changes")
async def voice_changes(u: User, file: UploadFile, voice_id: str = Form()):
    return {"id": await start_with_upload(file, lambda s, n: studio.voice_change(u["id"], voice_id, s, n))}


@app.post("/api/dubs")
async def dubs(u: User, file: UploadFile, target: str = Form(), language: str = Form("", pattern=r"^([a-z]{2,3})?$"), num_speakers: int = Form(0, ge=0, le=20)):
    check_lang(target)
    return {"id": await start_with_upload(file, lambda s, n: studio.dub_draft(u["id"], s, n, language, target, num_speakers))}


class Segment(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    speaker: int = Field(0, ge=0, le=50)
    text: str = Field(max_length=2000)


class DubRender(BaseModel):
    segments: list[Segment] = Field(max_length=5000)
    voices: list[str] = Field(min_length=1, max_length=51)
    keep_background: bool = True


@app.post("/api/dubs/{gid}/render")
def dub_render(gid: str, b: DubRender, u: User):
    d = jobs.get(u["id"], gid)
    if d["kind"] != "dub_draft" or d["status"] != "done":
        raise HTTPException(400, "That dub isn't ready to render.")
    segs = sorted((s.model_dump() for s in b.segments if s.text.strip()), key=lambda s: s["start"])
    if not segs:
        raise HTTPException(400, "Add the translated text first.")
    if any(s["speaker"] >= len(b.voices) or s["start"] > d["duration"] for s in segs):
        raise HTTPException(400, "Every speaker needs a voice, and every line must start within the recording.")
    for v in b.voices:
        voice = voices.resolve(u["id"], v)
        if d["result"]["target"] not in voice["languages"] and not (d["result"]["target"].startswith("en") and any(l.startswith("en") for l in voice["languages"])):
            raise HTTPException(400, f"{voice['name']} doesn't speak {voices.LANGUAGES[d['result']['target']]}.")
    db.update("generations", gid, result=d["result"] | {"segments": [s | {"source": o} for s, o in zip(segs, _sources(d, segs))]})
    return {"id": studio.dub_render(u["id"], d, segs, b.voices, b.keep_background)}


def _sources(d: dict, segs: list[dict]) -> list[str]:
    by_start = {s["start"]: s.get("source", "") for s in d["result"]["segments"]}
    return [by_start.get(s["start"], "") for s in segs]


# ---------- studio projects ----------

class Block(BaseModel):
    voice_id: str
    text: str = Field(max_length=20_000)
    speaker: str = Field("", max_length=40)
    language: str | None = None
    speed: float = Field(1.0, ge=0.5, le=2.0)


class Project(BaseModel):
    title: str = Field("Untitled project", max_length=120)
    blocks: list[Block] = Field(default_factory=list, max_length=500)
    gap: float = Field(0.4, ge=0, le=5)


def _project(u: dict, pid: str) -> dict:
    p = db.one("SELECT * FROM projects WHERE id=? AND user_id=?", pid, u["id"])
    if not p:
        raise HTTPException(404, "That project doesn't exist.")
    return p


@app.get("/api/projects")
def projects(u: User):
    return [{"id": p["id"], "title": p["title"], "updated_at": p["updated_at"], "blocks": len(p["data"]["blocks"])}
            for p in db.all("SELECT * FROM projects WHERE user_id=? ORDER BY updated_at DESC", u["id"])]


@app.post("/api/projects")
def new_project(b: Project, u: User):
    pid = db.new_id()
    db.insert("projects", id=pid, user_id=u["id"], title=b.title.strip() or "Untitled project", data=b.model_dump(exclude={"title"}), updated_at=time.time())
    return {"id": pid}


@app.get("/api/projects/{pid}")
def project(pid: str, u: User):
    p = _project(u, pid)
    return {"id": pid, "title": p["title"], **p["data"]}


@app.put("/api/projects/{pid}")
def save_project(pid: str, b: Project, u: User):
    _project(u, pid)
    db.update("projects", pid, title=b.title.strip() or "Untitled project", data=b.model_dump(exclude={"title"}), updated_at=time.time())
    return {"ok": True}


@app.delete("/api/projects/{pid}")
def delete_project(pid: str, u: User):
    _project(u, pid)
    db.run("DELETE FROM projects WHERE id=?", pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/render")
def render_project(pid: str, u: User):
    p = _project(u, pid)
    check_text("\n\n".join(b["text"] for b in p["data"]["blocks"]), config.MAX_CHARS * 10)
    return {"id": studio.project(u["id"], p["title"], p["data"]["blocks"], p["data"]["gap"])}


@app.post("/api/script")
def parse_script(u: User, script: Annotated[str, Body(embed=True, max_length=200_000)]):
    return text.parse_script(script)


# ---------- history ----------

@app.get("/api/generations")
def generations(u: User, kind: str | None = None, before: float | None = None, limit: int = Query(30, ge=1, le=100)):
    rows = db.all("SELECT * FROM generations WHERE user_id=? AND (? IS NULL OR kind=?) AND created_at < ? ORDER BY created_at DESC LIMIT ?",
                  u["id"], kind, kind, before or time.time() + 1, limit)
    return [view(g) for g in rows]


@app.get("/api/generations/{gid}")
def generation(gid: str, u: User):
    return view(jobs.get(u["id"], gid), full=True)


@app.post("/api/generations/{gid}/cancel")
def cancel(gid: str, u: User):
    jobs.get(u["id"], gid)
    jobs.cancel(gid)
    return {"ok": True}


@app.delete("/api/generations/{gid}")
def delete_generation(gid: str, u: User):
    jobs.delete(u["id"], gid)
    return {"ok": True}


def _filename(title: str, ext: str) -> str:
    return (re.sub(r"[^\w\- ]", "", title, flags=re.A).strip()[:50] or "freevox") + "." + ext


@app.get("/api/generations/{gid}/media")
async def media(gid: str, u: User, download: bool = False, format: str | None = None):
    g = await run_in_threadpool(jobs.get, u["id"], gid)
    if not g["file"] or g["status"] not in ("queued", "running", "done"):
        raise HTTPException(404, "There's no audio for this item.")
    path, ext = config.FILES / g["file"], g["file"].rsplit(".", 1)[1]
    if g["status"] != "done":
        return StreamingResponse(follow(gid, path), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
    if format == "wav":
        data = await run_in_threadpool(audio.convert, path, "wav")
        return Response(data, media_type="audio/wav", headers={"Content-Disposition": f'attachment; filename="{_filename(g["title"], "wav")}"'})
    return FileResponse(path, media_type=audio.FORMATS[ext], filename=_filename(g["title"], ext) if download else None)


@app.get("/api/generations/{gid}/transcript.{fmt}")
def transcript_file(gid: str, fmt: Literal["txt", "srt", "vtt", "json"], u: User):
    g = jobs.get(u["id"], gid)
    if not g["result"] or "segments" not in g["result"]:
        raise HTTPException(404, "There's no transcript for this item.")
    body = json.dumps(g["result"], ensure_ascii=False, indent=2) if fmt == "json" else stt.export(g["result"], fmt)
    return PlainTextResponse(body, headers={"Content-Disposition": f'attachment; filename="{_filename(g["title"], fmt)}"'})


# ---------- ElevenLabs-style API ----------

class VoiceSettings(BaseModel):
    speed: float = Field(1.0, ge=0.5, le=2.0)


class V1Speech(BaseModel):
    text: str
    model_id: str | None = None
    language_code: str | None = None
    voice_settings: VoiceSettings | None = None


def _v1_voice(v: dict) -> dict:
    return {"voice_id": v["id"], "name": v["name"], "category": {"library": "premade", "cloned": "cloned", "designed": "generated"}[v["kind"]],
            "description": v["description"], "labels": {"gender": v["gender"], "language": v["languages"][0]}, "preview_url": f"/api/voices/{v['id']}/preview"}


@app.get("/v1/voices", tags=["v1"])
def v1_voices(u: User):
    return {"voices": [_v1_voice(v) for v in voices.for_user(u["id"])]}


@app.get("/v2/voices", tags=["v1"])
def v2_voices(u: User, search: str = "", page_size: int = Query(10, ge=1, le=100), next_page_token: str = Query("0", pattern=r"^\d{1,6}$")):
    """What ElevenLabs' newer libraries call to search voices."""
    found = [v for v in voices.for_user(u["id"]) if search.lower() in f"{v['name']} {v['description']} {v['gender']}".lower()]
    start = int(next_page_token)
    end = start + page_size
    return {"voices": [_v1_voice(v) for v in found[start:end]], "has_more": end < len(found), "total_count": len(found),
            "next_page_token": str(end) if end < len(found) else None}


@app.get("/v1/voices/{vid}", tags=["v1"])
def v1_voice(vid: str, u: User):
    return _v1_voice(voices.resolve(u["id"], vid))


@app.delete("/v1/voices/{vid}", tags=["v1"])
def v1_delete_voice(vid: str, u: User):
    voices.delete(u["id"], vid)
    return {"status": "ok"}


@app.post("/v1/voices/add", tags=["v1"])
async def v1_add_voice(u: User, files: list[UploadFile] = File(), name: str = Form(max_length=60), description: str = Form("", max_length=300),
                       consent: bool = Form(False, description="Must be true: you own this voice or have permission to clone it."),
                       remove_background_noise: bool = Form(False)):
    v = await clone(u, files, name, description, consent, remove_background_noise)
    return {"voice_id": v["id"], "requires_verification": False}


@app.get("/v1/models", tags=["v1"])
def v1_models(u: User):
    langs = [{"language_id": k, "name": v} for k, v in voices.LANGUAGES.items()]
    return [{"model_id": "freevox", "name": "Freevox", "can_do_text_to_speech": True, "languages": langs}]


def _v1_start(u: dict, vid: str, b: V1Speech) -> str:
    return studio.speech(u["id"], vid, check_text(b.text), check_lang(b.language_code), b.voice_settings.speed if b.voice_settings else 1.0)


async def _v1_audio(g: dict, fmt: str) -> Response:
    path = config.FILES / g["file"]
    if fmt == "mp3_44100_128" and path.suffix == ".mp3":
        return FileResponse(path, media_type="audio/mpeg")
    return Response(await run_in_threadpool(audio.convert, path, fmt), media_type=audio.FORMATS[fmt.split("_")[0]])


def _check_format(fmt: str) -> str:
    if not re.fullmatch(r"(mp3|pcm|wav)_(8000|16000|22050|24000|32000|44100|48000)(_\d+)?", fmt):
        raise HTTPException(400, f"Unknown output_format: {fmt}")
    return fmt


@app.post("/v1/text-to-speech/{vid}", tags=["v1"])
async def v1_tts(vid: str, b: V1Speech, u: User, output_format: str = "mp3_44100_128"):
    _check_format(output_format)
    return await _v1_audio(await finish(u["id"], await run_in_threadpool(_v1_start, u, vid, b)), output_format)


@app.post("/v1/text-to-speech/{vid}/stream", tags=["v1"])
async def v1_tts_stream(vid: str, b: V1Speech, u: User):
    """Streams MP3 while it is being generated."""
    gid = await run_in_threadpool(_v1_start, u, vid, b)
    return StreamingResponse(follow(gid, config.FILES / f"{gid}.mp3"), media_type="audio/mpeg")


@app.post("/v1/speech-to-text", tags=["v1"])
async def v1_stt(u: User, file: UploadFile, model_id: str = Form(""), language_code: str = Form("", pattern=r"^([a-z]{2,3})?$"), diarize: bool = Form(False), num_speakers: int = Form(0, ge=0, le=20)):
    gid = await start_with_upload(file, lambda s, n: studio.transcription(u["id"], s, n, language_code, diarize, num_speakers))
    r = (await finish(u["id"], gid))["result"]
    return {"language_code": r["language"], "text": r["text"],
            "words": [{"text": w["text"], "start": w["start"], "end": w["end"], "type": "word", "speaker_id": f"speaker_{w['speaker']}"} for w in r["words"]]}


@app.post("/v1/speech-to-speech/{vid}/stream", tags=["v1"])
@app.post("/v1/voice-changer/{vid}/stream", tags=["v1"])
@app.post("/v1/voice-changer/{vid}", tags=["v1"])
@app.post("/v1/speech-to-speech/{vid}", tags=["v1"])
async def v1_sts(vid: str, u: User, audio: UploadFile, output_format: str = "mp3_44100_128"):
    _check_format(output_format)
    gid = await start_with_upload(audio, lambda s, n: studio.voice_change(u["id"], vid, s, n))
    return await _v1_audio(await finish(u["id"], gid), output_format)


@app.post("/v1/audio-isolation/stream", tags=["v1"])
@app.post("/v1/audio-isolation", tags=["v1"])
async def v1_isolation(u: User, audio: UploadFile):
    gid = await start_with_upload(audio, lambda s, n: studio.isolation(u["id"], s, n, "noise"))
    return await _v1_audio(await finish(u["id"], gid), "mp3_44100_128")


@app.get("/healthz")
def healthz():
    return {"ok": True, "models_ready": not models.missing()}


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/{path:path}", include_in_schema=False)
def web(path: str):
    if path.startswith(("api/", "v1/", "v2/")):
        raise HTTPException(404, "Not found")
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
