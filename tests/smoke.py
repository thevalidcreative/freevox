"""Uses a running Freevox the way a person would, microphone included.

python tests/smoke.py app http://localhost:8000
python tests/smoke.py site https://freevox.thevalidcreative.com chromium|firefox|webkit
"""
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

SAID = "Good morning. Tomorrow we will talk about gardening and the weather in spring."


def app(url: str) -> None:
    for _ in range(900):
        try:
            if httpx.get(url + "/healthz").json()["models_ready"]:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    c = httpx.Client(base_url=url, timeout=180)
    who = {"email": f"smoke{int(time.time())}@example.com", "password": "correct horse"}
    c.post("/api/auth/signup", json=who).raise_for_status()
    key = c.post("/api/keys", json={"name": "smoke"}).json()["key"]
    r = httpx.post(url + "/v1/text-to-speech/af_heart?output_format=wav_44100", headers={"xi-api-key": key}, json={"text": SAID}, timeout=180)
    r.raise_for_status()
    voice = Path(tempfile.mkdtemp()) / "voice.wav"
    voice.write_bytes(r.content)
    print("ok  API speech", len(r.content), "bytes", flush=True)
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", f"--use-file-for-fake-audio-capture={voice}",
                                    "--autoplay-policy=no-user-gesture-required"])
        page = b.new_page()
        page.set_default_timeout(180_000)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        button = lambda n: page.get_by_role("button", name=n, exact=True)  # noqa: E731
        page.goto(url)
        button("I already have an account").click()
        page.get_by_label("Email").fill(who["email"])
        page.get_by_label("Password").fill(who["password"])
        button("Sign in").click()

        page.fill("textarea.big", SAID)
        button("Generate speech").click()
        page.wait_for_selector(".job a:has-text('MP3')")
        page.wait_for_function("document.querySelector('audio').currentTime > 0.3")
        print("ok  speech plays", flush=True)

        def finish(link: str, go: str) -> None:
            page.get_by_role("link", name=link, exact=True).click()
            page.get_by_role("heading", name=link, exact=True).wait_for()
            page.locator("input[type=file]").set_input_files(voice)
            button(go).click()
            page.wait_for_selector(".job a:has-text('MP3')")
            print("ok ", link, flush=True)
        finish("Voice changer", "Change voice")
        finish("Voice isolator", "Isolate voice")

        page.get_by_role("link", name="Transcribe", exact=True).click()
        button("Record").click()
        page.wait_for_timeout(8000)
        page.get_by_role("button", name="Stop (").click()
        button("Transcribe").click()
        page.wait_for_selector(".seg")
        heard = page.locator("main .card").inner_text()
        assert "gardening" in heard.lower(), heard
        print("ok  microphone recording transcribed:", " ".join(heard.split()), flush=True)
        assert not errors, errors
        b.close()


def site(url: str, browser: str) -> None:
    with sync_playwright() as p:
        b = getattr(p, browser).launch()
        page = b.new_page()
        page.on("console", lambda m: m.type == "error" and print("console:", m.text[:300]))
        page.goto(url)
        page.fill("#text", "Hello from Freevox. This is a short test.")
        t = time.time()
        page.click("#go")
        page.wait_for_function("!document.getElementById('result').hidden || document.querySelector('#status.bad')", timeout=400_000)
        status = page.inner_text("#status")
        print(browser, f"{time.time() - t:.0f}s", status, flush=True)
        assert status.startswith("Ready"), status
        b.close()


if __name__ == "__main__":
    {"app": app, "site": site}[sys.argv[1]](*sys.argv[2:])
