"""Human-like chess move selector using MultiPV engine candidates and softmax evaluation."""

import math
import random
from dataclasses import dataclass

import chess

from chess_autoplayer.engine.profiles import Profile
from chess_autoplayer.engine.stockfish import Line
from chess_autoplayer.human.attention import AttentionState


@dataclass(frozen=True)
class Decision:
    """Record of a move selection decision for logging and analysis."""

    move: chess.Move
    candidates: list[Line]
    losses: list[int]
    chosen_index: int
    reason: str


def allows_mate_in_1(board: chess.Board, move: chess.Move) -> bool:
    """Return True if making this move allows opponent to checkmate on the immediate next ply."""
    b = board.copy()
    b.push(move)
    for opp_move in b.legal_moves:
        b.push(opp_move)
        is_mate = b.is_checkmate()
        b.pop()
        if is_mate:
            return True
    return False


def select_move(
    board: chess.Board,
    candidates: list[Line],
    profile: Profile,
    rng: random.Random | None = None,
    attention: AttentionState | None = None,
    clock_pressure: float = 0.0,
) -> Decision:
    """Select a human-like move among MultiPV candidate lines.

    ``attention`` and ``clock_pressure`` couple this move's error rate to the
    same latent state used for think time: low attention and high clock
    pressure make errors more likely.
    """
    if not candidates:
        raise ValueError("Cannot select move from empty candidates list")

    r = rng if rng is not None else random.Random()

    # Attention-coupled error scaling: fast moves and clock pressure blunder more.
    error_mult = attention.error_multiplier(clock_pressure) if attention is not None else 1.0

    best_score = max(c.score_cp for c in candidates)
    losses = [best_score - c.score_cp for c in candidates]

    # 1. Fastest mate rule: if any candidate mates for us, take the fastest mate.
    #    Humans sometimes miss or delay a found mate (own_m1_miss_chance), and
    #    occasionally take a slower mate when both are seen at once.
    mating = [c for c in candidates if c.mate_score is not None and c.mate_score > 0]
    if mating and (profile.own_m1_miss_chance <= 0.0 or r.random() >= profile.own_m1_miss_chance):
        chosen = min(mating, key=lambda c: c.mate_score or 999)
        if len(mating) >= 2 and r.random() < 0.20:
            # 20% of the time when two mates are both "visible", take the 2nd fastest
            mating_sorted = sorted(mating, key=lambda c: c.mate_score or 999)
            chosen = mating_sorted[1]
        idx = candidates.index(chosen)
        return Decision(
            move=chosen.move,
            candidates=candidates,
            losses=losses,
            chosen_index=idx,
            reason="fastest_mate",
        )

    # 2. Only legal move
    if len(candidates) == 1 or board.legal_moves.count() == 1:
        return Decision(
            move=candidates[0].move,
            candidates=candidates,
            losses=losses,
            chosen_index=0,
            reason="only_legal_move",
        )

    # 3. Perceptual evaluation noise: occasionally the human misjudges candidate
    #    quality; rank by a noised score but keep bookkeeping on true scores.
    if profile.noise_chance > 0.0 and r.random() < profile.noise_chance:
        noised = [(c, c.score_cp + r.gauss(0.0, profile.noise_sigma_cp)) for c in candidates]
        noised.sort(key=lambda item: item[1], reverse=True)
        chosen = noised[0][0]
        idx = candidates.index(chosen)
        return Decision(
            move=chosen.move,
            candidates=candidates,
            losses=losses,
            chosen_index=idx,
            reason="perceptual_noise",
        )

    # 4. Drop candidates worse than best by more than max cp loss
    pool = [c for c in candidates if (best_score - c.score_cp) <= profile.max_cp_loss]

    # 5. Blunder chance: if position not lost and not mating, allow candidates
    #    up to 2x max cp loss. Scaling with attention keeps errors coupled with
    #    the think-time model (fast moves blunder more).
    effective_blunder_chance = min(0.5, profile.blunder_chance * error_mult)
    blunder_candidates = [
        c
        for c in candidates
        if profile.max_cp_loss < (best_score - c.score_cp) <= 2 * profile.max_cp_loss
    ]
    is_blunder = False
    if (
        effective_blunder_chance > 0
        and blunder_candidates
        and best_score >= -300
        and candidates[0].mate_score is None
        and r.random() < effective_blunder_chance
    ):
        is_blunder = True
        pool.extend(blunder_candidates)

    if not pool:
        pool = [candidates[0]]

    # 6. Guard against allowing mate-in-1. Applied *probabilistically*: a human
    #    below master level walks into mate-in-1 sometimes, especially fast or
    #    low-attention moves. "Never allows M1" is an engine-only invariant.
    allow_opp_m1 = r.random() < profile.allow_opp_m1_chance
    if not allow_opp_m1:
        safe_pool = [c for c in pool if not allows_mate_in_1(board, c.move)]
        if safe_pool:
            pool = safe_pool
        else:
            safe_candidates = [c for c in candidates if not allows_mate_in_1(board, c.move)]
            if safe_candidates:
                best_safe = min(safe_candidates, key=lambda c: best_score - c.score_cp)
                idx = candidates.index(best_safe)
                return Decision(
                    move=best_safe.move,
                    candidates=candidates,
                    losses=losses,
                    chosen_index=idx,
                    reason="safe_candidate_fallback",
                )
            candidate_moves = {c.move for c in candidates}
            other_legal = [m for m in board.legal_moves if m not in candidate_moves]
            safe_legal = [m for m in other_legal if not allows_mate_in_1(board, m)]
            if safe_legal:

                def _legal_move_priority(m: chess.Move) -> tuple[int, int]:
                    # Priority: 0 if check, 1 if capture, 2 other
                    is_cap = board.is_capture(m)
                    b_next = board.copy()
                    b_next.push(m)
                    is_chk = b_next.is_check()
                    if is_chk:
                        return (0, 0)
                    if is_cap:
                        return (1, 0)
                    return (2, 0)

                safe_legal.sort(key=_legal_move_priority)
                chosen_move = safe_legal[0]
                return Decision(
                    move=chosen_move,
                    candidates=candidates,
                    losses=losses,
                    chosen_index=-1,
                    reason="safe_legal_move_fallback",
                )
            # If no move is safe, fall through to unsafe pool

    # 7. Temperature selection (Softmax or best)
    prefix = "blunder" if is_blunder else "standard"
    if profile.temperature <= 0 or len(pool) == 1:
        chosen = min(pool, key=lambda c: best_score - c.score_cp)
        reason = f"{prefix}_best_score"
    elif is_blunder:
        # Coherent blunder: sample a target loss magnitude and pick the
        # candidate nearest it, instead of a flat random pick from the pool.
        # A "didn't calculate deep enough" mistake has a plausible-looking shape.
        target_loss = abs(r.gauss(0.0, profile.max_cp_loss / 2.0))
        chosen = min(pool, key=lambda c: abs((best_score - c.score_cp) - target_loss))
        reason = f"{prefix}_target_loss"
    else:
        # NOTE: Close position human candidate selection - در پوزیسیون‌هایی که اختلاف ارزیابی بین حرکت اول و دوم
        # کمتر از ۰.۵ پیاده (<50 cp) است، یک انسان با رتبه متوسط-بالا تفاوت ناچیز محاسباتی را حس نمی‌کند و با احتمال
        # ۵٪ تا ۱۵٪ حرکت دوم یا سوم را انتخاب می‌کند، بدون اینکه افت فاحش یا بلاندر ایجاد کند.
        eval_diff_cp = (
            abs(candidates[0].score_cp - candidates[1].score_cp) if len(candidates) >= 2 else 999
        )
        alt_candidates = [c for c in pool if c != candidates[0] and (candidates.index(c) in (1, 2))]
        alt_chosen = False
        if eval_diff_cp < 50 and alt_candidates:
            alt_chance = r.uniform(0.05, 0.15)
            if r.random() < alt_chance:
                alt_losses = [best_score - c.score_cp for c in alt_candidates]
                temp = max(10.0, profile.temperature)
                alt_weights = [math.exp(-loss / temp) for loss in alt_losses]
                chosen = r.choices(alt_candidates, weights=alt_weights, k=1)[0]
                reason = f"{prefix}_close_position_alt"
                alt_chosen = True

        if not alt_chosen:
            # NOTE: Softmax temperature selection - توزیع سافت‌مکس روی زیان امتیاز حرکات (loss)، شبیه‌ساز
            # ترجیح شهودی انسان بین کاندیداهای مطلوب است تا از بازی کاملاوتری و تکراری با ۱۰۰٪ بهترین حرکت پرهیز شود.
            pool_losses = [best_score - c.score_cp for c in pool]
            weights = [math.exp(-loss / profile.temperature) for loss in pool_losses]
            chosen = r.choices(pool, weights=weights, k=1)[0]
            reason = f"{prefix}_softmax"

    idx = candidates.index(chosen)
    return Decision(
        move=chosen.move,
        candidates=candidates,
        losses=losses,
        chosen_index=idx,
        reason=reason,
    )
