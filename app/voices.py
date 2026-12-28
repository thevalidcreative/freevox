"""The built-in voice library, plus each user's cloned and designed voices."""
import time

from fastapi import HTTPException

from . import config, db

LANGUAGES = {"en": "English (US)", "en-gb": "English (UK)", "es": "Spanish", "fr": "French", "hi": "Hindi", "it": "Italian",
             "pt": "Portuguese (Brazil)", "zh": "Mandarin Chinese", "ko": "Korean"}
SAMPLES = {
    "en": "Hello! Every voice here runs on open models, so you can create as much as you like.",
    "en-gb": "Hello! Every voice here runs on open models, so you can create as much as you like.",
    "es": "¡Hola! Todas estas voces usan modelos abiertos, así que puedes crear todo lo que quieras.",
    "fr": "Bonjour ! Toutes ces voix utilisent des modèles ouverts, vous pouvez donc créer autant que vous voulez.",
    "hi": "नमस्ते! ये सभी आवाज़ें खुले मॉडल पर चलती हैं, इसलिए आप जितना चाहें उतना बना सकते हैं।",
    "it": "Ciao! Tutte queste voci usano modelli aperti, quindi puoi creare tutto quello che vuoi.",
    "pt": "Olá! Todas estas vozes usam modelos abertos, então você pode criar o quanto quiser.",
    "zh": "你好！这里的声音都使用开放模型，你可以随意创作。",
    "ko": "안녕하세요! 여기 있는 모든 목소리는 공개 모델을 사용하므로 마음껏 만들 수 있습니다.",
}
_PREFIX = {"a": "en", "b": "en-gb", "e": "es", "f": "fr", "h": "hi", "i": "it", "p": "pt", "z": "zh"}
# Kokoro's Japanese voices are left out: without a Japanese pronunciation engine they are not intelligible.
_KOKORO = """af_heart af_bella af_nicole af_aoede af_kore af_sarah af_nova af_sky af_alloy af_jessica af_river
am_michael am_fenrir am_puck am_echo am_eric am_liam am_onyx am_adam am_santa
bf_emma bf_isabella bf_alice bf_lily bm_george bm_fable bm_lewis bm_daniel
ef_dora em_alex em_santa ff_siwis hf_alpha hf_beta hm_omega hm_psi if_sara im_nicola pf_dora pm_alex pm_santa
zf_xiaobei zf_xiaoni zf_xiaoxiao zf_xiaoyi zm_yunjian zm_yunxi zm_yunxia zm_yunyang""".split()


def _library() -> dict[str, dict]:
    out = {}
    for v in _KOKORO:
        name = v[3:].capitalize()
        if name in ("Dora", "Alex", "Santa") and v[0] != "a":
            name += {"e": " (ES)", "p": " (BR)"}[v[0]]
        out[v] = {"id": v, "name": name, "kind": "library", "engine": "kokoro", "model": "Studio", "mix": {v: 1.0},
                  "languages": [_PREFIX[v[0]]], "gender": "female" if v[1] == "f" else "male", "description": ""}
    for i in range(10):
        # The model ships 10 numbered styles, female first (confirmed by measuring their pitch).
        g, n = ("female", i + 1) if i < 5 else ("male", i - 4)
        vid = f"turbo_{g[0]}{n}"
        out[vid] = {"id": vid, "name": f"Turbo {g.capitalize()} {n}", "kind": "library", "engine": "supertonic", "model": "Turbo",
                    "sid": i, "languages": ["en", "es", "fr", "pt", "ko"], "gender": g, "description": "Fastest"}
    return out


LIBRARY = _library()


def _custom(row: dict) -> dict:
    d = row["data"]
    base = {"id": row["id"], "name": row["name"], "kind": row["kind"], "description": row["description"], "gender": d.get("gender", ""),
            "created_at": row["created_at"]}
    if row["kind"] == "cloned":
        return base | {"engine": "pocket", "model": "Clone", "sample": d["sample"], "languages": ["en"]}
    return base | {"engine": "kokoro", "model": "Studio", "mix": d["mix"], "languages": d["languages"]}


def for_user(user_id: str) -> list[dict]:
    mine = db.all("SELECT * FROM voices WHERE user_id=? ORDER BY created_at DESC", user_id)
    return [_custom(r) for r in mine] + list(LIBRARY.values())


def resolve(user_id: str, voice_id: str) -> dict:
    if v := LIBRARY.get(voice_id):
        return v
    row = db.one("SELECT * FROM voices WHERE id=? AND user_id=?", voice_id, user_id)
    if not row:
        raise HTTPException(404, "That voice doesn't exist.")
    return _custom(row)


def public(v: dict) -> dict:
    """What the browser and API may see: no file names."""
    return {k: v[k] for k in ("id", "name", "kind", "model", "languages", "gender", "description")} | (
        {"mix": v["mix"]} if v["kind"] == "designed" else {})


def clean_mix(mix: dict[str, float]) -> dict[str, float]:
    ok = {k: float(w) for k, w in mix.items() if k in LIBRARY and LIBRARY[k]["engine"] == "kokoro" and 0 < w <= 100}
    if not 2 <= len(ok) <= 4 or len(ok) != len(mix):
        raise HTTPException(400, "Blend two to four Studio voices.")
    if any(LIBRARY[k]["languages"] == ["zh"] for k in ok):
        raise HTTPException(400, "Mandarin voices can't be blended.")
    return ok


def create(user_id: str, name: str, kind: str, description: str, data: dict) -> dict:
    name = name.strip()[:60]
    if not name:
        raise HTTPException(400, "Give the voice a name.")
    vid = db.new_id()
    db.insert("voices", id=vid, user_id=user_id, name=name, kind=kind, description=description.strip()[:300], data=data, created_at=time.time())
    return resolve(user_id, vid)


def delete(user_id: str, voice_id: str) -> None:
    row = db.one("SELECT * FROM voices WHERE id=? AND user_id=?", voice_id, user_id)
    if not row:
        raise HTTPException(404, "That voice doesn't exist.")
    db.run("DELETE FROM voices WHERE id=?", voice_id)
    if f := row["data"].get("sample"):
        (config.UPLOADS / f).unlink(missing_ok=True)
    (config.PREVIEWS / f"{voice_id}.mp3").unlink(missing_ok=True)
