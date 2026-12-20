"""Ask the lobby critic with the shipped prompt.

Usage:
  python scripts/ask_critic.py notes.json
  python scripts/ask_critic.py notes.json --model qwen2.5:7b
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pixelcut_mcp.critic import ask_ollama, parse_card
from pixelcut_mcp.prompts import critic_prompt


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask the lobby critic with the shipped prompt.")
    parser.add_argument("notes", type=Path, help="JSON list of screening notes")
    parser.add_argument("--model", default="qwen2.5:7b")
    args = parser.parse_args()
    notes = json.loads(args.notes.read_text(encoding="utf-8"))
    prompt = critic_prompt(notes)
    reply = ask_ollama(prompt, model=args.model)
    card = parse_card(reply)
    json.dump({"lines": card}, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
