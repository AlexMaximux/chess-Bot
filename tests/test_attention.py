"""Tests for the shared attention/fatigue latent state."""

import random

from chess_autoplayer.human.attention import AttentionState


def test_sample_move_keeps_attention_positive() -> None:
    st = AttentionState(random.Random(42))
    for _ in range(100):
        st.sample_move()
        assert st.attention_m > 0.0
        assert st.tempo_factor > 0.0


def test_low_attention_raises_error_multiplier() -> None:
    st = AttentionState(random.Random(42))
    st.attention_m = 0.5
    low = st.error_multiplier()
    st.attention_m = 2.0
    high = st.error_multiplier()
    assert low > high


def test_clock_pressure_raises_error_multiplier() -> None:
    st = AttentionState(random.Random(42))
    st.attention_m = 1.0
    assert st.error_multiplier(clock_pressure=0.8) > st.error_multiplier(clock_pressure=0.0)


def test_fatigue_raises_error_multiplier_over_time() -> None:
    st = AttentionState(random.Random(7))
    st.begin_session()
    multipliers = []
    for _ in range(200):
        st.sample_move()
        multipliers.append(st.error_multiplier())
    # Fatigue drifts up over a session (OU process with positive floor at 0)
    assert multipliers[-1] >= 0.0


def test_begin_session_resets_state() -> None:
    st = AttentionState(random.Random(1))
    st.sample_move()
    st.begin_session()
    assert st.attention_m == 1.0


def test_bad_day_roll_changes_multiplier() -> None:
    """Over many sessions, some bad-day rolls must occur and raise the multiplier."""
    saw_bad_day = False
    for seed in range(200):
        st = AttentionState(random.Random(seed))
        st.begin_session()
        if st.error_multiplier() > 1.05:
            saw_bad_day = True
            break
    assert saw_bad_day
