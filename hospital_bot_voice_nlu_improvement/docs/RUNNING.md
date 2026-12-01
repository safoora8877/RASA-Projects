# Running commands in this folder

This folder was created by copying `hospital_bot_voice/` (with its two
virtual environments) and renaming the copy. On Windows, a venv records its
absolute path when it is created, so after the copy:

| Command form | Works? | What actually runs |
|---|---|---|
| `rasa_env\Scripts\python.exe -m rasa ...` | Yes | this folder's `rasa_env` |
| `speech_env\Scripts\python.exe ...` | Yes | this folder's `speech_env` |
| `rasa_env\Scripts\rasa.exe`, `pytest.exe`, `pip.exe`, any other `.exe` launcher | Runs, but wrong | the **original** `hospital_bot_voice\rasa_env` (the launcher has that path built in) |
| `speech_env\Scripts\*.exe` launchers | Runs, but wrong | the **original** `hospital_bot_voice\speech_env` |
| `rasa_env\Scripts\activate`, `speech_env\Scripts\activate` | Runs, but wrong | sets `VIRTUAL_ENV` and `PATH` to the original `hospital_bot_voice` venvs |

So: **do not activate the venvs and do not call the `.exe` launchers.**
Always call the venv's `python.exe` directly and use `-m` for tools.
All commands below are run from this folder (`hospital_bot_voice_nlu_improvement`)
in PowerShell.

## Rasa (rasa_env)

```powershell
rasa_env\Scripts\python.exe -m rasa --version
rasa_env\Scripts\python.exe -m rasa data validate
rasa_env\Scripts\python.exe -m rasa train
rasa_env\Scripts\python.exe -m rasa test nlu --nlu data/nlu.yml
rasa_env\Scripts\python.exe -m rasa shell
rasa_env\Scripts\python.exe -m rasa run --enable-api --cors "*"
rasa_env\Scripts\python.exe -m rasa run actions
```

## NLU evaluation rounds

```powershell
# leakage check, train, test on eval/test_nlu.yml, 5-fold CV -> results\round_0\
rasa_env\Scripts\python.exe scripts\evaluate.py round_0
# same with another pipeline config
rasa_env\Scripts\python.exe scripts\evaluate.py round_1 --config path\to\config.yml
```

The script refuses to overwrite an existing `results\<round>\` folder unless
`--force` is given.

## Unit tests

```powershell
# Rasa-side tests (actions, addons)
rasa_env\Scripts\python.exe -m pytest tests -q

# Speech service tests
speech_env\Scripts\python.exe -m pytest speech_service/tests -q
```

## Other services

```powershell
# Mock hospital API
rasa_env\Scripts\python.exe mock_api/server.py

# Action server pointing at the mock API
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"; rasa_env\Scripts\python.exe -m rasa run actions

# Speech service
speech_env\Scripts\python.exe speech_service/server.py

# Web widget
rasa_env\Scripts\python.exe -m http.server 8080 --directory web
```

The full setup and run instructions of the voice project are in
[`VOICE_BOT_README.md`](VOICE_BOT_README.md); wherever it says
`activate` + `rasa ...` / `python ...`, use the forms above instead.

Never install packages into either venv without asking first. Do not install
speech packages into `rasa_env` (version conflicts with Rasa's pinned numpy /
TensorFlow).
