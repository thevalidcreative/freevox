<p align="center"><a href="https://freevox.thevalidcreative.com"><img src="docs/banner.png" alt="Freevox: Every voice. No meter running." width="820"></a></p>

<p align="center">
  <a href="https://github.com/thevalidcreative/freevox/actions/workflows/ci.yml"><img src="https://github.com/thevalidcreative/freevox/actions/workflows/ci.yml/badge.svg" alt="Checks"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-GPL--3.0-17362f" alt="Licence: GPL-3.0"></a>
</p>

# Freevox

A free, self-hosted voice platform in the style of ElevenLabs. It uses open models that run on your own computer's processor, so there are no per-character fees, no credits and no paid API behind it.

**[Try the voices in your browser](https://freevox.thevalidcreative.com)**. That page covers English speech; everything below comes with the full platform.

| Text to speech | Dubbing |
|---|---|
| ![Text to speech page](docs/speech.png) | ![Dubbing page with translated lines](docs/dubbing.png) |

## Start it

You need Python 3.11 or newer and ffmpeg, about 5 GB of free disk space and 8 GB of memory. No graphics card is needed.

On Mac or Linux:

```bash
./run.sh
```

On Windows:

```bat
run.bat
```

Or with Docker:

```bash
docker compose up --build
```

Open http://localhost:8000 and create an account. The first start downloads about 2.5 GB of models.

## What it does

| Feature | Notes |
|---|---|
| Text to speech | 59 voices in English (US, UK), Spanish, French, Hindi, Italian, Portuguese, Mandarin and Korean. Playback starts while the rest is generated. |
| Voice cloning | From 5 to 15 seconds of speech. Cloned voices speak English. |
| Voice design | Blend library voices into a new one. |
| Studio | Scripts with a voice for each part. Paste `NAME: line` scripts. |
| Transcription | Speaker labels, automatic language detection, TXT, SRT, VTT and JSON. |
| Dubbing | Video or audio. Drafts the translation into any of the nine voice languages for you to check and edit. |
| Voice changer | Keeps words and timing. It re-speaks the recording, so the original emotion is not carried over. |
| Voice isolator | Removes noise, or separates a voice from music. |
| API | `/v1` routes follow the ElevenLabs format. Reference at `/docs`. |

## Use the API

Create a key on the API page.

```bash
curl -X POST http://localhost:8000/v1/text-to-speech/af_heart \
  -H "xi-api-key: YOUR_KEY" -H "Content-Type: application/json" \
  -d '{"text": "Hello from Freevox"}' --output hello.mp3
```

`/v1/voices/add` needs one extra form field that ElevenLabs does not have: `consent=true`.

## Settings

Environment variables, all optional:

| Name | Default | Meaning |
|---|---|---|
| `FREEVOX_DATA`, `FREEVOX_MODELS` | `./data`, `./models` | Where files are kept. Back up the data folder. |
| `FREEVOX_THREADS` | all cores, up to 8 | Processor threads for each model call |
| `FREEVOX_PARALLEL` | 1 | Model calls at the same time. Raise on large servers and lower the threads to match. |
| `FREEVOX_MAX_CHARS` | 20000 | Longest text in one request |
| `FREEVOX_MAX_UPLOAD_MB`, `FREEVOX_MAX_AUDIO_MINUTES` | 200, 60 | Upload limits |
| `FREEVOX_MAX_ACTIVE_JOBS` | 5 | Jobs each user can have running |
| `FREEVOX_ALLOW_SIGNUP` | true | Set to false once your accounts exist |
| `FREEVOX_SECURE_COOKIES` | false | Set to true when served over HTTPS |
| `FREEVOX_SMTP_HOST` and the other email settings | empty | See "Email" below |

Put them in a file called `.env` next to `run.sh`; both ways of starting read it. `.env.example` is a template.

## Email

Without email settings, anyone who can reach the server can sign up straight away, which suits a private machine. The server's owner can reset a forgotten password:

```bash
./run.sh reset-password someone@example.com
```

On Windows, use `run.bat reset-password someone@example.com`.

With Docker, use `docker compose exec freevox python -m app.admin reset-password someone@example.com`.

To confirm new accounts by email and let people reset their own passwords, copy `.env.example` to `.env` and fill in the email part. Any mail provider that offers SMTP works. Accounts that existed before you turned email on keep working.

## Putting it online

Run it behind a reverse proxy that adds HTTPS (Caddy, nginx or a Cloudflare Tunnel) and set `FREEVOX_SECURE_COOKIES=true`. Browsers allow microphone recording only over HTTPS or on localhost. When the proxy runs on the same machine, start uvicorn with `--proxy-headers` so sign-in limits apply per visitor.

Turn on email (above) so that sign-ups are verified. Add terms of use and a way to report misuse of cloned voices before opening it to the public.

## The website

`site/` is the page at [freevox.thevalidcreative.com](https://freevox.thevalidcreative.com). It runs the Kokoro voices inside the visitor's browser, so hosting it needs no speech server. Run it with `cd site && npm install && npm run dev`.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest
```

The tests speak with the real models and transcribe the result to check that the words are there.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design and [CONTRIBUTING.md](CONTRIBUTING.md) to help out.

## Licence

Freevox is free software under the [GNU General Public License v3.0](LICENSE). The models it downloads have their own licences, listed in ARCHITECTURE.md.
