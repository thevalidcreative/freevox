"""ElevenLabs' official Python library, pointed at Freevox instead of their servers."""
import socket
import threading
import time

import pytest
import uvicorn

from app import main

pytestmark = pytest.mark.real_models
elevenlabs = pytest.importorskip("elevenlabs.client")
SAY = "The library sent this sentence to my own computer."


@pytest.fixture(scope="module")
def client(app, ana):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(main.app, port=port, log_level="warning", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    key = ana.post("/api/keys", json={"name": "sdk"}).json()["key"]
    yield elevenlabs.ElevenLabs(api_key=key, base_url=f"http://127.0.0.1:{port}", timeout=180)
    server.should_exit = True


def test_official_library(client):
    voices = client.voices.get_all().voices
    assert len(voices) >= 59 and client.voices.get(voices[0].voice_id).name == voices[0].name
    assert client.voices.search(search="heart").voices[0].name == "Heart"
    assert client.models.list()[0].model_id
    speech = b"".join(client.text_to_speech.convert("af_heart", text=SAY, model_id="eleven_multilingual_v2", output_format="mp3_44100_128"))
    assert len(b"".join(client.text_to_speech.stream("af_heart", text=SAY))) > 5000
    heard = client.speech_to_text.convert(model_id="scribe_v1", file=("a.mp3", speech), diarize=True)
    assert "my own computer" in heard.text.lower() and heard.words[0].start is not None
    changed = b"".join(client.speech_to_speech.convert("am_michael", audio=("a.mp3", speech)))
    clean = b"".join(client.audio_isolation.convert(audio=("a.mp3", speech)))
    for x in (changed, clean):
        assert "my own computer" in client.speech_to_text.convert(model_id="scribe_v1", file=("b.mp3", x)).text.lower()
