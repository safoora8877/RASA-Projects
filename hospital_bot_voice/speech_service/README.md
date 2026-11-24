# speech_service - local speech-to-text and text-to-speech

A small Flask service on port **5070** that every channel (Telegram, web widget, Alexa connector) uses for speech. Free and offline: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) for recognition on the CPU, [Piper](https://github.com/rhasspy/piper) for a neural voice, with Windows SAPI voices (pyttsx3) as the fallback. Audio is converted with PyAV, which faster-whisper installs, so no separate ffmpeg is needed.

It lives in its **own venv, `speech_env`**. Never install these packages into `rasa_env`: Rasa's pinned numpy 1.23.5, tensorflow 2.12 and protobuf 4.23 must not move (the speech stack needs numpy 2 and protobuf 7).

## Setup (once)

```powershell
# from the project root
python -m venv speech_env                       # Python 3.10
speech_env\Scripts\activate
pip install -r speech_service/requirements.txt
python speech_service/download_voice.py         # Piper voice, 63 MB, into speech_service/voices/
```

The Whisper model (`base.en`, about 145 MB) downloads automatically from Hugging Face the first time the service starts and is cached in `%USERPROFILE%\.cache\huggingface`. Later starts are offline.

## Run

```powershell
speech_env\Scripts\activate
python speech_service/server.py                 # http://127.0.0.1:5070
```

Startup prints the STT model, the TTS engine and the voice. On this CPU (i7-7500U, 4 threads) the model loads in a few seconds; a 2-second clip transcribes in about 2 s.

Options (environment variables, all optional):

| Variable | Default | Meaning |
|---|---|---|
| `SPEECH_PORT` | `5070` | port |
| `STT_MODEL` | `base.en` | faster-whisper model. `base.en` is fast and English-only. Use **`small`** (multilingual, about 460 MB, 2 to 3 times slower) for Urdu or for `task=translate`. |
| `STT_THREADS` | `4` | CPU threads |
| `TTS_ENGINE` | `auto` | `auto` = Piper if a voice file is present, else pyttsx3. Force with `piper` or `pyttsx3`. `edge` = edge-tts, **online**, optional, only after `pip install edge-tts` (useful for Urdu voices such as `EDGE_VOICE=ur-PK-UzmaNeural`). Off by default. |
| `PIPER_VOICE` | `en_US-lessac-medium` | voice name in `speech_service/voices/` |

Clients should call `http://127.0.0.1:5070`, not `localhost`: on Windows, `localhost` is tried over IPv6 first and adds about 2 s to every request.

## Endpoints

**`GET /health`** -> `{"status": "ok", "stt_model": "base.en", "tts_engine": "piper", "tts_voice": "...", "hotwords": true}`

**`POST /stt`** - multipart form, field `audio` (ogg/opus from Telegram, webm/opus from browsers, wav, mp3, anything PyAV decodes). Optional fields: `language` (`en` default, `auto`, or an ISO code), `task` (`transcribe` default, or `translate` = speak Urdu, get English text; needs `STT_MODEL=small`).

```powershell
curl -F "audio=@clip.ogg" http://127.0.0.1:5070/stt
```
```json
{"text": "Book an appointment with Dr. Nida.", "language": "en", "language_probability": 1.0,
 "avg_logprob": -0.017, "no_speech_prob": 0.005, "duration": 1.97, "processing_ms": 2028}
```
Errors: `413 {"error": "audio_too_long"}` over 60 s, `413 {"error": "audio_too_large"}` over 10 MB, `422 {"error": "no_speech"}` for silence or an empty transcript, `400` for undecodable audio or `translate` on an English-only model.

**`POST /tts`** - JSON `{"text": "...", "format": "ogg_opus" | "mp3" | "wav"}` -> audio bytes. `ogg_opus` (`audio/ogg`) is what Telegram voice notes need, `mp3` (`audio/mpeg`) and `wav` (`audio/wav`) suit browsers. Header `X-Audio-Duration` gives the length in seconds.

```powershell
curl -X POST http://127.0.0.1:5070/tts -H "Content-Type: application/json" -d "{\"text\": \"Your appointment is confirmed.\", \"format\": \"mp3\"}" --output reply.mp3
```

## Recognition hints

`vocabulary.py` holds the doctor names, specialties and domain words (copied from `DOCTORS` in `actions/actions.py`). They are passed to Whisper as `initial_prompt` and `hotwords`, so "Doctor Nida" comes back as "Dr. Nida" instead of a random name. **Keep it in sync** when doctors change in `actions/actions.py`.

## Logging

One line per request (duration, processing time, language, word count, or the rejection reason). Audio contents and transcripts are never logged.
