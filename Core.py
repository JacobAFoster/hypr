"""
Constants and calculation helpers. Pure Python: no tkinter, no file access,
so everything in here is easy to unit-test.

HOW THE CALCULATIONS WORK
-------------------------
Estimated 1RM (Epley):     e1RM = weight * (1 + reps / 30)        (1 rep = weight)
Double progression:
  * Each exercise has a rep range (e.g. 8-12), a target number of sets and a
    weight increment (e.g. 2.5).
  * Stay at the same weight and add reps until EVERY target set reaches the top
    of the rep range -> then add the increment and drop back to the bottom.
  * If last session was near max effort (avg RPE >= 9.5) -> repeat the load.
  * If you fall below the bottom of the range -> hold weight, rebuild reps.
  * If your e1RM has regressed >5% for two sessions in a row -> 10% deload.
Muscle groups:
  * Primary muscle gets 1.0 set credit per hard set, secondary muscles 0.5.
  * A "hard set" is any working set, unless RPE was entered and is below 6.
  * Warm-up sets are ignored everywhere (volume, hard sets, e1RM, progression).
  * Strength trend = change in best e1RM (last 28 days vs. the 28 days before)
    averaged over the exercises that have this muscle as primary.
Bodyweight exercises (pull-ups, dips...):
  * The logged weight is the ADDED weight: 0 = bodyweight, negative = assisted.
  * If you enter your body weight in Settings, load = body weight + added
    weight, so e1RM, volume and the trend work like any other lift.
  * Without a body weight the strength score falls back to your best reps in
    a set, and the deload check is skipped (reps are too coarse for it).
"""

from datetime import datetime, timedelta

MUSCLES = ["Chest", "Back", "Shoulders", "Biceps", "Triceps", "Quads",
           "Hamstrings", "Glutes", "Calves", "Core", "Forearms"]

# name: (primary, [secondary], rep_min, rep_max, sets, increment)
DEFAULT_EXERCISES = {
    "Barbell Bench Press":   ("Chest", ["Triceps", "Shoulders"], 6, 10, 3, 2.5),
    "Incline Dumbbell Press": ("Chest", ["Shoulders", "Triceps"], 8, 12, 3, 2.0),
    "Barbell Row":           ("Back", ["Biceps"], 6, 10, 3, 2.5),
    "Lat Pulldown":          ("Back", ["Biceps"], 8, 12, 3, 2.5),
    "Overhead Press":        ("Shoulders", ["Triceps"], 6, 10, 3, 2.5),
    "Lateral Raise":         ("Shoulders", [], 12, 20, 3, 1.0),
    "Barbell Curl":          ("Biceps", ["Forearms"], 8, 12, 3, 2.5),
    "Triceps Pushdown":      ("Triceps", [], 8, 12, 3, 2.5),
    "Back Squat":            ("Quads", ["Glutes", "Hamstrings"], 5, 8, 3, 2.5),
    "Romanian Deadlift":     ("Hamstrings", ["Glutes", "Back"], 6, 10, 3, 2.5),
    "Hip Thrust":            ("Glutes", ["Hamstrings"], 8, 12, 3, 5.0),
    "Standing Calf Raise":   ("Calves", [], 10, 15, 4, 2.5),
    "Cable Crunch":          ("Core", [], 10, 15, 3, 2.5),
}

DEFAULT_WORKOUTS = {
    "Push Day": ["Barbell Bench Press", "Incline Dumbbell Press", "Overhead Press",
                 "Lateral Raise", "Triceps Pushdown"],
    "Pull Day": ["Barbell Row", "Lat Pulldown", "Barbell Curl"],
    "Leg Day": ["Back Squat", "Romanian Deadlift", "Hip Thrust", "Standing Calf Raise", "Cable Crunch"],
}

UNITS = ("kg", "lb")
SET_TYPES = ("working", "warmup", "drop")
LB_PER_KG = 2.20462262185

# Typical plate / dumbbell steps, so converted increments stay usable
# (2.5 kg -> 5 lb rather than 5.51 lb).
NICE_INCREMENTS = {
    ("kg", "lb"): {0.5: 1.0, 1.0: 2.5, 1.25: 2.5, 2.0: 5.0, 2.5: 5.0, 5.0: 10.0, 10.0: 25.0},
    ("lb", "kg"): {1.0: 0.5, 2.5: 1.0, 5.0: 2.5, 10.0: 5.0, 25.0: 10.0},
}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def e1rm(weight, reps):
    """Epley estimated one-rep max."""
    if weight <= 0 or reps <= 0:
        return 0.0
    return float(weight) if reps == 1 else weight * (1 + reps / 30.0)


def round_to(value, step):
    step = step if step > 0 else 1.0
    return round(round(value / step) * step, 2)


def fmt(x):
    """Format weights without trailing zeros."""
    return f"{x:.2f}".rstrip("0").rstrip(".")


