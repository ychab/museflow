"""Logs what a Claude Code session cost, to compare the settings of the agents (models, reviewers) over time.

The cost is in weighted tokens, not money: cache read x0.1, cache write x1.25, output x5, as `.claude/` measures it.
The main session and its subagents are counted apart: the reviewers are about a sixth of a ticket.

Usage: usage.py            as a SessionEnd hook: the hook's JSON on stdin, one line upserted in .logs/usage.csv
       usage.py <session>  the same for a transcript (.jsonl), to backfill
"""

import csv
import json
import sys
from pathlib import Path
from typing import Any, Final

LOG: Final = Path(".logs/usage.csv")
FIELDS: Final = ("session", "date", "main_m", "subagents_m", "subagents", "peak_k", "turns", "models")


def main() -> int:
    transcripts = [Path(arg) for arg in sys.argv[1:]] or [Path(json.load(sys.stdin)["transcript_path"])]
    rows = {row["session"]: row for row in _read_log()}
    for transcript in transcripts:
        row = _summarize(transcript)
        rows[row["session"]] = row

    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("w", newline="") as file:
        writer = csv.DictWriter(file, FIELDS)
        writer.writeheader()
        writer.writerows(sorted(rows.values(), key=lambda row: row["date"]))
    return 0


def _read_log() -> list[dict[str, str]]:
    if not LOG.exists():
        return []
    with LOG.open(newline="") as file:
        return list(csv.DictReader(file))


def _summarize(transcript: Path) -> dict[str, Any]:
    main_usage, date = _usages(transcript)
    subagents = [_usages(path)[0] for path in sorted((transcript.with_suffix("") / "subagents").glob("*.jsonl"))]
    return {
        "session": transcript.stem[:8],
        "date": date[:10],
        "main_m": round(sum(map(_weight, main_usage.values())) / 1e6, 2),
        "subagents_m": round(sum(_weight(usage) for usages in subagents for usage in usages.values()) / 1e6, 2),
        "subagents": len(subagents),
        "peak_k": max(map(_context, main_usage.values()), default=0) // 1000,
        "turns": len(main_usage),
        "models": "+".join(sorted({model for model in _models(transcript) if model.startswith("claude")})),
    }


def _usages(path: Path) -> tuple[dict[str, dict[str, int]], str]:
    # A message is written once per content block: the last usage of an id is the one that counts
    usages: dict[str, dict[str, int]] = {}
    date = ""
    for line in path.read_text().splitlines():
        message = json.loads(line).get("message")
        if isinstance(message, dict) and "usage" in message:
            usages[message["id"]] = message["usage"]
            date = date or json.loads(line).get("timestamp", "")
    return usages, date


def _models(path: Path) -> set[str]:
    models = set()
    for line in path.read_text().splitlines():
        message = json.loads(line).get("message")
        if isinstance(message, dict) and "model" in message:
            models.add(message["model"])
    return models


def _weight(usage: dict[str, int]) -> float:
    return (
        usage.get("input_tokens", 0)
        + 0.1 * usage.get("cache_read_input_tokens", 0)
        + 1.25 * usage.get("cache_creation_input_tokens", 0)
        + 5 * usage.get("output_tokens", 0)
    )


def _context(usage: dict[str, int]) -> int:
    return (
        usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0)
    )


if __name__ == "__main__":
    sys.exit(main())
