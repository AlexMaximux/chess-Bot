# Anti-Detection Hardening Plan

**Goal:** Reduce the statistical signature of the bot so that play is not distinguishable from a human at the account's rating band. This is a probability game, not a guarantee — see *Honest limits* at the end.

**Core insight:** The bot is not detected through its input channel. Both CDP events and macOS CGEvent produce trusted input events that the page cannot distinguish from real input. Chess.com flags accounts through statistical analysis of the move data itself (Regan / STERLNG style): correlation between played moves and engine-best moves, error rates, timing patterns, and their internal consistency. Therefore every change below either:

- **(a)** removes an engine-only invariant ("never allows M1", "always takes fastest mate", "deterministic resignation"), or
- **(b)** adds human co-variates between error, think time, clock pressure, and session fatigue.

Priority order: **P0 → P1 → P2**. Within each phase, items are ordered by expected impact.

---

## P0 — Highest impact

### 1. Shared attention/fatigue state between move selection and timing

**Files:** new `src/chess_autoplayer/human/attention.py`, `bot/controller.py`

The single strongest tell of automation is that errors and speed are independent (errors are drawn from one distribution, think times from another, with no coupling). In humans they co-vary: fast moves blunder more.

- New module `attention.py`:
  - Per-move latent `attention_m` ~ lognormal(μ=0, σ=0.3), resampled each move.
  - Session-level fatigue `f(t)` drifting slowly as an Ornstein-Uhlenbeck process (mean-reverting random walk), value drifts over ~10–20 min timescales.
  - Clock pressure `p = 1 - clock_seconds / starting_clock` (0 at start, → 1 near flag).
- Controller samples `attention_m` **once per move** and passes it to **both** `compute_think_time()` and `select_move()` (new parameter on both).
- Effects:
  - `think_time /= attention_m` (low attention → slower move)
  - `P(blunder) *= 1 / attention_m` (low attention → higher error rate)
  - `P(blunder) *= (1 + 2.0 * p)` (time pressure → more errors)
  - fatigue shifts the same way with lower magnitude

**This is the structural change everything else plugs into.** Do it first.

### 2. Remove engine-only invariants in move selection

**File:** `src/chess_autoplayer/engine/selector.py`

- **`allows_mate_in_1()` guard (line 24) is applied unconditionally.** The bot therefore *never walks into a mate-in-1*. This is a strong engine fingerprint — sub-2000 humans walk into M1s constantly, especially in fast time controls.
  - Make the safe-pool filtering probabilistic: with per-profile probability `allow_opp_m1_chance` (e.g. beginner 0.10–0.15 → master 0.01–0.02), **skip** the filter and select from the full pool.
  - Modulate by clock pressure and attention: multiply the skip chance when `p > 0.7` or `attention_m` low.
