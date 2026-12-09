"""Latent attention / fatigue state shared between move selection and timing.

The strongest statistical fingerprint of automation is that error and speed are
drawn independently per move. Humans co-vary: fast moves blunder more, and both
error rate and tempo drift within a session. This module holds that shared
latent state so the selector and the timing model read the same per-move draw.

Design:
- Per-move latent attention ``attention_m`` ~ lognormal(0, 0.3), resampled once
  per move. Lower attention -> *faster* and *more error-prone* (speed-accuracy
  tradeoff), which is the correlation the audit tool verifies.
- Session fatigue ``_fatigue`` follows a mean-reverting Ornstein-Uhlenbeck
  process drifting on ~10-20 move timescales; high fatigue -> more errors.
- Session tempo ``_tempo_z`` is an mean-reverting AR(1) process multiplying
  think times so consecutive moves share a slow/fast rhythm.
- "Bad day" form: rolled once per session; occasionally degrades play.
"""

import math
import random

# Latent attention distribution
ATTENTION_SIGMA = 0.30

# Fatigue (Ornstein-Uhlenbeck) parameters
FATIGUE_THETA = 0.05  # mean reversion strength per move
FATIGUE_SIGMA = 0.15  # noise scale per move
FATIGUE_ERROR_WEIGHT = 0.30  # error multiplier sensitivity to fatigue

# Bad-day roll
BAD_DAY_CHANCE = 0.15
BAD_DAY_ERROR_RANGE = (1.3, 1.8)


class AttentionState:
    """Shared latent state coupling move selection and think-time modeling."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng if rng is not None else random.Random()
        self.attention_m: float = 1.0
        self._fatigue: float = 0.0
        self._tempo_z: float = 0.0
        self._day_error_mult: float = 1.0

    def begin_session(self, rng: random.Random | None = None) -> None:
        """Roll the per-session 'form' (bad-day multiplier) once."""
        r = rng if rng is not None else self._rng
        if r.random() < BAD_DAY_CHANCE:
            lo, hi = BAD_DAY_ERROR_RANGE
            self._day_error_mult = r.uniform(lo, hi)
        else:
            self._day_error_mult = 1.0
        self._fatigue = 0.0
        self._tempo_z = 0.0
        self.attention_m = 1.0

    def sample_move(self, rng: random.Random | None = None) -> None:
        """Resample per-move latent state; call once per move before selection."""
        r = rng if rng is not None else self._rng
        self.attention_m = math.exp(r.gauss(0.0, ATTENTION_SIGMA))
        # OU update: mean-reverting, positive fatigue == tired/sloppy
        self._fatigue = (
            self._fatigue + FATIGUE_THETA * (0.0 - self._fatigue) + r.gauss(0.0, FATIGUE_SIGMA)
        )
        self._fatigue = max(0.0, self._fatigue)
        # AR(1) session tempo: consecutive moves share a slow/fast rhythm
        self._tempo_z = 0.7 * self._tempo_z + r.gauss(0.0, 0.3)

    @property
    def tempo_factor(self) -> float:
        """Multiplicative factor for think time (drifts around 1.0, ~[0.5, 2.0])."""
        return math.exp(self._tempo_z)

    def error_multiplier(self, clock_pressure: float = 0.0) -> float:
        """Multiplier for blunder probability: low attention / fatigue / pressure raise it."""
        attention_part = 1.0 / max(0.25, self.attention_m)
        pressure_part = 1.0 + 2.0 * max(0.0, clock_pressure)
        fatigue_part = 1.0 + FATIGUE_ERROR_WEIGHT * self._fatigue
        return attention_part * pressure_part * fatigue_part * self._day_error_mult
