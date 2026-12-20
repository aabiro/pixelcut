"""The lines we ask the models, kept as files so a test can grade them."""

from __future__ import annotations

from importlib.resources import files

ACTIONS = ("trim", "hold", "in the way")
REQUIRED = {
    "critic_card.txt": ("at most 3 lines", "in the way", "do not write new dialogue", "{notes}"),
    "assemble_brief.txt": ("their words", "music off the line", "{target_seconds}", "{tone}"),
    "house_program.txt": ("not a dashboard", "{title}", "{acts}"),
    "premiere.txt": ("locked timeline", "Do not restyle", "{output_path}"),
}


def load(name: str) -> str:
    return files("pixelcut_mcp.prompts").joinpath(name).read_text(encoding="utf-8")


def critic_prompt(notes: list[dict]) -> str:
    return load("critic_card.txt").replace("{notes}", _notes_block(notes))


def _notes_block(notes: list[dict]) -> str:
    lines = []
    total = sum(float(note.get("duration_sec") or 0) for note in notes) or 1.0
    for note in notes:
        share = float(note.get("duration_sec") or 0) / total
        flags = ", ".join(note.get("flags") or []) or "none"
        lines.append(
            f"- guide {note.get('role')}: {note.get('duration_sec')}s, "
            f"{share:.0%} of the cut, flags: {flags}"
        )
    return "\n".join(lines)
