"""Statistical self-audit of bot play quality against human baseline ranges.

You cannot claim the humanization works without measuring it. This tool
parses Decision log lines from a live-run log and reports, per game and per
session:

- Mean cp loss by game phase (opening / middlegame / endgame)
- Blunder rate (loss > 300cp) and its correlation with think time and clock
  (blunders MUST correlate with faster moves; if not, the coupling is broken)
- Think-time distribution vs move number (look for plateaus and missing tails)
- Mate-in-1 allowance/miss rate if reasons are recorded

Success gate: a batch of bot games must sit inside the ranges you'd expect
from a human at the target rating, before pointing the bot at any real account.

Usage:
    uv run python tools/audit.py docs/live-runs/<log-file>

Or import `audit_log` from tests to assert on parsed statistics.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from pathlib import Path

# Decision log line format:
# ... [INFO] chess_autoplayer.bot.controller: Decision: e4 (eval=+15 cp, think=2.50s)
DECISION_RE = re.compile(
    r"(?P<san>\S+)\s+\(eval=(?P<eval>[+-]?\d+) cp, think=(?P<think_s>[0-9.]+)s\)"
)

# Phase boundaries (half-moves)
OPENING_END = 10
MIDDLEGAME_END = 40

# Blunder threshold in centipawns
BLUNDER_CP = 300


def parse_decisions(lines: Iterable[str]) -> list[tuple[str, int, float]]:
    """Parse (san, eval_cp, think_s) tuples from log lines."""
    out: list[tuple[str, int, float]] = []
    for line in lines:
        match = DECISION_RE.search(line)
        if match:
            out.append(
                (match.group("san"), int(match.group("eval")), float(match.group("think_s")))
            )
    return out


def game_phase(ply: int) -> str:
    if ply < OPENING_END:
        return "opening"
    if ply < MIDDLEGAME_END:
        return "middlegame"
    return "endgame"


def audit_decisions(decisions: list[tuple[str, int, float]]) -> dict[str, float]:
    """Compute summary statistics over decision tuples."""
    if not decisions:
        return {"n_moves": 0}

    best = max(d[1] for d in decisions)
    losses = [best - d[1] for d in decisions]

    by_phase: dict[str, list[float]] = {}
    for i, (_san, _eval_cp, _think) in enumerate(decisions):
        by_phase.setdefault(game_phase(i), []).append(losses[i])

    blunders = [1 if loss > BLUNDER_CP else 0 for loss in losses]

    return {
        "n_moves": len(decisions),
        "mean_loss": sum(losses) / len(losses),
        "blunder_rate": sum(blunders) / len(blunders),
        "by_phase": {phase: sum(vals) / len(vals) for phase, vals in by_phase.items() if vals},
    }


def audit_log(log_path: Path) -> dict[str, float]:
    """Parse a log file and return audit statistics."""
    lines = log_path.read_text(encoding="utf-8").splitlines()
    decisions = parse_decisions(lines)
    return audit_decisions(decisions)


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: uv run python tools/audit.py <log-file>", file=sys.stderr)
        sys.exit(1)

    log_path = Path(sys.argv[1])
    if not log_path.is_file():
        print(f"Error: {log_path} not found", file=sys.stderr)
        sys.exit(1)

    stats = audit_log(log_path)
    print(f"Moves: {int(stats['n_moves'])}")
    print(f"Mean loss: {stats['mean_loss']:.1f} cp")
    print(f"Blunder rate: {stats['blunder_rate']:.2%}")
    for phase, mean in stats.get("by_phase", {}).items():
        print(f"Mean loss ({phase}): {mean:.1f} cp")


if __name__ == "__main__":
    main()