- **`fastest_mate` rule (line 54) always takes the fastest mate.** Real players miss mates or take a slower one.
  - Add `own_m1_miss_chance` (beginner ~0.15 → master ~0.02): with this probability, ignore mate info entirely and softmax over cp scores only.
  - When a mate IS found, with some probability take the 2nd-fastest mate if within 1 ply (players frequently don't see the fastest route).
- **Add rare "absurd move":** with small probability `p_noise` (0.5–2%), add Gaussian noise σ ~ N(0, 80cp) to all candidate scores, re-rank, then apply the normal softmax. Humans occasionally play moves that no MultiPV top line explains; the current pool-restricted selection never produces this.
- **Resignation is deterministic** (`should_resign`, `bot/controller.py` line 43). Humans are probabilistic about resigning — especially at low ratings. Make resignation a probability (e.g. P=0.8 per check when criteria met, re-checked every opponent-move cycle), not a deterministic threshold crossing.

### 3. Timing distribution realism

**File:** `src/chess_autoplayer/human/timing.py`

- Replace all `r.uniform(...)` branches with lognormal mixtures:
  - Forced/recapture: lognormal, median ≈ 0.7s, σ=0.35, hard floor 0.30s stays.
  - Opening/book: Lognormal, median ≈ 0.9s, σ=0.5, **plus** a 10–15% "premove-ish" fast component (< 0.4s) — the current uniform(0.6, 2.0) has no fast tail, which is unnatural for repertoire moves.
- **Add heavy tail via a distraction mixture:** with p≈0.12, multiply the drawn duration by uniform(2.5, 5.0). Humans occasionally eat a 10–20s think on move 4 of a blitz game. The current lognormal σ=0.35 has no tail that long.
- **Add AR(1) session tempo:** maintain `session_z` across moves within a game: `session_z = 0.7 * session_z + N(0, 0.3)`, and `duration *= exp(session_z)`. Human think times are autocorrelated (people have a "tempo"); i.i.d. per-move draws are a measurable difference.
- Keep hard floors exactly as they are (0.30s / 0.12s panic) — those were the right call.

### 4. Session manager and fatigue

**File:** `src/chess_autoplayer/bot/controller.py`, new `src/chess_autoplayer/bot/session.py`

- Session duration cap: lognormal, median ~25 min, hard max ~50 min. Then stop.
- Games per session: 2–6. Inter-game break: lognormal, median ~3 min, plus occasional long break (p≈0.15, 8–15 min). **Never instant rematch** — the current `rematch_clicked` path should get a mandatory delay.
- Fatigue effects after ~35–40 min of play: `temperature *= 1.1`, `blunder_chance *= 1.5`, think times slightly shorter. Implemented via the attention module from item 1.
- "Bad days": at session start, with p≈0.15 roll a form-multiplier that downgrades strength (next-lower profile or temperature × 1.3, blunder × 2). A player whose performance never varies day-to-day is itself a signature.

---

## P1 — Important, second wave

### 5. Coherent blunders (weak-search instead of random-pick)

**Files:** `src/chess_autoplayer/engine/selector.py`, `engine/stockfish.py`

The current blunder mode picks a random candidate up to 2× `max_cp_loss`. That is *not* what weak play looks like — weak moves still have internal coherence (they don't waste mate, they keep material, they may be a 1-ply tactical oversight).

- In blunder mode: **re-run the engine at reduced strength** — e.g. `time_limit × 0.2`, depth cut — and play the top move of *that* search. This produces "didn't calculate deep enough" mistakes, which is the actual shape of human error, instead of "randomly picked 2nd line".
- `max_cp_loss` as a fixed bucket is unnatural; instead sample a target loss once per blunder: `loss ~ |N(0, profile.σ_blunder)|` clipped to [0, 2.5×σ], then choose the candidate nearest that loss. Occasionally (p≈0.005) permit a "howler" (loss up to 500+ cp if a candidate exists).

### 6. Opening behavior

**File:** `src/chess_autoplayer/engine/book.py` (review existing logic), `human/timing.py`

- Out-of-book variability: if a book is used, with p≈5–10% deviate from book by move 6 regardless. A bot that plays its entire opening repertoire perfectly every game repeats moves measurably (chess.com has pet-opening statistics per player).
- First out-of-book move: multiply think time by 1.5–2.5 ("what's this?"). Detect and pass as a flag from controller.

### 7. Idle behavior and mouse co-artifacts

**Files:** `src/chess_autoplayer/input/cdp_input.py`, `input/os_input.py`, `bot/controller.py`

- New method on both input backends: `idle_wait(max_seconds)` — while waiting for the opponent, every few seconds execute a small random-walk drift, occasionally hover over one of your own pieces (≈1 per 2–3 waits). Currently the cursor freezes between moves; no human does that.
- Fake premove behavior: with p≈5–10% per wait (most common in blitz/bullet): grab a piece, hold 0.5–1.5s, release back on its origin square.
- Mid-drag hesitation: with p≈10% on drag moves, insert a 100–300ms stall at ~55–70% of the path. Hands stall mid-move when doubt kicks in.
- Extract the duplicated motion loops shared between the two backends into one place while touching these files (both currently duplicate the hover/drag/click patterns).

---

## P2 — Hygiene and verification

### 8. Rating governor

**File:** `bot/controller.py`

- Rating rising too fast is itself a flag. Track approximate rating progression from the session tally; if the day's gain exceeds a threshold (e.g. > 100 points), drop one strength profile for the rest of the session.
- General rule, needs no code: **choose a profile whose target Elo is clearly below where the account settles**, not above.

### 9. Statistical self-audit tool

**File:** new `tools/audit.py` (+ CLI subcommand)

You cannot claim the humanization works without measuring it. Parse `docs/live-runs/` logs (Decision already logs candidates and losses) and compute, per game and per session:

- Mean cp loss by game phase (opening / middlegame / endgame) and by clock pressure bucket.
- Blunder rate (loss > 300cp) per phase, and its correlation with think time and remaining clock. **The key check: blunders must correlate with faster moves and lower clock.**
- M1-allowance rate and M1-miss rate.
- Think-time distribution vs. move number (look for the uniform(0.6–2.0) plateau and missing fast tail).

Success gate: a batch of bot games must sit inside the ranges you'd expect from a human at the target rating, before pointing the bot at any real account. Fix by profile tuning, re-measure, repeat.

### 10. Tests

- All probabilistic behaviors get seeded statistical property tests: over ~10k seeded `select_move` simulations, M1-allowance rate within a CI; timing draws pass a coarse K-S check against the intended mixture; joint check that low-attention moves are both slower *and* more error-prone.

---

## What NOT to spend time on

- **Input-layer stealth.** CDP `Input.dispatchMouseEvent` and CGEvent both produce trusted events. This is not the detection channel. Do not add complexity here beyond item 7's behavioral artifacts.
- **Browser fingerprinting / VPN / UA spoofing.** Not how play-based detection works for this use case.

## Honest limits

- Statistical detection is a moving target and no change set is a guarantee. Keep volume low (the current 20–25 min/day discipline is right), keep profile strength below account rating, and use the audit tool before trusting changes.
- `profiles.py` Elo values (beginner=1350 … club=1900) disagree with the README table (~800 / ~1600). Align them when touching profiles — if the README numbers were the intent, actual strength is 300–400 Elo above target, which alone can explain a flag.
