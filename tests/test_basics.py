"""Fast checks that need no models."""
import subprocess

import pytest

from app import audio, auth, config, db, jobs, text
from app.engines import stt


def test_chunks_keep_all_words_and_limits():
    t = "First one. " + "This is a sentence with several words, and a comma. " * 30 + "\n\nNew paragraph<break time=\"1.5s\" /> end"
    c = text.chunks(t)
    assert c[0] == ("say", "First one.")
    assert all(len(v) <= text.MAX_CHUNK for k, v in c if k == "say")
    assert " ".join(v for k, v in c if k == "say").split() == t.replace('<break time="1.5s" />', "").split()
    assert ("pause", 0.5) in c and ("pause", 1.5) in c


@pytest.mark.parametrize("t", ["", "   ", "...", '<break time="2s"/>'])
def test_chunks_nothing_to_say(t):
    assert not any(k == "say" for k, _ in text.chunks(t))


def test_chunks_unbroken_and_chinese():
    assert "".join(v for _, v in text.chunks("a" * 1000)) == "a" * 1000
    assert len(text.chunks("你好。今天天气很好。" * 60)) > 2
    assert text.chunks("It costs 3.50 today.") == [("say", "It costs 3.50 today.")]


def test_script_parsing():
    assert text.parse_script("ANA: Hi there\nmore\n\nBen: Hello") == [{"speaker": "ANA", "text": "Hi there\nmore"}, {"speaker": "Ben", "text": "Hello"}]


def test_subtitles():
    r = {"speakers": 2, "segments": [{"start": 0.5, "end": 3661.25, "speaker": 1, "text": "Hi"}]}
    assert "00:00:00,500 --> 01:01:01,250\nSpeaker 2: Hi" in stt.export(r, "srt")
    assert stt.export(r, "vtt").startswith("WEBVTT\n\n00:00:00.500")


def test_accounts(app, ana):
    auth._attempts.clear()
    assert app.get("/api/me").status_code == 401
    assert app.post("/api/auth/signup", json={"email": "ANA@example.com", "password": "correct horse"}).status_code == 409
    assert app.post("/api/auth/signup", json={"email": "x@example.com", "password": "short"}).status_code == 400
    assert app.post("/api/auth/login", json={"email": "ana@example.com", "password": "wrong"}).status_code == 401
    assert ana.get("/api/me").json()["email"] == "ana@example.com"
    assert "correct horse" not in str(db.all("SELECT * FROM users"))


def test_login_is_throttled(app):
    auth._attempts.clear()
    codes = [app.post("/api/auth/login", json={"email": "no@example.com", "password": "x"}).status_code for _ in range(12)]
    assert codes[0] == 401 and codes[-1] == 429
    auth._attempts.clear()


def test_api_keys(app, ana):
    k = ana.post("/api/keys", json={"name": "test"}).json()
    h = {"xi-api-key": k["key"]}
    assert app.get("/v1/voices", headers=h).status_code == 200
    assert app.get("/v1/voices", headers={"Authorization": f"Bearer {k['key']}"}).status_code == 200
    assert app.get("/api/keys", headers=h).status_code == 401  # a key can't manage keys
    assert k["key"] not in str(db.all("SELECT * FROM api_keys"))
    assert ana.delete(f"/api/keys/{k['id']}").status_code == 200
    assert app.get("/v1/voices", headers=h).status_code == 401


def test_users_cannot_reach_each_other(ana, ben):
    pid = ana.post("/api/projects", json={"title": "Secret", "blocks": []}).json()["id"]
    gid = jobs.submit(ana.get("/api/me").json()["id"], "tts", "private", lambda ctx: {})
    jobs.wait(gid) and jobs.wait(gid).result(5)
    for r in (ben.get(f"/api/projects/{pid}"), ben.put(f"/api/projects/{pid}", json={}), ben.delete(f"/api/projects/{pid}"), ben.get(f"/api/generations/{gid}"),
              ben.get(f"/api/generations/{gid}/media"), ben.delete(f"/api/generations/{gid}"), ben.post(f"/api/generations/{gid}/cancel")):
        assert r.status_code == 404
    assert gid not in str(ben.get("/api/generations").json())


def test_job_limit_and_cancel(ben):
    import threading
    uid, go = ben.get("/api/me").json()["id"], threading.Event()

    def fn(ctx):
        go.wait(5)
        ctx.progress(0.5, "x")
    ids = [jobs.submit(uid, "tts", "t", fn) for _ in range(config.MAX_ACTIVE_JOBS)]
    futs = [jobs.wait(i) for i in ids]
    assert ben.post("/api/speech", json={"voice_id": "af_heart", "text": "hi"}).status_code == 429
    for i in ids:
        ben.post(f"/api/generations/{i}/cancel")
    go.set()
    [f.result(10) for f in futs if f]
    assert {jobs.get(uid, i)["status"] for i in ids} == {"cancelled"}


def test_bad_input(ana):
    s = lambda **k: ana.post("/api/speech", json={"voice_id": "af_heart", "text": "hi"} | k)  # noqa: E731
    assert s(text=" ").status_code == 400
    assert s(text="a" * (config.MAX_CHARS + 1)).status_code == 400
    assert s(voice_id="nope").status_code == 404
    assert s(language="xx").status_code == 400
    assert s(speed=9).status_code == 422
    assert ana.post("/api/voices/clone", data={"name": "x"}, files={"files": ("a.wav", b"x")}).status_code == 400
    assert ana.post("/api/voices/blend", json={"name": "x", "mix": {"af_heart": 1}}).status_code == 400
    assert ana.get("/api/nope").status_code == 404
    assert ana.get("/static/../main.py").status_code == 404 or "FastAPI" not in ana.get("/static/../main.py").text


def test_playlist_upload_cannot_read_other_files(tmp_path):
    secret = tmp_path / "secret.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", str(secret)], check=True)
    assert len(audio.decode(secret)) == 16000
    for name, body in (("a.m3u8", f"#EXTM3U\n#EXTINF:1,\n{secret}\n#EXT-X-ENDLIST\n"), ("b.txt", f"ffconcat version 1.0\nfile '{secret}'\n")):
        (tmp_path / name).write_text(body)
        with pytest.raises(audio.AudioError):
            audio.decode(tmp_path / name)


def test_restart_marks_unfinished_work(ana):
    uid = ana.get("/api/me").json()["id"]
    db.insert("generations", id="stuck", user_id=uid, kind="tts", title="t", status="running", created_at=1)
    db.init()
    assert jobs.get(uid, "stuck")["status"] == "error"
