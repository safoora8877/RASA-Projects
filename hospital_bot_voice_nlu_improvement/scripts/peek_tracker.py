"""Read-only look into rasa_tracker.db (the SQL tracker store in endpoints.yml).

Run from the project folder with rasa_env's python (any Python 3 works, only
the standard library is used):

    rasa_env\\Scripts\\python.exe scripts\\peek_tracker.py                 # last 20 user messages
    rasa_env\\Scripts\\python.exe scripts\\peek_tracker.py --limit 50
    rasa_env\\Scripts\\python.exe scripts\\peek_tracker.py --sender 123456789
    rasa_env\\Scripts\\python.exe scripts\\peek_tracker.py --feedback      # 👍 / 👎 taps and comments
    rasa_env\\Scripts\\python.exe scripts\\peek_tracker.py --low 0.6       # messages with intent confidence < 0.6

The database is opened read-only, so this is safe while Rasa is running.
rasa_tracker.db holds real user messages: never commit it or copy it into
the repo (it is gitignored by *.db).
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

USER_MESSAGES = """
SELECT id, sender_id, datetime(timestamp, 'unixepoch', 'localtime'),
       json_extract(data, '$.input_channel'),
       json_extract(data, '$.metadata.input_mode'),
       json_extract(data, '$.text'),
       intent_name,
       json_extract(data, '$.parse_data.intent.confidence'),
       json_extract(data, '$.parse_data.entities')
FROM events
WHERE type_name = 'user' {where}
ORDER BY id DESC
LIMIT ?
"""

FEEDBACK = """
SELECT id, sender_id, datetime(timestamp, 'unixepoch', 'localtime'),
       CASE type_name WHEN 'user' THEN intent_name
                      ELSE 'comment: ' || json_extract(data, '$.value') END
FROM events
WHERE ((type_name = 'user' AND intent_name IN ('feedback_positive', 'feedback_negative'))
    OR (type_name = 'slot' AND json_extract(data, '$.name') = 'feedback_comment'
        AND json_extract(data, '$.value') IS NOT NULL))
   {where}
ORDER BY id DESC
LIMIT ?
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default="rasa_tracker.db")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--sender", help="only this conversation (Telegram chat id, REST sender id)")
    parser.add_argument("--feedback", action="store_true", help="show feedback taps and comments")
    parser.add_argument("--low", type=float, help="only messages with intent confidence below this")
    args = parser.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f"{db} not found. It is created by the first message after "
              "`rasa run` is started from this folder.")
        return 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)

    where, params = "", []
    if args.sender:
        where += " AND sender_id = ?"
        params.append(args.sender)

    if args.feedback:
        rows = con.execute(FEEDBACK.format(where=where), params + [args.limit]).fetchall()
        for row_id, sender_id, when, what in reversed(rows):
            print(f"#{row_id} {when} [{sender_id}] {what}")
        return 0

    if args.low is not None:
        where += " AND json_extract(data, '$.parse_data.intent.confidence') < ?"
        params.append(args.low)
    rows = con.execute(USER_MESSAGES.format(where=where), params + [args.limit]).fetchall()
    for row_id, sender_id, when, channel, mode, text, intent, conf, entities in reversed(rows):
        ents = ", ".join(f"{e.get('entity')}={e.get('value')}" for e in json.loads(entities or "[]"))
        print(f"#{row_id} {when} [{sender_id}] {channel}/{mode}: {text!r}")
        print(f"      intent={intent} confidence={conf} entities=[{ents}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