def parse_date(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def week_start(d):
    return d - timedelta(days=d.weekday())


def completed_weeks(this_week, first_week, n=4):
    """Mondays of up to `n` FULL weeks before `this_week`, newest first, skipping any
    week that began before the first logged session (so new users aren't averaged
    against weeks they never trained)."""
    if first_week is None:
        return []
    weeks = [this_week - timedelta(weeks=i) for i in range(1, n + 1)]
    return [w for w in weeks if w >= first_week]


# --------------------------------------------------------------------------
# Unit conversion
# --------------------------------------------------------------------------
def _factor(old, new):
    if old == new:
        return 1.0
    return LB_PER_KG if (old, new) == ("kg", "lb") else 1.0 / LB_PER_KG


def convert_weight(w, old, new, step=0.5):
    """Convert a logged weight between units, rounded to the nearest `step`."""
    if old == new:
        return w
    return round_to(w * _factor(old, new), step)


def convert_increment(inc, old, new):
    if old == new:
        return inc
    nice = NICE_INCREMENTS.get((old, new), {})
    key = round(inc, 2)
    if key in nice:
        return nice[key]
    return max(0.25, round_to(inc * _factor(old, new), 0.25))


def convert_body_weight(bw, old, new):
    if old == new or not bw:
        return bw
    return round_to(bw * _factor(old, new), 0.1)


# --------------------------------------------------------------------------
# Sets, sessions and bodyweight handling
# --------------------------------------------------------------------------
def is_bodyweight(ex):
    return bool(ex and ex.get("bodyweight"))


def reps_scored(ex, bw):
    """True when strength can only be scored by reps (bodyweight lift, no body weight set)."""
    return is_bodyweight(ex) and not (bw and bw > 0)


def counted_sets(sess):
    """Sets that count toward stats and progression (everything but warm-ups)."""
    return [s for s in sess.get("sets", []) if s.get("type", "working") != "warmup"]


def is_hard_set(s):
    if s.get("type", "working") == "warmup":
        return False
    rpe = s.get("rpe")
    return rpe is None or rpe >= 6


def set_load(s, ex=None, bw=0.0):
    """Total load moved in a set. Bodyweight lifts add body weight when it is known."""
    if is_bodyweight(ex) and bw and bw > 0:
        return max(0.0, bw + s["w"])
    return s["w"]


def set_score(s, ex=None, bw=0.0):
    """Strength score of one set: est. 1RM, or plain reps for unscored bodyweight lifts."""
    if reps_scored(ex, bw):
        return float(s["r"])
    return e1rm(set_load(s, ex, bw), s["r"])


def set_volume(s, ex=None, bw=0.0):
    return max(0.0, set_load(s, ex, bw)) * s["r"]


def session_summary(sess, ex=None, bw=0.0):
    sets = counted_sets(sess)
    return {
        "best_e1rm": max((set_score(s, ex, bw) for s in sets), default=0.0),
        "volume": sum(set_volume(s, ex, bw) for s in sets),
        "top_weight": max((s["w"] for s in sets), default=0.0),
        "hard_sets": sum(1 for s in sets if is_hard_set(s)),
    }


def wlabel(ex, w):
    """Weight as text: 'BW', 'BW +5', 'BW -20' for bodyweight lifts, else '60'."""
    if is_bodyweight(ex):
        if w == 0:
            return "BW"
        return f"BW {'+' if w > 0 else '-'}{fmt(abs(w))}"
    return fmt(w)


def fmt_set(s, ex=None):
    return f"{wlabel(ex, s['w'])} x {s['r']}"


# --------------------------------------------------------------------------
# Progression engine
# --------------------------------------------------------------------------
def recommend(ex, sessions, bw=0.0):
    """
    ex: exercise dict (rep_min, rep_max, sets, increment, bodyweight)
    sessions: chronological list of sessions for that exercise
    bw: the person's body weight (0 = not set), used for bodyweight exercises
    Returns dict(kind, weight, reps, sets, text)
    """
    lo, hi, n_sets, inc = ex["rep_min"], ex["rep_max"], ex["sets"], ex["increment"]
    is_bw = is_bodyweight(ex)
    wl = lambda w: wlabel(ex, w)  # noqa: E731
    sessions = [s for s in sessions if counted_sets(s)]  # a warm-up-only day isn't a data point

    if not sessions:
        if is_bw:
            return {"kind": "new", "weight": 0.0, "reps": lo, "sets": n_sets,
                    "text": f"No history yet. Start at bodyweight (0 added) and aim for "
                            f"{n_sets} sets of {lo}-{hi} reps with 1-3 reps in reserve."}
        return {"kind": "new", "weight": None, "reps": lo, "sets": n_sets,
                "text": f"No history yet. Pick a weight you can lift for {lo}-{hi} reps "
                        f"with 1-3 reps in reserve and aim for {n_sets} sets."}

    last_sets = counted_sets(sessions[-1])
    top_w = max(s["w"] for s in last_sets)
    top_sets = [s for s in last_sets if s["w"] == top_w]
    min_r = min(s["r"] for s in top_sets)
    rpes = [s["rpe"] for s in last_sets if s.get("rpe") is not None]
    avg_rpe = sum(rpes) / len(rpes) if rpes else None

    # --- Deload check: two straight sessions >5% below earlier best strength score.
    # Skipped when the score is just reps: a one-rep wobble would trigger it.
    if len(sessions) >= 3 and not reps_scored(ex, bw):
        bests = [session_summary(s, ex, bw)["best_e1rm"] for s in sessions]
        prev_best = max(bests[:-2])
        if bests[-1] < 0.95 * prev_best and bests[-2] < 0.95 * prev_best:
            if is_bw and top_w == 0:
                # Can't take weight off bodyweight, so cut a set and keep reps low.
                ds = max(1, n_sets - 1)
                return {"kind": "deload", "weight": 0.0, "reps": lo, "sets": ds,
                        "text": f"DELOAD: est. 1RM has been >5% below your best for 2 sessions. "
                                f"Do {ds} x {lo} @ BW with 3+ reps in reserve and rebuild."}
            # Assisted lifts (negative weight) deload by adding assistance.
            w = round_to(top_w * (1.10 if top_w < 0 else 0.90), inc)
            return {"kind": "deload", "weight": w, "reps": hi, "sets": n_sets,
                    "text": f"DELOAD: est. 1RM has been >5% below your best for 2 sessions. "
                            f"Do {n_sets} x {hi} @ {wl(w)} (-10%) and rebuild."}

    # --- Last session was nearly maximal: repeat
    if avg_rpe is not None and avg_rpe >= 9.5:
        return {"kind": "repeat", "weight": top_w, "reps": min_r, "sets": n_sets,
                "text": f"REPEAT: last session averaged RPE {avg_rpe:.1f}. "
                        f"Match {n_sets} x {min_r} @ {wl(top_w)} with a little more in reserve."}

    done_all_sets = len(top_sets) >= n_sets

    # --- Earned a weight increase
    if done_all_sets and min_r >= hi:
        w = round_to(top_w + inc, inc)
        return {"kind": "increase", "weight": w, "reps": lo, "sets": n_sets,
                "text": f"INCREASE WEIGHT: you hit {hi} reps on all {n_sets} sets. "
                        f"Next: {n_sets} x {lo} @ {wl(w)} (+{fmt(inc)})."}

    # --- Hit the reps but did too few sets
    if min_r >= hi and not done_all_sets:
        return {"kind": "sets", "weight": top_w, "reps": hi, "sets": n_sets,
                "text": f"ADD SETS: reps are at the top ({hi}) but only {len(top_sets)}/{n_sets} "
                        f"sets at {wl(top_w)}. Complete {n_sets} x {hi} @ {wl(top_w)} to earn an increase."}

    # --- Fell under the range
    if min_r < lo:
        return {"kind": "rebuild", "weight": top_w, "reps": lo, "sets": n_sets,
                "text": f"REBUILD: your lowest set ({min_r}) was under the {lo}-{hi} range. "
                        f"Hold {wl(top_w)} and target {n_sets} x {lo}+."}

    # --- Normal case: add a rep
    target = min(hi, min_r + 1)
    return {"kind": "reps", "weight": top_w, "reps": target, "sets": n_sets,
            "text": f"ADD REPS: keep {wl(top_w)} and aim for {n_sets} x {target} "
                    f"(last session's lowest set: {min_r})."}


def reco_body(r):
    """Recommendation text without its leading 'LABEL: ' (the badge shows the label)."""
    if r["kind"] == "new":
        return r["text"]
    return r["text"].split(": ", 1)[1]


def exercise_trend(sess_list, today, ex=None, bw=0.0):
    """% change in best strength score: last 28 days vs the 28 days prior.
    None if there isn't enough data."""
    if not sess_list:
        return None
    best = lambda s: session_summary(s, ex, bw)["best_e1rm"]  # noqa: E731
    cutoff = today - timedelta(days=28)
    recent = [best(s) for s in sess_list if parse_date(s["date"]) >= cutoff]
    if not recent:
        return None
    window_start = today - timedelta(days=56)
    prior = [best(s) for s in sess_list if window_start <= parse_date(s["date"]) < cutoff]
    if prior:
        base = max(prior)
    else:
        earlier = [s for s in sess_list if parse_date(s["date"]) < cutoff]
        if earlier:
            base = best(earlier[-1])
        elif len(sess_list) >= 2:
            base = best(sess_list[0])
        else:
            return None
    if base <= 0:
        return None
    return (max(recent) / base - 1) * 100