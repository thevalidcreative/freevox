"""Uses a running Freevox the way a person would, microphone included.

python tests/smoke.py app http://localhost:8000
python tests/smoke.py site https://freevox.thevalidcreative.com chromium|firefox|webkit
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

SAID = "Good morning. Tomorrow we will talk about gardening and the weather in spring."


def until(check, seconds: int) -> None:  # page.wait_for_function is blocked by the pages' security policy
    end = time.time() + seconds
    while not check():
        assert time.time() < end, "timed out"
        time.sleep(0.3)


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
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM"), args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", f"--use-file-for-fake-audio-capture={voice}",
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
        until(lambda: page.locator("audio").first.evaluate("a => a.currentTime") > 0.3, 60)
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
        assert "gardening" in heard.lower() and "Speaker 2" not in heard, heard
        print("ok  microphone recording transcribed:", " ".join(heard.split()), flush=True)

        page.get_by_role("link", name="Voices", exact=True).click()
        button("Clone a voice").click()
        box = page.get_by_role("dialog")
        box.get_by_role("button", name="Record", exact=True).click()
        page.wait_for_timeout(13_000)
        box.get_by_role("button", name="Stop (").click()
        box.get_by_label("Name").fill("Smoke clone")
        box.get_by_label("This is my voice").check()
        box.get_by_role("button", name="Create voice").click()
        page.locator(".name", has_text="Smoke clone").wait_for()
        mine = next(v for v in c.get("/api/voices").json() if v["name"] == "Smoke clone")
        r = httpx.post(f"{url}/v1/text-to-speech/{mine['id']}", headers={"xi-api-key": key}, json={"text": SAID}, timeout=180)
        assert r.status_code == 200 and len(r.content) > 10_000, r.text
        print("ok  voice cloned from the microphone speaks", flush=True)

        video = voice.with_name("clip.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-i", str(voice), "-pix_fmt", "yuv420p", "-shortest", str(video)], check=True)
        page.get_by_role("link", name="Dubbing", exact=True).click()
        page.get_by_label("Dub into").select_option("es")
        page.locator("input[type=file]").set_input_files(video)
        button("Start dub").click()
        button("Create dub").click()
        page.locator("video").wait_for()
        until(lambda: page.locator("video").evaluate("v => v.videoWidth") == 320, 60)
        print("ok  video dubbed into Spanish", flush=True)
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
        until(lambda: page.locator("#result").is_visible() or page.locator("#status.bad").count(), 400)
        status = page.inner_text("#status")
        print(browser, f"{time.time() - t:.0f}s", status, flush=True)
        assert status.startswith("Ready"), status
        b.close()


if __name__ == "__main__":
    {"app": app, "site": site}[sys.argv[1]](*sys.argv[2:])
