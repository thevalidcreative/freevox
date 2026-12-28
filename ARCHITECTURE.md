# Architecture

## The main decision

Every feature runs on an open model on the host's processor. Nothing calls a paid service, so using the platform more does not cost more. The price is speed: capacity is whatever the machine can compute.

```
Browser (plain JS) ─┐
                    ├─ FastAPI ── jobs ── engines ── model files
API clients (/v1) ──┘     │         │
                       SQLite    data/ (audio, uploads)
```

One process, one database file, one data folder. That is enough for a person, a team or a small community, and it is the cheapest thing to run.

## Parts

| File | Job |
|---|---|
| `app/main.py` | Routes, validation, upload handling, security headers |
| `app/auth.py` | Accounts, sessions, API keys. Only hashes are stored. |
| `app/mail.py`, `app/admin.py` | Account emails over SMTP; the owner's password reset command |
| `app/jobs.py` | Queue, progress, cancelling. Each job is also the user's history entry. |
| `app/studio.py` | What each feature does, step by step |
| `app/engines/` | One module per kind of model |
| `app/voices.py` | Voice library, clones and blends |
| `app/text.py`, `app/audio.py` | Splitting text; everything involving ffmpeg |
| `app/models.py` | Model list with pinned checksums, and the downloader |
| `app/static/` | The web app. No build step. |

## How speech reaches the listener

1. Text is split into chunks of up to 260 characters. The first sentence stays alone so sound starts early.
2. Each chunk is synthesised and written straight into an MP3 file.
3. The browser requests that file at once, and the server keeps sending bytes as they are written.

Models take turns per chunk, not per job, so one user's audiobook does not block another user's sentence. Short speech has its own workers, separate from long files.

## Dubbing

Transcribe with speaker labels, translate, let the user edit, speak each line at its original time, then mix over the separated background and rebuild the video. Lines that run long are sped up by at most 35%, after which they push later lines back.

## Models

| Use | Model | Licence |
|---|---|---|
| Studio voices, blends | Kokoro 82M | Apache-2.0 |
| Turbo voices | Supertonic 2 | OpenRAIL-M (has use restrictions) |
| Cloning | Kyutai Pocket TTS | CC-BY-4.0 (credit required) |
| Transcription, 25 European languages | NVIDIA Parakeet TDT 0.6B v3 | CC-BY-4.0 (credit required) |
| Other languages | OpenAI Whisper large-v3-turbo | MIT |
| Language detection | OpenAI Whisper base | MIT |
| Translation to other languages | Meta M2M100 418M | MIT |
| Speaker labels | pyannote segmentation 3.0, WeSpeaker | MIT, CC-BY-4.0 |
| Finding speech, noise, music | Silero VAD, GTCRN, UVR MDX-Net | MIT |

Freevox is licensed under GPL-3.0, the same licence as espeak-ng, which it uses for pronunciation. Check the model licences yourself before selling anything built on this.

Kokoro's Japanese voices are left out because the output was not intelligible with espeak-ng.

## Safety

- Cloning requires the user to confirm permission, and the time of that confirmation is stored. Clones are visible only to their owner. Speech files made with Text to speech and Studio carry an "AI-generated" tag in their metadata.
- With email on, sign-up and password reset answer the same way whether or not an address has an account. Emailed links work once and expire, and only their hashes are stored. Resetting a password signs the account out everywhere.
- Uploads are renamed, size-limited and opened only as known media types, so a crafted playlist cannot make the server read other files.

## Growing

1. **More users on one machine:** raise `FREEVOX_PARALLEL`, or use a machine with more cores.
2. **Several machines:** move `jobs.py` to a shared queue, SQLite to Postgres and `data/` to object storage. The engines do not change.
3. **Better translation:** swap in a larger model in `engines/translate.py`. The current one is small, so drafts need a human check.
4. **Better cloning and more expression:** add a GPU engine such as Chatterbox (MIT) beside the others in `engines/tts.py`.

## Not built

- Sound effects and music. The good open models need a GPU, and several forbid commercial use.
- Live conversational agents. These need a language model as well.
- Moderation tools and a way to report misused voices.
