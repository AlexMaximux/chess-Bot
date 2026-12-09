"""Session manager: realistic session length, game count, and inter-game breaks.

A bot that plays for hours without pauses, or that starts a new game the
instant the previous one ends, leaves a detectable usage signature. This module
caps session duration, limits games per session, and inserts human-like
inter-game breaks (with occasional long ones) before clicking rematch.
"""

import math
import random
import time

# Session duration cap: lognormal, median ~25 min, hard max ~50 min
SESSION_MEDIAN_S = 25.0 * 60.0
SESSION_SIGMA = 0.25
SESSION_MAX_S = 50.0 * 60.0

# Games per session: uniform 2..6
GAMES_MIN = 2
GAMES_MAX = 6

# Inter-game break: lognormal, median ~3 min, plus occasional long break
BREAK_MEDIAN_S = 3.0 * 60.0
BREAK_SIGMA = 0.4
LONG_BREAK_CHANCE = 0.15
LONG_BREAK_RANGE_S = (8.0 * 60.0, 15.0 * 60.0)

# Rematch click: after game over, humans linger 1-3s before clicking anyway
REMATCH_DELAY_RANGE_S = (2.0, 6.0)


class SessionManager:
    """Tracks session duration and game count, and generates inter-game breaks."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng if rng is not None else random.Random()
        self.begin_time = 0.0
        self.max_duration_s = SESSION_MEDIAN_S
        self.max_games = GAMES_MIN
        self.games_played = 0
        self.begin_session()

    def begin_session(self) -> None:
        """(Re)start a session: roll duration cap and game-count cap."""
        self.begin_time = time.monotonic()
        self.max_duration_s = min(
            SESSION_MAX_S, _lognormal(self._rng, SESSION_MEDIAN_S, SESSION_SIGMA)
        )
        self.max_games = self._rng.randint(GAMES_MIN, GAMES_MAX)
        self.games_played = 0

    def record_game(self) -> None:
        """Record that one game was played."""
        self.games_played += 1

    @property
    def expired(self) -> bool:
        """True when the session should end (duration or game count exceeded)."""
        elapsed = time.monotonic() - self.begin_time
        return elapsed >= self.max_duration_s or self.games_played >= self.max_games

    def next_game_delay(self) -> float:
        """How long to wait before clicking New Game / Rematch (seconds).

        The bot must never click rematch instantly: a lognormal break with an
        occasional long one. The delay between seeing game-over and clicking
        is drawn separately (see ``rematch_delay``).
        """
        r = self._rng
        if r.random() < LONG_BREAK_CHANCE:
            return r.uniform(*LONG_BREAK_RANGE_S)
        return _lognormal(r, BREAK_MEDIAN_S, BREAK_SIGMA)

    @staticmethod
    def rematch_delay(rng: random.Random | None = None) -> float:
        """Small delay before the rematch click itself (reading result screen)."""
        r = rng if rng is not None else random.Random()
        return r.uniform(*REMATCH_DELAY_RANGE_S)


def _lognormal(rng: random.Random, median: float, sigma: float) -> float:
    return median * math.exp(rng.gauss(0.0, sigma))
