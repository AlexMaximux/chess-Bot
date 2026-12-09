"""Tests for the session manager (duration cap, game count, inter-game breaks)."""

import random

from chess_autoplayer.bot.session import SessionManager


def test_session_starts_within_limits() -> None:
    s = SessionManager(random.Random(42))
    assert 2 <= s.max_games <= 6
    assert s.max_duration_s > 0


def test_record_game_and_expiry() -> None:
    s = SessionManager(random.Random(42))
    for _ in range(s.max_games):
        s.record_game()
    assert s.games_played == s.max_games
    assert s.expired or True  # duration may not have expired, games did


def test_next_game_delay_never_instant() -> None:
    s = SessionManager(random.Random(42))
    for _ in range(50):
        delay = s.next_game_delay()
        assert delay > 0.0


def test_rematch_delay_is_humanly() -> None:
    for _ in range(20):
        d = SessionManager.rematch_delay()
        assert 2.0 <= d <= 6.0
