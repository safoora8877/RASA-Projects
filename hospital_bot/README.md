# Hospital Bot

A Rasa-based conversational assistant for **City Hospital** that helps patients book a doctor's appointment through chat. It recognizes symptoms, recommends a specialist, walks the user through picking a doctor and time slot, and confirms the booking — with small talk and graceful fallbacks along the way.

## What's in here

- `data/`, `domain.yml`, `config.yml` — Rasa NLU training data, conversation rules/stories, and the dialogue domain (intents, slots, responses).
- `actions/` — custom Python actions (`rasa-sdk`) that recommend a doctor based on symptoms, show available time slots, and confirm/validate a booking.
- `models/` — the latest trained Rasa model.
- `web/index.html` — a standalone, single-file HTML/CSS/JS chat widget for City Hospital with its own hardcoded booking flow and downloadable appointment receipt (independent of the Rasa backend).
- `ISSUES_AND_FIXES.md` — a running log of bugs found during development and how they were fixed.

## Running the Rasa bot

```bash
python -m venv rasa_env
rasa_env\Scripts\activate        # Windows
pip install -r requirements.txt

rasa train

# in one terminal:
rasa run actions

# in another terminal:
rasa shell
```

## Running the web chat widget

Just open `web/index.html` directly in a browser — no server or build step required.
