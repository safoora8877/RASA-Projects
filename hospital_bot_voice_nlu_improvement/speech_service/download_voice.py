"""Download a free Piper voice into speech_service/voices/ (gitignored).

Usage (any Python, no extra packages):
    python speech_service/download_voice.py                 # en_US-lessac-medium
    python speech_service/download_voice.py en_GB-alan-medium

Voices come from the public rhasspy/piper-voices repository on Hugging Face
(MIT-licensed project, free voices). Each voice is two files: <name>.onnx
(about 60 MB for "medium") and <name>.onnx.json.
"""
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VOICES_DIR = os.path.join(HERE, "voices")
BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0"


def voice_path(name: str) -> str:
    # en_US-lessac-medium -> en/en_US/lessac/medium
    lang_region, speaker, quality = name.split("-", 2)
    lang = lang_region.split("_")[0]
    return f"{lang}/{lang_region}/{speaker}/{quality}/{name}"


def download(url: str, dest: str) -> None:
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        print(f"already present: {dest}")
        return
    print(f"downloading {url}")
    tmp = dest + ".part"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done / 1e6:.1f} / {total / 1e6:.1f} MB", end="", flush=True)
    print()
    os.replace(tmp, dest)
    print(f"saved {dest} ({os.path.getsize(dest) / 1e6:.1f} MB)")


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "en_US-lessac-medium"
    os.makedirs(VOICES_DIR, exist_ok=True)
    rel = voice_path(name)
    download(f"{BASE}/{rel}.onnx", os.path.join(VOICES_DIR, name + ".onnx"))
    download(f"{BASE}/{rel}.onnx.json", os.path.join(VOICES_DIR, name + ".onnx.json"))
    print("done. Start the service with PIPER_VOICE=" + name + " (or leave the default).")


if __name__ == "__main__":
    main()
