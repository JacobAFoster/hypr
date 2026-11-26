#!/usr/bin/env python3
"""
Progressive Overload Tracker
----------------------------
A tkinter app that:
  * saves reusable WORKOUTS (e.g. Push Day): open one, targets are pre-filled,
    adjust the weight and save the whole session in one click
  * logs single exercises (weight x reps x sets, optional RPE)
  * calculates the next-session target for every exercise using DOUBLE PROGRESSION
  * tracks progress per exercise (est. 1RM, volume, top weight)
  * tracks progress per muscle group (weekly hard sets, volume, strength trend)
  * has a SETTINGS tab: colour presets, per-colour pickers, weight unit and the
    weekly-sets target range (all changes apply instantly and are saved)

Only the Python standard library is used. Data is saved to
~/.progressive_overload_data.json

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
  * A "hard set" is any logged set, unless RPE was entered and is below 6.
  * Strength trend = change in best e1RM (last 28 days vs. the 28 days before)
    averaged over the exercises that have this muscle as primary.
"""

import json
import re
import tkinter as tk
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import colorchooser, messagebox, ttk
from tkinter import font as tkfont

DATA_FILE = Path.home() / ".progressive_overload_data.json"
UI_FONT = "TkDefaultFont"  # replaced with the real family at startup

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

# --------------------------------------------------------------------------
# Themes
# --------------------------------------------------------------------------
THEME_KEYS = [
    ("bg", "Background"),
    ("surface", "Cards and panels"),
    ("surface2", "Inputs and buttons"),
    ("text", "Text"),
    ("muted", "Secondary text"),
    ("accent", "Accent"),
    ("border", "Borders and grid"),
    ("good", "Good / in range"),
    ("warn", "Low / caution"),
    ("bad", "High / alert"),
    ("chart", "Chart line"),
]

PRESETS = {
    "Midnight": dict(bg="#0f172a", surface="#1e293b", surface2="#2a3a52", text="#e2e8f0",
                     muted="#94a3b8", accent="#3b82f6", border="#334155", good="#22c55e",
                     warn="#f59e0b", bad="#ef4444", chart="#60a5fa"),
    "Light": dict(bg="#f1f5f9", surface="#ffffff", surface2="#e8edf3", text="#0f172a",
                  muted="#64748b", accent="#2563eb", border="#cbd5e1", good="#16a34a",
                  warn="#d97706", bad="#dc2626", chart="#2563eb"),
    "Forest": dict(bg="#0f1a14", surface="#17261d", surface2="#223a2c", text="#e6f2ea",
                   muted="#8fb09b", accent="#34d399", border="#2a4536", good="#4ade80",
                   warn="#fbbf24", bad="#f87171", chart="#34d399"),
    "Sunset": dict(bg="#1c1412", surface="#2a1d19", surface2="#3a2922", text="#fdf0e8",
                   muted="#c4a495", accent="#fb923c", border="#4a342b", good="#84cc16",
                   warn="#facc15", bad="#f43f5e", chart="#fb923c"),
    "Graphite": dict(bg="#121212", surface="#1e1e1e", surface2="#2c2c2c", text="#ececec",
                     muted="#9a9a9a", accent="#a78bfa", border="#3a3a3a", good="#4ade80",
                     warn="#fbbf24", bad="#f87171", chart="#a78bfa"),
}
DEFAULT_PRESET = "Midnight"
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# recommendation kind -> (badge label, ttk badge style)
KIND_BADGE = {
    "increase": ("INCREASE WEIGHT", "BadgeGood.TLabel"),
    "reps": ("ADD REPS", "BadgeAccent.TLabel"),
    "repeat": ("REPEAT", "BadgeWarn.TLabel"),
    "deload": ("DELOAD", "BadgeBad.TLabel"),
    "rebuild": ("REBUILD", "BadgeWarn.TLabel"),
    "sets": ("ADD SETS", "BadgeWarn.TLabel"),
    "new": ("FIRST SESSION", "BadgeNeutral.TLabel"),
}


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb_hex(r, g, b):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in (r, g, b))


def mix(a, b, t):
    """Blend colour a toward colour b by t (0..1)."""
    ra, rb = hex_rgb(a), hex_rgb(b)
    return rgb_hex(*(x + (y - x) * t for x, y in zip(ra, rb)))


def luminance(h):
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in hex_rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(h):
    """Readable text colour (dark or light) for a given background."""
    return "#101418" if luminance(h) > 0.4 else "#ffffff"


# --------------------------------------------------------------------------
# Calculation helpers (no GUI code here)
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


def is_hard_set(s):
    rpe = s.get("rpe")
    return rpe is None or rpe >= 6


def session_summary(sess):
    sets = sess["sets"]
    return {
        "best_e1rm": max((e1rm(s["w"], s["r"]) for s in sets), default=0.0),
        "volume": sum(s["w"] * s["r"] for s in sets),
        "top_weight": max((s["w"] for s in sets), default=0.0),
        "hard_sets": sum(1 for s in sets if is_hard_set(s)),
    }


def recommend(ex, sessions):
    """
    ex: exercise dict (rep_min, rep_max, sets, increment)
    sessions: chronological list of sessions for that exercise
    Returns dict(kind, weight, reps, sets, text)
    """
    lo, hi, n_sets, inc = ex["rep_min"], ex["rep_max"], ex["sets"], ex["increment"]
    if not sessions:
        return {"kind": "new", "weight": None, "reps": lo, "sets": n_sets,
                "text": f"No history yet. Pick a weight you can lift for {lo}-{hi} reps "
                        f"with 1-3 reps in reserve and aim for {n_sets} sets."}

    last = sessions[-1]
    top_w = max(s["w"] for s in last["sets"])
    top_sets = [s for s in last["sets"] if s["w"] == top_w]
    min_r = min(s["r"] for s in top_sets)
    rpes = [s["rpe"] for s in last["sets"] if s.get("rpe") is not None]
    avg_rpe = sum(rpes) / len(rpes) if rpes else None

    # --- Deload check: two straight sessions >5% below earlier best e1RM
    if len(sessions) >= 3:
        bests = [session_summary(s)["best_e1rm"] for s in sessions]
        prev_best = max(bests[:-2])
        if bests[-1] < 0.95 * prev_best and bests[-2] < 0.95 * prev_best:
            w = round_to(top_w * 0.90, inc)
            return {"kind": "deload", "weight": w, "reps": hi, "sets": n_sets,
                    "text": f"DELOAD: est. 1RM has been >5% below your best for 2 sessions. "
                            f"Do {n_sets} x {hi} @ {fmt(w)} (-10%) and rebuild."}

    # --- Last session was nearly maximal: repeat
    if avg_rpe is not None and avg_rpe >= 9.5:
        return {"kind": "repeat", "weight": top_w, "reps": min_r, "sets": n_sets,
                "text": f"REPEAT: last session averaged RPE {avg_rpe:.1f}. "
                        f"Match {n_sets} x {min_r} @ {fmt(top_w)} with a little more in reserve."}

    done_all_sets = len(top_sets) >= n_sets

    # --- Earned a weight increase
    if done_all_sets and min_r >= hi:
        w = round_to(top_w + inc, inc)
        return {"kind": "increase", "weight": w, "reps": lo, "sets": n_sets,
                "text": f"INCREASE WEIGHT: you hit {hi} reps on all {n_sets} sets. "
                        f"Next: {n_sets} x {lo} @ {fmt(w)} (+{fmt(inc)})."}

    # --- Hit the reps but did too few sets
    if min_r >= hi and not done_all_sets:
        return {"kind": "sets", "weight": top_w, "reps": hi, "sets": n_sets,
                "text": f"ADD SETS: reps are at the top ({hi}) but only {len(top_sets)}/{n_sets} "
                        f"sets at {fmt(top_w)}. Complete {n_sets} x {hi} @ {fmt(top_w)} to earn an increase."}

    # --- Fell under the range
    if min_r < lo:
        return {"kind": "rebuild", "weight": top_w, "reps": lo, "sets": n_sets,
                "text": f"REBUILD: your lowest set ({min_r}) was under the {lo}-{hi} range. "
                        f"Hold {fmt(top_w)} and target {n_sets} x {lo}+."}

    # --- Normal case: add a rep
    target = min(hi, min_r + 1)
    return {"kind": "reps", "weight": top_w, "reps": target, "sets": n_sets,
            "text": f"ADD REPS: keep {fmt(top_w)} and aim for {n_sets} x {target} "
                    f"(last session's lowest set: {min_r})."}


def reco_body(r):
    """Recommendation text without its leading 'LABEL: ' (the badge shows the label)."""
    if r["kind"] == "new":
        return r["text"]
    return r["text"].split(": ", 1)[1]


def exercise_trend(sess_list, today):
    """% change in best e1RM: last 28 days vs the 28 days prior. None if not enough data."""
    if not sess_list:
        return None
    cutoff = today - timedelta(days=28)
    recent = [session_summary(s)["best_e1rm"] for s in sess_list if parse_date(s["date"]) >= cutoff]
    if not recent:
        return None
    window_start = today - timedelta(days=56)
    prior = [session_summary(s)["best_e1rm"] for s in sess_list
             if window_start <= parse_date(s["date"]) < cutoff]
    if prior:
        base = max(prior)
    else:
        earlier = [s for s in sess_list if parse_date(s["date"]) < cutoff]
        if earlier:
            base = session_summary(earlier[-1])["best_e1rm"]
        elif len(sess_list) >= 2:
            base = session_summary(sess_list[0])["best_e1rm"]
        else:
            return None
    if base <= 0:
        return None
    return (max(recent) / base - 1) * 100


# --------------------------------------------------------------------------
# Data store
# --------------------------------------------------------------------------
class Store:
    def __init__(self):
        self.exercises = {}
        self.sessions = []
        self.workouts = {}
        self.unit = "kg"
        self.settings = self.merge_settings({})
        self.load()

    @staticmethod
    def merge_settings(saved):
        """Fill in anything missing or invalid so old data files keep working."""
        out = {"preset": DEFAULT_PRESET, "theme": dict(PRESETS[DEFAULT_PRESET]),
               "set_low": 10, "set_high": 20}
        if not isinstance(saved, dict):
            return out
        if saved.get("preset") in PRESETS or saved.get("preset") == "Custom":
            out["preset"] = saved["preset"]
        theme = saved.get("theme", {})
        if isinstance(theme, dict):
            for k in out["theme"]:
                v = theme.get(k)
                if isinstance(v, str) and HEX_RE.match(v):
                    out["theme"][k] = v
        lo, hi = saved.get("set_low"), saved.get("set_high")
        if isinstance(lo, int) and isinstance(hi, int) and 1 <= lo < hi:
            out["set_low"], out["set_high"] = lo, hi
        return out

    def default_workouts(self):
        return {n: [e for e in exs if e in self.exercises] for n, exs in DEFAULT_WORKOUTS.items()}

    def load(self):
        if DATA_FILE.exists():
            try:
                data = json.loads(DATA_FILE.read_text())
                self.exercises = data.get("exercises", {})
                self.sessions = data.get("sessions", [])
                self.unit = data.get("unit", "kg")
                self.settings = self.merge_settings(data.get("settings"))
                self.workouts = data.get("workouts")
                if self.workouts is None:  # data file from an older version
                    self.workouts = self.default_workouts()
                    self.save()
                return
            except (json.JSONDecodeError, OSError):
                pass
        for name, (pri, sec, lo, hi, sets, inc) in DEFAULT_EXERCISES.items():
            self.exercises[name] = {"primary": pri, "secondary": sec, "rep_min": lo,
                                    "rep_max": hi, "sets": sets, "increment": inc}
        self.workouts = self.default_workouts()
        self.save()

    def save(self):
        try:
            DATA_FILE.write_text(json.dumps(
                {"exercises": self.exercises, "sessions": self.sessions,
                 "workouts": self.workouts, "unit": self.unit, "settings": self.settings}, indent=2))
        except OSError as e:
            messagebox.showerror("Save failed", str(e))

    def for_exercise(self, name):
        s = [x for x in self.sessions if x["exercise"] == name]
        return sorted(s, key=lambda x: x["date"])

    # ---- muscle aggregation
    def weekly_sets(self):
        """{muscle: {week_monday: weighted hard sets}}"""
        out = defaultdict(lambda: defaultdict(float))
        for s in self.sessions:
            ex = self.exercises.get(s["exercise"])
            if not ex:
                continue
            wk = week_start(parse_date(s["date"]))
            n = session_summary(s)["hard_sets"]
            out[ex["primary"]][wk] += n
            for m in ex.get("secondary", []):
                out[m][wk] += 0.5 * n
        return out

    def weekly_volume(self):
        out = defaultdict(lambda: defaultdict(float))
        for s in self.sessions:
            ex = self.exercises.get(s["exercise"])
            if not ex:
                continue
            wk = week_start(parse_date(s["date"]))
            out[ex["primary"]][wk] += session_summary(s)["volume"]
        return out

    def muscle_strength_index(self, muscle):
        """[(week_monday, index)] where index = best e1RM / first-ever e1RM * 100, averaged
        over the muscle's primary exercises trained that week."""
        per_week = defaultdict(list)
        for name, ex in self.exercises.items():
            if ex["primary"] != muscle:
                continue
            sl = self.for_exercise(name)
            if not sl:
                continue
            base = session_summary(sl[0])["best_e1rm"]
            if base <= 0:
                continue
            weekly_best = defaultdict(float)
            for s in sl:
                wk = week_start(parse_date(s["date"]))
                weekly_best[wk] = max(weekly_best[wk], session_summary(s)["best_e1rm"])
            for wk, b in weekly_best.items():
                per_week[wk].append(b / base * 100)
        return [(wk, sum(v) / len(v)) for wk, v in sorted(per_week.items())]

    def muscle_trend(self, muscle, today):
        vals = []
        for name, ex in self.exercises.items():
            if ex["primary"] == muscle:
                t = exercise_trend(self.for_exercise(name), today)
                if t is not None:
                    vals.append(t)
        return sum(vals) / len(vals) if vals else None


# --------------------------------------------------------------------------
# Reusable widgets
# --------------------------------------------------------------------------
def autowrap(label, container, pad=28, minimum=220):
    """Make a label's wraplength follow the width of a container."""
    container.bind("<Configure>", lambda e: label.configure(wraplength=max(minimum, e.width - pad)), add="+")


class Card(ttk.Frame):
    """Bordered panel with an optional title. Put children in `.body`."""

    def __init__(self, master, title=None, pad=14):
        super().__init__(master, style="Card.TFrame", padding=pad)
        if title:
            ttk.Label(self, text=title, style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
        self.body = ttk.Frame(self, style="CardBody.TFrame")
        self.body.pack(fill="both", expand=True)


class Tile(ttk.Frame):
    """Small statistic block: big value over a caption."""

    def __init__(self, master, caption):
        super().__init__(master, style="Card.TFrame", padding=(14, 9))
        self.val = ttk.Label(self, text="-", style="TileValue.TLabel")
        self.val.pack(anchor="w")
        ttk.Label(self, text=caption, style="CardMuted.TLabel").pack(anchor="w")

    def set(self, value):
        self.val.config(text=value)


class Chart(tk.Canvas):
    """Line / bar charts drawn on a canvas. Colours come from the active theme."""

    def __init__(self, master, theme, **kw):
        self.t = theme
        super().__init__(master, bg=theme["surface"], highlightthickness=1,
                         highlightbackground=theme["border"], **kw)
        self._redraw = None
        self.bind("<Configure>", lambda e: self._redraw and self._redraw())

    def retheme(self, theme):
        self.t = theme
        self.configure(bg=theme["surface"], highlightbackground=theme["border"])
        if self._redraw:
            self._redraw()
        else:
            self.delete("all")

    @staticmethod
    def _f(size=8, bold=False):
        return (UI_FONT, size, "bold") if bold else (UI_FONT, size)

    def _frame(self, title, ymin, ymax, ylabel=""):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        l, r, t, b = 62, 18, 38, 44
        self.create_text(16, 18, text=title, fill=self.t["text"], anchor="w", font=self._f(11, True))
        if ylabel:
            self.create_text(l - 6, t - 12, text=ylabel, fill=self.t["muted"], anchor="e", font=self._f(8))
        if ymax == ymin:
            ymax, ymin = ymax + 1, ymin - 1
        for i in range(5):
            v = ymin + (ymax - ymin) * i / 4
            y = h - b - (h - t - b) * i / 4
            self.create_line(l, y, w - r, y, fill=self.t["border"], dash=(2, 4) if i else ())
            self.create_text(l - 8, y, text=fmt(round(v, 1)), anchor="e", fill=self.t["muted"],
                             font=self._f(8))
        return w, h, l, r, t, b, ymin, ymax

    def _empty(self, title, msg="Not enough data yet"):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        self.create_text(16, 18, text=title, fill=self.t["text"], anchor="w", font=self._f(11, True))
        self.create_text(w / 2, h / 2, text=msg, fill=self.t["muted"], font=self._f(10))

    def line(self, title, points, ylabel="", color_key="chart"):
        def draw():
            if not points:
                return self._empty(title)
            color = self.t[color_key]
            vals = [p[1] for p in points]
            pad = (max(vals) - min(vals)) * 0.12 or 1
            w, h, l, r, t, b, ymin, ymax = self._frame(title, min(vals) - pad, max(vals) + pad, ylabel)
            n = len(points)
            xs = [l + 14 + (w - l - r - 28) * (i / (n - 1) if n > 1 else 0.5) for i in range(n)]
            ys = [h - b - (h - t - b) * (v - ymin) / (ymax - ymin) for v in vals]
            if n > 1:
                area = [xs[0], h - b] + [c for xy in zip(xs, ys) for c in xy] + [xs[-1], h - b]
                self.create_polygon(*area, fill=mix(color, self.t["surface"], 0.84), outline="")
                self.create_line(*[c for xy in zip(xs, ys) for c in xy], fill=color, width=2.5,
                                 smooth=False)
            step = max(1, n // 8)
            for i, (x, y) in enumerate(zip(xs, ys)):
                self.create_oval(x - 4, y - 4, x + 4, y + 4, fill=self.t["surface"], outline=color, width=2)
                if i % step == 0 or i == n - 1:
                    self.create_text(x, h - b + 16, text=points[i][0], fill=self.t["muted"], font=self._f(8))
                if n <= 12:
                    self.create_text(x, y - 14, text=fmt(round(vals[i], 1)), fill=self.t["text"],
                                     font=self._f(8, True))
        self._redraw = draw
        draw()

    def bars(self, title, data, ylabel="", bands=None):
        """data: [(label, value)]. bands: (low, high) drawn as a shaded target zone."""
        def draw():
            if not data or all(v == 0 for _, v in data):
                return self._empty(title)
            ymax = max(max(v for _, v in data), bands[1] if bands else 0) * 1.15
            w, h, l, r, t, b, _, ymax2 = self._frame(title, 0, ymax, ylabel)
            if bands:
                y1 = h - b - (h - t - b) * bands[0] / ymax2
                y2 = h - b - (h - t - b) * bands[1] / ymax2
                self.create_rectangle(l + 1, y2, w - r, y1, fill=mix(self.t["good"], self.t["surface"], 0.86),
                                      outline="")
                self.create_text(w - r - 4, y2 + 8, text=f"target {fmt(bands[0])}-{fmt(bands[1])}",
                                 anchor="e", fill=self.t["good"], font=self._f(8))
            n = len(data)
            slot = (w - l - r) / n
            for i, (lab, v) in enumerate(data):
                x0 = l + slot * i + slot * 0.2
                x1 = l + slot * (i + 1) - slot * 0.2
                y = h - b - (h - t - b) * v / ymax2
                col = self.t["accent"]
                if bands:
                    col = self.t["warn"] if v < bands[0] else (self.t["bad"] if v > bands[1] else self.t["good"])
                if v > 0:
                    self.create_rectangle(x0, y, x1, h - b, fill=col, outline="")
                    self.create_text((x0 + x1) / 2, y - 9, text=fmt(round(v, 1)), fill=self.t["text"],
                                     font=self._f(8, True))
                self.create_text((x0 + x1) / 2, h - b + 16, text=lab, fill=self.t["muted"], font=self._f(8))
        self._redraw = draw
        draw()


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
class App(ttk.Frame):
    def __init__(self, root):
        global UI_FONT
        super().__init__(root, padding=(16, 12))
        self.root = root
        UI_FONT = tkfont.nametofont("TkDefaultFont").actual("family")
        tkfont.nametofont("TkDefaultFont").configure(size=10)
        self.style = ttk.Style(root)
        self.style.theme_use("clam")  # the only built-in theme that is fully recolourable
        self.store = Store()
        self.theme = dict(self.store.settings["theme"])
        saved = self.store.settings["preset"]
        self.last_preset = saved if saved in PRESETS else DEFAULT_PRESET
        self.charts, self.trees, self.combos, self.theme_hooks = [], [], [], []
        self.pending_sets = []
        self._reco = None
        self.pack(fill="both", expand=True)

        self.build_header()
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, pady=(12, 0))
        self.build_workout_tab()
        self.build_log_tab()
        self.build_progress_tab()
        self.build_muscle_tab()
        self.build_exercises_tab()
        self.build_history_tab()
        self.build_settings_tab()

        self.apply_theme()
        self.refresh_all()
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.refresh_all())

    # ---------------- factories
    def combo(self, parent, var, values=(), width=24):
        cb = ttk.Combobox(parent, textvariable=var, values=list(values), state="readonly", width=width)
        self.combos.append(cb)
        return cb

    def chart(self, parent, **kw):
        c = Chart(parent, self.theme, **kw)
        self.charts.append(c)
        return c

    def make_tree(self, parent, cols, height=8):
        """cols: [(id, title, width, anchor)] -> (container, tree) with a scrollbar."""
        wrap = ttk.Frame(parent, style="CardBody.TFrame")
        tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings", height=height)
        for cid, title, w, anchor in cols:
            tree.heading(cid, text=title)
            tree.column(cid, width=w, anchor=anchor)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.trees.append(tree)
        return wrap, tree

    @staticmethod
    def tree_insert(tree, values, iid=None, tags=()):
        stripe = "even" if len(tree.get_children()) % 2 == 0 else "odd"
        kw = {"iid": iid} if iid is not None else {}
        tree.insert("", "end", values=values, tags=(stripe,) + tuple(tags), **kw)

    def u(self):
        return self.store.unit

    # ---------------- theme engine
    def apply_theme(self):
        t, s = self.theme, self.style
        on_acc = contrast(t["accent"])
        f_base, f_bold = (UI_FONT, 10), (UI_FONT, 10, "bold")
        self.root.configure(bg=t["bg"])

        s.configure(".", background=t["bg"], foreground=t["text"], fieldbackground=t["surface2"],
                    bordercolor=t["border"], lightcolor=t["border"], darkcolor=t["border"],
                    troughcolor=t["surface2"], focuscolor=t["surface"], insertcolor=t["text"], font=f_base)

        # frames
        s.configure("TFrame", background=t["bg"])
        s.configure("Card.TFrame", background=t["surface"], relief="solid", borderwidth=1,
                    bordercolor=t["border"], lightcolor=t["border"], darkcolor=t["border"])
        s.configure("CardBody.TFrame", background=t["surface"], relief="flat", borderwidth=0)

        # labels
        s.configure("TLabel", background=t["bg"], foreground=t["text"])
        s.configure("Muted.TLabel", foreground=t["muted"])
        s.configure("Title.TLabel", font=(UI_FONT, 19, "bold"))
        s.configure("Card.TLabel", background=t["surface"])
        s.configure("CardMuted.TLabel", background=t["surface"], foreground=t["muted"])
        s.configure("CardTitle.TLabel", background=t["surface"], font=(UI_FONT, 12, "bold"))
        s.configure("TileValue.TLabel", background=t["surface"], foreground=t["accent"],
                    font=(UI_FONT, 17, "bold"))
        for name, colour in (("Good", t["good"]), ("Accent", t["accent"]), ("Warn", t["warn"]),
                             ("Bad", t["bad"]), ("Neutral", t["surface2"])):
            fg = t["muted"] if name == "Neutral" else contrast(colour)
            s.configure(f"Badge{name}.TLabel", background=colour, foreground=fg,
                        font=(UI_FONT, 8, "bold"), padding=(9, 3))

        # check / radio buttons
        for base in ("TCheckbutton", "TRadiobutton"):
            for prefix, bg in (("", t["bg"]), ("Card.", t["surface"])):
                s.configure(prefix + base, background=bg, foreground=t["text"],
                            indicatorbackground=t["surface2"], indicatorforeground=t["accent"],
                            indicatorcolor=t["surface2"], focuscolor=bg)
                s.map(prefix + base, background=[("active", bg)],
                      indicatorbackground=[("selected", t["accent"]), ("!selected", t["surface2"])],
                      indicatorcolor=[("selected", t["accent"]), ("!selected", t["surface2"])])

        # buttons
        s.configure("TButton", background=t["surface2"], foreground=t["text"], bordercolor=t["border"],
                    lightcolor=t["surface2"], darkcolor=t["surface2"], padding=(12, 6), relief="flat",
                    focuscolor=t["surface2"])
        s.map("TButton", background=[("pressed", t["border"]), ("active", mix(t["surface2"], t["text"], 0.12))])
        hi = mix(t["accent"], "#ffffff", 0.14)
        lo = mix(t["accent"], "#000000", 0.2)
        s.configure("Accent.TButton", background=t["accent"], foreground=on_acc, bordercolor=t["accent"],
                    lightcolor=t["accent"], darkcolor=t["accent"], padding=(18, 9), font=f_bold,
                    focuscolor=t["accent"])
        s.map("Accent.TButton", background=[("pressed", lo), ("active", hi)],
              lightcolor=[("pressed", lo), ("active", hi)], darkcolor=[("pressed", lo), ("active", hi)],
              bordercolor=[("pressed", lo), ("active", hi)])
        s.configure("Danger.TButton", foreground=t["bad"])
        s.map("Danger.TButton", foreground=[("active", t["bad"])])
        s.configure("Step.TButton", padding=(10, 5), font=(UI_FONT, 12, "bold"))

        # inputs
        for w in ("TEntry", "TSpinbox"):
            s.configure(w, fieldbackground=t["surface2"], foreground=t["text"], insertcolor=t["text"],
                        bordercolor=t["border"], lightcolor=t["surface2"], darkcolor=t["surface2"],
                        arrowcolor=t["text"], padding=5, background=t["surface2"])
            s.map(w, bordercolor=[("focus", t["accent"])], lightcolor=[("focus", t["accent"])],
                  darkcolor=[("focus", t["accent"])], foreground=[("disabled", t["muted"])],
                  fieldbackground=[("disabled", t["bg"])])
        s.configure("TCombobox", fieldbackground=t["surface2"], background=t["surface2"],
                    foreground=t["text"], arrowcolor=t["text"], bordercolor=t["border"],
                    lightcolor=t["surface2"], darkcolor=t["surface2"], selectbackground=t["surface2"],
                    selectforeground=t["text"], padding=5)
        s.map("TCombobox", fieldbackground=[("readonly", t["surface2"])],
              foreground=[("readonly", t["text"])], background=[("active", t["border"]), ("readonly", t["surface2"])],
              bordercolor=[("focus", t["accent"])], selectbackground=[("readonly", t["surface2"])],
              selectforeground=[("readonly", t["text"])], arrowcolor=[("disabled", t["muted"])])
        self.root.option_add("*TCombobox*Listbox.background", t["surface2"])
        self.root.option_add("*TCombobox*Listbox.foreground", t["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", t["accent"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", on_acc)
        for cb in self.combos:  # already-created drop-downs need a direct update
            try:
                pd = cb.tk.call("ttk::combobox::PopdownWindow", str(cb))
                cb.tk.call(f"{pd}.f.l", "configure", "-background", t["surface2"], "-foreground", t["text"],
                           "-selectbackground", t["accent"], "-selectforeground", on_acc)
            except tk.TclError:
                pass

        # scrollbars
        s.configure("Vertical.TScrollbar", background=t["surface2"], troughcolor=t["bg"],
                    bordercolor=t["bg"], arrowcolor=t["text"], lightcolor=t["surface2"], darkcolor=t["surface2"])
        s.map("Vertical.TScrollbar", background=[("active", t["border"])])

        # notebook
        s.configure("TNotebook", background=t["bg"], borderwidth=0, bordercolor=t["bg"],
                    lightcolor=t["bg"], darkcolor=t["bg"], tabmargins=(0, 0, 0, 0))
        s.configure("TNotebook.Tab", background=t["surface"], foreground=t["muted"], padding=(16, 9),
                    borderwidth=0, font=f_bold, lightcolor=t["surface"], darkcolor=t["surface"],
                    bordercolor=t["bg"])
        s.map("TNotebook.Tab", background=[("selected", t["accent"]), ("active", t["surface2"])],
              foreground=[("selected", on_acc), ("active", t["text"])],
              lightcolor=[("selected", t["accent"])], darkcolor=[("selected", t["accent"])],
              bordercolor=[("selected", t["accent"])], expand=[("selected", (0, 0, 0, 0))])

        # tables
        s.configure("Treeview", background=t["surface"], fieldbackground=t["surface"],
                    foreground=t["text"], bordercolor=t["border"], lightcolor=t["surface"],
                    darkcolor=t["surface"], rowheight=29, borderwidth=0)
        s.map("Treeview", background=[("selected", t["accent"])], foreground=[("selected", on_acc)])
        s.configure("Treeview.Heading", background=t["surface2"], foreground=t["text"], relief="flat",
                    bordercolor=t["border"], lightcolor=t["surface2"], darkcolor=t["surface2"],
                    padding=(8, 7), font=f_bold)
        s.map("Treeview.Heading", background=[("active", t["border"])])
        for tree in self.trees:
            tree.tag_configure("even", background=t["surface"])
            tree.tag_configure("odd", background=mix(t["surface"], t["surface2"], 0.55))

        for c in self.charts:
            c.retheme(t)
        for hook in self.theme_hooks:
            hook()

    def apply_theme_all(self):
        self.apply_theme()
        self.refresh_all()

    # ---------------- header
    def build_header(self):
        h = ttk.Frame(self)
        h.pack(fill="x")
        left = ttk.Frame(h)
        left.pack(side="left")
        ttk.Label(left, text="Overload Tracker", style="Title.TLabel").pack(anchor="w")
        ttk.Label(left, text="Add reps, then add weight. Track every muscle.", style="Muted.TLabel").pack(anchor="w")
        right = ttk.Frame(h)
        right.pack(side="right")
        self.tile_days = Tile(right, "Training days this week")
        self.tile_sets = Tile(right, "Hard sets this week")
        self.tile_vol = Tile(right, "Volume this week")
        for tile in (self.tile_days, self.tile_sets, self.tile_vol):
            tile.pack(side="left", padx=(8, 0))

    def refresh_header(self):
        wk = week_start(date.today())
        sess = [s for s in self.store.sessions if week_start(parse_date(s["date"])) == wk]
        self.tile_days.set(str(len({s["date"] for s in sess})))
        self.tile_sets.set(str(sum(session_summary(s)["hard_sets"] for s in sess)))
        self.tile_vol.set(f"{sum(session_summary(s)['volume'] for s in sess):,.0f} {self.u()}")

    # ---------------- shared refresh
    def refresh_all(self):
        names = sorted(self.store.exercises)
        for cb in (self.log_ex_cb, self.prog_ex_cb):
            cb["values"] = names
        self.refresh_header()
        self.refresh_workouts()
        self.refresh_log_reco()
        self.refresh_progress()
        self.refresh_muscles()
        self.refresh_exercise_list()
        self.refresh_history()

    # ====================================================================
    # WORKOUT TAB
    # ====================================================================
    def build_workout_tab(self):
        f = ttk.Frame(self.nb, padding=(0, 12, 0, 0))
        self.nb.add(f, text="Workout")

        bar = Card(f, pad=10)
        bar.pack(fill="x")
        b = bar.body
        ttk.Label(b, text="Workout", style="CardMuted.TLabel").grid(row=0, column=0, sticky="w")
        self.wk_var = tk.StringVar()
        self.wk_cb = self.combo(b, self.wk_var, width=24)
        self.wk_cb.grid(row=1, column=0, padx=(0, 14))
        self.wk_cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_workouts())
        ttk.Label(b, text="Date (YYYY-MM-DD)", style="CardMuted.TLabel").grid(row=0, column=1, sticky="w")
        self.wk_date = tk.StringVar(value=date.today().isoformat())
        ttk.Entry(b, textvariable=self.wk_date, width=14).grid(row=1, column=1, padx=(0, 14))
        ttk.Button(b, text="New", command=lambda: self.edit_workout(True)).grid(row=1, column=2, padx=3)
        ttk.Button(b, text="Edit", command=lambda: self.edit_workout(False)).grid(row=1, column=3, padx=3)
        ttk.Button(b, text="Delete", style="Danger.TButton", command=self.delete_workout).grid(
            row=1, column=4, padx=3)

        hint = ttk.Label(f, style="Muted.TLabel", justify="left",
                         text="Sets and reps are pre-filled with today's overload target. Change the weight "
                              "(type it, use the - / + buttons, or press Up / Down), then save. Only change "
                              "reps or sets if you fell short, so your progression stays accurate.")
        hint.pack(fill="x", pady=(10, 8))
        autowrap(hint, f, pad=8)

        holder = ttk.Frame(f)
        holder.pack(fill="both", expand=True)
        self.wk_canvas = tk.Canvas(holder, highlightthickness=0, bg=self.theme["bg"])
        sb = ttk.Scrollbar(holder, orient="vertical", command=self.wk_canvas.yview)
        self.wk_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.wk_canvas.pack(side="left", fill="both", expand=True)
        self.wk_inner = ttk.Frame(self.wk_canvas)
        win = self.wk_canvas.create_window((0, 0), window=self.wk_inner, anchor="nw")
        self.wk_inner.bind("<Configure>",
                           lambda e: self.wk_canvas.configure(scrollregion=self.wk_canvas.bbox("all")))
        self.wk_canvas.bind("<Configure>", lambda e: self.wk_canvas.itemconfigure(win, width=e.width))
        self.theme_hooks.append(lambda: self.wk_canvas.configure(bg=self.theme["bg"]))

        def wheel(e):
            if self.nb.index(self.nb.select()) != 0:
                return
            if e.num == 5 or e.delta < 0:
                self.wk_canvas.yview_scroll(1, "units")
            elif e.num == 4 or e.delta > 0:
                self.wk_canvas.yview_scroll(-1, "units")
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind_all(ev, wheel, add="+")

        foot = ttk.Frame(f)
        foot.pack(fill="x", pady=(10, 0))
        ttk.Button(foot, text="Save workout", style="Accent.TButton", command=self.save_workout).pack(side="left")
        self.wk_rows = []
        self._wk_sig = None

    def refresh_workouts(self):
        names = list(self.store.workouts)
        self.wk_cb["values"] = names
        if self.wk_var.get() not in self.store.workouts:
            self.wk_var.set(names[0] if names else "")
        cur = self.wk_var.get()
        # Only rebuild when something relevant changed, so half-typed weights
        # are not wiped when you switch tabs.
        sig = (cur, tuple(self.store.workouts.get(cur, [])), len(self.store.sessions),
               self.u(), json.dumps(self.store.exercises, sort_keys=True))
        if sig != self._wk_sig:
            self._wk_sig = sig
            self.render_workout()

    @staticmethod
    def make_nudge(var, step):
        def nudge(sign):
            try:
                cur = float(var.get())
            except ValueError:
                cur = 0.0
            var.set(fmt(max(0.0, round(cur + sign * step, 2))))
        return nudge

    def render_workout(self):
        for w in self.wk_inner.winfo_children():
            w.destroy()
        self.wk_rows = []
        name = self.wk_var.get()
        exs = [e for e in self.store.workouts.get(name, []) if e in self.store.exercises]
        if not exs:
            ttk.Label(self.wk_inner, style="Muted.TLabel",
                      text="No workout yet. Click New to build one from your exercises.").pack(anchor="w", pady=24)
            return
        for ex_name in exs:
            ex = self.store.exercises[ex_name]
            sl = self.store.for_exercise(ex_name)
            r = recommend(ex, sl)
            card = Card(self.wk_inner, pad=12)
            card.pack(fill="x", pady=(0, 8), padx=(0, 6))
            body = card.body

            head = ttk.Frame(body, style="CardBody.TFrame")
            head.pack(fill="x")
            ttk.Label(head, text=ex_name, style="CardTitle.TLabel").pack(side="left")
            ttk.Label(head, text=ex["primary"], style="CardMuted.TLabel").pack(side="left", padx=10)
            label, style = KIND_BADGE[r["kind"]]
            ttk.Label(head, text=label, style=style).pack(side="right")

            txt = ttk.Label(body, text=reco_body(r), style="Card.TLabel", justify="left")
            txt.pack(fill="x", anchor="w", pady=(6, 0))
            autowrap(txt, body)
            if sl:
                last = sl[-1]
                ttk.Label(body, style="CardMuted.TLabel", text=f"Last ({last['date']}):  " + ", ".join(
                    f"{fmt(x['w'])} x {x['r']}" for x in last["sets"])).pack(anchor="w", pady=(2, 0))

            wv = tk.StringVar(value=fmt(r["weight"]) if r["weight"] is not None else "")
            sv, rv, pv = tk.StringVar(value=str(r["sets"])), tk.StringVar(value=str(r["reps"])), tk.StringVar()
            skip = tk.BooleanVar(value=False)
            nudge = self.make_nudge(wv, ex["increment"])

            ctrl = ttk.Frame(body, style="CardBody.TFrame")
            ctrl.pack(anchor="w", pady=(10, 0))
            ttk.Label(ctrl, text=f"Weight ({self.u()})", style="CardMuted.TLabel").grid(
                row=0, column=0, columnspan=3, sticky="w")
            ttk.Button(ctrl, text="\u2212", style="Step.TButton", width=3,
                       command=lambda n=nudge: n(-1)).grid(row=1, column=0)
            went = ttk.Entry(ctrl, textvariable=wv, width=7, justify="center", font=(UI_FONT, 13, "bold"))
            went.grid(row=1, column=1, padx=4)
            went.bind("<Up>", lambda e, n=nudge: n(1))
            went.bind("<Down>", lambda e, n=nudge: n(-1))
            ttk.Button(ctrl, text="+", style="Step.TButton", width=3,
                       command=lambda n=nudge: n(1)).grid(row=1, column=2)
            small = []
            for col, (lab, var) in enumerate((("Sets", sv), ("Reps", rv), ("RPE (optional)", pv)), start=4):
                ttk.Label(ctrl, text=lab, style="CardMuted.TLabel").grid(
                    row=0, column=col, sticky="w", padx=(18 if col == 4 else 8, 0))
                e = ttk.Entry(ctrl, textvariable=var, width=5 if col < 6 else 7, justify="center",
                              font=(UI_FONT, 12))
                e.grid(row=1, column=col, padx=(18 if col == 4 else 8, 0))
                small.append(e)
            fields = [went] + small

            def toggle(skip=skip, fields=fields):
                for e in fields:
                    e.state(["disabled"] if skip.get() else ["!disabled"])
            ttk.Checkbutton(ctrl, text="Skip today", variable=skip, style="Card.TCheckbutton",
                            command=toggle).grid(row=1, column=8, padx=(20, 0))
            self.wk_rows.append({"name": ex_name, "w": wv, "sets": sv, "reps": rv, "rpe": pv, "skip": skip})
        self.wk_canvas.yview_moveto(0)

    def save_workout(self):
        if not self.wk_rows:
            return messagebox.showinfo("Nothing to save", "Choose or create a workout first.")
        try:
            d = parse_date(self.wk_date.get().strip())
        except ValueError:
            return messagebox.showerror("Invalid date", "Use YYYY-MM-DD.")
        new_sessions = []
        for row in self.wk_rows:
            if row["skip"].get():
                continue
            try:
                w = float(row["w"].get())
                n, r = int(row["sets"].get()), int(row["reps"].get())
                rpe = float(row["rpe"].get()) if row["rpe"].get().strip() else None
            except ValueError:
                return messagebox.showerror("Invalid", f"{row['name']}: enter a weight (or tick Skip), "
                                                       "whole-number sets and reps, and a numeric RPE.")
            if w < 0 or n < 1 or r < 1 or (rpe is not None and not 1 <= rpe <= 10):
                return messagebox.showerror("Invalid", f"{row['name']}: check weight/sets/reps/RPE.")
            new_sessions.append({"date": d.isoformat(), "exercise": row["name"],
                                 "sets": [{"w": w, "r": r, "rpe": rpe} for _ in range(n)]})
        if not new_sessions:
            return messagebox.showinfo("Nothing to save", "Every exercise is marked Skip.")
        self.store.sessions.extend(new_sessions)
        self.store.save()
        self.refresh_all()
        messagebox.showinfo("Saved", f"Saved {len(new_sessions)} exercise(s) for {d.isoformat()}.\n"
                                     "Targets for next time are updated.")

    def edit_workout(self, new):
        old = None if new else self.wk_var.get()
        if not new and old not in self.store.workouts:
            return messagebox.showinfo("No workout", "Create a workout first.")
        t = self.theme
        win = tk.Toplevel(self.root)
        win.title("New workout" if new else f"Edit {old}")
        win.configure(bg=t["bg"])
        win.transient(self.root)
        win.grab_set()
        body = ttk.Frame(win, padding=14)
        body.pack(fill="both", expand=True)
        name_var = tk.StringVar(value="" if new else old)
        ttk.Label(body, text="Workout name", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Entry(body, textvariable=name_var, width=30).grid(row=1, column=0, columnspan=3,
                                                              sticky="w", pady=(0, 10))
        ttk.Label(body, text="All exercises", style="Muted.TLabel").grid(row=2, column=0, sticky="w")
        ttk.Label(body, text="In this workout (in order)", style="Muted.TLabel").grid(row=2, column=2, sticky="w")
        lb_kw = dict(height=14, width=28, exportselection=False, bg=t["surface"], fg=t["text"],
                     selectbackground=t["accent"], selectforeground=contrast(t["accent"]),
                     highlightthickness=1, highlightbackground=t["border"], highlightcolor=t["accent"],
                     relief="flat", borderwidth=0, activestyle="none", font=(UI_FONT, 10))
        all_lb = tk.Listbox(body, **lb_kw)
        sel_lb = tk.Listbox(body, **lb_kw)
        all_lb.grid(row=3, column=0)
        sel_lb.grid(row=3, column=2)
        for e in sorted(self.store.exercises):
            all_lb.insert("end", e)
        if not new:
            for e in self.store.workouts[old]:
                if e in self.store.exercises:
                    sel_lb.insert("end", e)

        def add():
            for i in all_lb.curselection():
                n = all_lb.get(i)
                if n not in sel_lb.get(0, "end"):
                    sel_lb.insert("end", n)

        def remove():
            for i in reversed(sel_lb.curselection()):
                sel_lb.delete(i)

        def move(delta):
            sel = sel_lb.curselection()
            if not sel:
                return
            i, j = sel[0], sel[0] + delta
            if 0 <= j < sel_lb.size():
                v = sel_lb.get(i)
                sel_lb.delete(i)
                sel_lb.insert(j, v)
                sel_lb.selection_set(j)

        mid = ttk.Frame(body)
        mid.grid(row=3, column=1, padx=10)
        for txt, cmd in (("Add \u2192", add), ("\u2190 Remove", remove),
                         ("\u2191 Up", lambda: move(-1)), ("\u2193 Down", lambda: move(1))):
            ttk.Button(mid, text=txt, command=cmd, width=10).pack(pady=3)
        all_lb.bind("<Double-Button-1>", lambda e: add())

        def save():
            nm = name_var.get().strip()
            items = list(sel_lb.get(0, "end"))
            if not nm or not items:
                return messagebox.showerror("Missing", "Give the workout a name and add at least one exercise.",
                                            parent=win)
            if nm in self.store.workouts and nm != old:
                return messagebox.showerror("Exists", "A workout with that name already exists.", parent=win)
            wk = {}
            for k, v in self.store.workouts.items():
                if k == old:
                    wk[nm] = items
                elif k != nm:
                    wk[k] = v
            wk.setdefault(nm, items)
            self.store.workouts = wk
            self.store.save()
            self.wk_var.set(nm)
            win.destroy()
            self.refresh_all()

        btns = ttk.Frame(body)
        btns.grid(row=4, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(btns, text="Save workout", style="Accent.TButton", command=save).pack(side="right")

    def delete_workout(self):
        n = self.wk_var.get()
        if n in self.store.workouts and messagebox.askyesno(
                "Delete workout", f"Delete the workout '{n}'? Your logged sessions are kept."):
            del self.store.workouts[n]
            self.store.save()
            self.refresh_all()

    # ====================================================================
    # LOG SINGLE EXERCISE TAB
    # ====================================================================
    def build_log_tab(self):
        f = ttk.Frame(self.nb, padding=(0, 12, 0, 0))
        self.nb.add(f, text="Log exercise")

        sel = Card(f, pad=10)
        sel.pack(fill="x")
        b = sel.body
        ttk.Label(b, text="Exercise", style="CardMuted.TLabel").grid(row=0, column=0, sticky="w")
        self.log_ex_var = tk.StringVar()
        self.log_ex_cb = self.combo(b, self.log_ex_var, width=30)
        self.log_ex_cb.grid(row=1, column=0, padx=(0, 14))
        self.log_ex_cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_log_reco())
        ttk.Label(b, text="Date (YYYY-MM-DD)", style="CardMuted.TLabel").grid(row=0, column=1, sticky="w")
        self.date_var = tk.StringVar(value=date.today().isoformat())
        ttk.Entry(b, textvariable=self.date_var, width=14).grid(row=1, column=1)

        reco = Card(f, "Next-session target")
        reco.pack(fill="x", pady=10)
        rb = reco.body
        self.log_badge = ttk.Label(rb, text="", style="BadgeNeutral.TLabel")
        self.reco_lbl = ttk.Label(rb, text="Select an exercise.", style="Card.TLabel", justify="left")
        self.reco_lbl.pack(fill="x", anchor="w", pady=(0, 0))
        autowrap(self.reco_lbl, rb)
        self.last_lbl = ttk.Label(rb, text="", style="CardMuted.TLabel", justify="left")
        self.last_lbl.pack(fill="x", anchor="w", pady=(4, 0))
        autowrap(self.last_lbl, rb)
        ttk.Button(rb, text="Fill sets from target", command=self.fill_from_target).pack(anchor="w", pady=(10, 0))

        sets = Card(f, "Sets")
        sets.pack(fill="both", expand=True)
        sb = sets.body
        entry = ttk.Frame(sb, style="CardBody.TFrame")
        entry.pack(fill="x")
        self.w_var, self.r_var, self.rpe_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        for i, (lab, var, w) in enumerate((("Weight", self.w_var, 9), ("Reps", self.r_var, 6),
                                           ("RPE (optional, 1-10)", self.rpe_var, 9))):
            ttk.Label(entry, text=lab, style="CardMuted.TLabel").grid(row=0, column=i, sticky="w", padx=(0, 10))
            e = ttk.Entry(entry, textvariable=var, width=w)
            e.grid(row=1, column=i, padx=(0, 10))
            e.bind("<Return>", lambda ev: self.add_set())
        ttk.Button(entry, text="Add set", command=self.add_set).grid(row=1, column=3, padx=4)
        ttk.Button(entry, text="Remove selected", command=self.remove_set).grid(row=1, column=4, padx=4)

        wrap, self.set_tree = self.make_tree(sb, [("n", "Set", 60, "center"), ("w", "Weight", 100, "center"),
                                                  ("r", "Reps", 80, "center"), ("rpe", "RPE", 80, "center"),
                                                  ("e1", "Est. 1RM", 100, "center")], height=6)
        wrap.pack(fill="both", expand=True, pady=10)
        ttk.Button(sb, text="Save session", style="Accent.TButton", command=self.save_session).pack(anchor="w")

    def refresh_log_reco(self):
        name = self.log_ex_var.get()
        if name not in self.store.exercises:
            self.reco_lbl.config(text="Select an exercise.")
            self.last_lbl.config(text="")
            self.log_badge.pack_forget()
            self._reco = None
            return
        sl = self.store.for_exercise(name)
        r = recommend(self.store.exercises[name], sl)
        label, style = KIND_BADGE[r["kind"]]
        self.log_badge.config(text=label, style=style)
        self.log_badge.pack(anchor="w", pady=(0, 6), before=self.reco_lbl)
        self.reco_lbl.config(text=reco_body(r) + f"  (weights in {self.u()})")
        if sl:
            last = sl[-1]
            s = ", ".join(f"{fmt(x['w'])}x{x['r']}" for x in last["sets"])
            sm = session_summary(last)
            self.last_lbl.config(text=f"Last ({last['date']}): {s}   |   est. 1RM {sm['best_e1rm']:.1f}   |   "
                                      f"volume {sm['volume']:.0f}")
        else:
            self.last_lbl.config(text="")
        self._reco = r

    def fill_from_target(self):
        r = self._reco
        if not r or r["weight"] is None:
            messagebox.showinfo("No target", "Log a first session to generate targets.")
            return
        self.pending_sets = [{"w": r["weight"], "r": r["reps"], "rpe": None} for _ in range(r["sets"])]
        self.redraw_pending()

    def add_set(self):
        try:
            w = float(self.w_var.get())
            r = int(self.r_var.get())
            rpe = float(self.rpe_var.get()) if self.rpe_var.get().strip() else None
        except ValueError:
            return messagebox.showerror("Invalid", "Weight must be a number, reps a whole number.")
        if w < 0 or r <= 0 or (rpe is not None and not 1 <= rpe <= 10):
            return messagebox.showerror("Invalid", "Check weight/reps/RPE values.")
        self.pending_sets.append({"w": w, "r": r, "rpe": rpe})
        self.r_var.set("")
        self.redraw_pending()

    def remove_set(self):
        sel = self.set_tree.selection()
        if sel:
            idx = sorted((self.set_tree.index(i) for i in sel), reverse=True)
            for i in idx:
                del self.pending_sets[i]
            self.redraw_pending()

    def redraw_pending(self):
        self.set_tree.delete(*self.set_tree.get_children())
        for i, s in enumerate(self.pending_sets, 1):
            self.tree_insert(self.set_tree, (
                i, fmt(s["w"]), s["r"], fmt(s["rpe"]) if s["rpe"] else "-", f"{e1rm(s['w'], s['r']):.1f}"))

    def save_session(self):
        name = self.log_ex_var.get()
        if name not in self.store.exercises:
            return messagebox.showerror("Missing", "Choose an exercise first.")
        if not self.pending_sets:
            return messagebox.showerror("Missing", "Add at least one set.")
        try:
            d = parse_date(self.date_var.get().strip())
        except ValueError:
            return messagebox.showerror("Invalid date", "Use YYYY-MM-DD.")
        self.store.sessions.append({"date": d.isoformat(), "exercise": name,
                                    "sets": list(self.pending_sets)})
        self.store.save()
        self.pending_sets = []
        self.redraw_pending()
        self.refresh_all()
        target = self._reco["text"] if self._reco else ""
        messagebox.showinfo("Saved", f"Session saved. Next target:\n\n{target}")

    # ====================================================================
    # EXERCISE PROGRESS TAB
    # ====================================================================
    def build_progress_tab(self):
        f = ttk.Frame(self.nb, padding=(0, 12, 0, 0))
        self.nb.add(f, text="Exercise progress")
        top = Card(f, pad=10)
        top.pack(fill="x")
        row = top.body
        ttk.Label(row, text="Exercise", style="CardMuted.TLabel").pack(side="left")
        self.prog_ex_var = tk.StringVar()
        self.prog_ex_cb = self.combo(row, self.prog_ex_var, width=30)
        self.prog_ex_cb.pack(side="left", padx=10)
        self.prog_ex_cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_progress())
        self.metric = tk.StringVar(value="e1rm")
        for txt, val in (("Est. 1RM", "e1rm"), ("Volume", "volume"), ("Top weight", "top_weight")):
            ttk.Radiobutton(row, text=txt, value=val, variable=self.metric, style="Card.TRadiobutton",
                            command=self.refresh_progress).pack(side="left", padx=8)

        tiles = ttk.Frame(f)
        tiles.pack(fill="x", pady=10)
        self.p_tiles = [Tile(tiles, c) for c in ("Sessions", "Latest est. 1RM", "Change since first",
                                                  "Best est. 1RM (PR)")]
        for i, tile in enumerate(self.p_tiles):
            tile.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 8, 0))

        self.prog_chart = self.chart(f, height=250)
        self.prog_chart.pack(fill="both", expand=True)
        info = Card(f, pad=12)
        info.pack(fill="x", pady=(10, 0))
        self.prog_stats = ttk.Label(info.body, text="", style="Card.TLabel", justify="left")
        self.prog_stats.pack(fill="x", anchor="w")
        autowrap(self.prog_stats, info.body)

    def refresh_progress(self):
        name = self.prog_ex_var.get()
        if name not in self.store.exercises:
            self.prog_chart.line("Select an exercise", [])
            self.prog_stats.config(text="")
            for tile in self.p_tiles:
                tile.set("-")
            return
        sl = self.store.for_exercise(name)
        m = self.metric.get()
        label = {"e1rm": "Estimated 1RM", "volume": "Volume (weight x reps)", "top_weight": "Top set weight"}[m]
        key = {"e1rm": "best_e1rm", "volume": "volume", "top_weight": "top_weight"}[m]
        pts = [(parse_date(s["date"]).strftime("%d %b"), session_summary(s)[key]) for s in sl]
        self.prog_chart.line(f"{name}: {label} ({self.u()})", pts, ylabel=self.u())
        if not sl:
            self.prog_stats.config(text="No sessions logged for this exercise yet.")
            for tile in self.p_tiles:
                tile.set("-")
            return
        sm = [session_summary(s) for s in sl]
        first, latest = sm[0]["best_e1rm"], sm[-1]["best_e1rm"]
        change = (latest / first - 1) * 100 if first else 0
        self.p_tiles[0].set(str(len(sl)))
        self.p_tiles[1].set(f"{latest:.1f}")
        self.p_tiles[2].set(f"{change:+.1f}%")
        self.p_tiles[3].set(f"{max(x['best_e1rm'] for x in sm):.1f}")
        trend = exercise_trend(sl, date.today())
        t_txt = f"{trend:+.1f}% (last 28 days vs. the 28 before)" if trend is not None else "n/a"
        self.prog_stats.config(text=(
            f"Heaviest set: {fmt(max(x['top_weight'] for x in sm))} {self.u()}     "
            f"Best session volume: {max(x['volume'] for x in sm):.0f}     Recent strength trend: {t_txt}\n"
            f"Next target: {recommend(self.store.exercises[name], sl)['text']}"))

    # ====================================================================
    # MUSCLE GROUPS TAB
    # ====================================================================
    def build_muscle_tab(self):
        f = ttk.Frame(self.nb, padding=(0, 12, 0, 0))
        self.nb.add(f, text="Muscle groups")
        card = Card(f, pad=10)
        card.pack(fill="x")
        wrap, self.m_tree = self.make_tree(card.body, [
            ("m", "Muscle", 120, "w"), ("this", "Sets this week", 120, "center"),
            ("avg", "Avg sets / week (4w)", 150, "center"), ("vol", "Volume (4w)", 120, "center"),
            ("trend", "Strength trend (28d)", 160, "center")], height=11)
        wrap.pack(fill="x")
        self.m_tree.bind("<<TreeviewSelect>>", lambda e: self.draw_muscle_charts())

        def tags():
            self.m_tree.tag_configure("low", foreground=self.theme["warn"])
            self.m_tree.tag_configure("good", foreground=self.theme["good"])
            self.m_tree.tag_configure("high", foreground=self.theme["bad"])
        self.theme_hooks.append(tags)

        self.m_hint = ttk.Label(f, text="", style="Muted.TLabel", justify="left")
        self.m_hint.pack(fill="x", pady=8)
        autowrap(self.m_hint, f, pad=8)
        charts = ttk.Frame(f)
        charts.pack(fill="both", expand=True)
        self.m_bar = self.chart(charts, height=200)
        self.m_bar.pack(side="left", fill="both", expand=True, padx=(0, 5))
        self.m_line = self.chart(charts, height=200)
        self.m_line.pack(side="left", fill="both", expand=True, padx=(5, 0))

    def set_range(self):
        return self.store.settings["set_low"], self.store.settings["set_high"]

    def refresh_muscles(self):
        lo, hi = self.set_range()
        self.m_hint.config(text=f"Weekly hard sets: {lo}-{hi} is your target range (change it in Settings). "
                                "Amber = below, green = in range, red = above. Select a muscle to see its charts.")
        sel = self.m_tree.selection()
        sel_name = sel[0] if sel else None
        self.m_tree.delete(*self.m_tree.get_children())
        today = date.today()
        this_wk = week_start(today)
        ws, wv = self.store.weekly_sets(), self.store.weekly_volume()
        for m in MUSCLES:
            this = ws[m].get(this_wk, 0)
            last4 = [this_wk - timedelta(weeks=i) for i in range(4)]
            avg = sum(ws[m].get(w, 0) for w in last4) / 4
            vol = sum(wv[m].get(w, 0) for w in last4)
            tr = self.store.muscle_trend(m, today)
            tag = "low" if avg < lo else ("good" if avg <= hi else "high")
            self.tree_insert(self.m_tree, (m, fmt(round(this, 1)), f"{avg:.1f}", f"{vol:.0f}",
                                           f"{tr:+.1f}%" if tr is not None else "n/a"), iid=m, tags=(tag,))
        if sel_name in MUSCLES:
            self.m_tree.selection_set(sel_name)
        self.draw_muscle_charts()

    def draw_muscle_charts(self):
        sel = self.m_tree.selection()
        if not sel:
            self.m_bar.bars("Select a muscle group", [])
            self.m_line.line("Select a muscle group", [])
            return
        m = sel[0]
        this_wk = week_start(date.today())
        weeks = [this_wk - timedelta(weeks=i) for i in range(11, -1, -1)]
        ws = self.store.weekly_sets()[m]
        self.m_bar.bars(f"{m}: weekly hard sets", [(w.strftime("%d/%m"), ws.get(w, 0)) for w in weeks],
                        bands=self.set_range())
        idx = [(wk.strftime("%d/%m"), v) for wk, v in self.store.muscle_strength_index(m) if wk >= weeks[0]]
        self.m_line.line(f"{m}: strength index (100 = first log)", idx, color_key="accent")

    # ====================================================================
    # EXERCISES TAB
    # ====================================================================
    def build_exercises_tab(self):
        f = ttk.Frame(self.nb, padding=(0, 12, 0, 0))
        self.nb.add(f, text="Exercises")
        card = Card(f, pad=10)
        card.pack(fill="both", expand=True)
        wrap, self.ex_tree = self.make_tree(card.body, [
            ("n", "Exercise", 210, "w"), ("p", "Primary", 100, "center"), ("s", "Secondary", 180, "center"),
            ("rr", "Rep range", 90, "center"), ("ns", "Sets", 60, "center"), ("inc", "Increment", 90, "center")],
            height=10)
        wrap.pack(fill="both", expand=True)
        self.ex_tree.bind("<<TreeviewSelect>>", self.load_exercise_form)

        form = Card(f, "Add / edit exercise")
        form.pack(fill="x", pady=(10, 0))
        fb = form.body
        self.fv = {"name": tk.StringVar(), "primary": tk.StringVar(), "secondary": tk.StringVar(),
                   "lo": tk.StringVar(value="8"), "hi": tk.StringVar(value="12"),
                   "sets": tk.StringVar(value="3"), "inc": tk.StringVar(value="2.5")}

        def lab(text, col):
            ttk.Label(fb, text=text, style="CardMuted.TLabel").grid(row=0, column=col, sticky="w", padx=(0, 8))
        lab("Name", 0)
        ttk.Entry(fb, textvariable=self.fv["name"], width=24).grid(row=1, column=0, padx=(0, 8))
        lab("Primary muscle", 1)
        self.combo(fb, self.fv["primary"], MUSCLES, width=12).grid(row=1, column=1, padx=(0, 8))
        lab("Secondary (comma separated)", 2)
        ttk.Entry(fb, textvariable=self.fv["secondary"], width=24).grid(row=1, column=2, padx=(0, 8))
        for i, (text, key, w) in enumerate((("Rep min", "lo", 6), ("Rep max", "hi", 6),
                                            ("Sets", "sets", 6), ("Increment", "inc", 8)), start=3):
            lab(text, i)
            ttk.Entry(fb, textvariable=self.fv[key], width=w).grid(row=1, column=i, padx=(0, 8))
        btns = ttk.Frame(fb, style="CardBody.TFrame")
        btns.grid(row=2, column=0, columnspan=7, sticky="w", pady=(12, 0))
        ttk.Button(btns, text="Save exercise", style="Accent.TButton", command=self.save_exercise).pack(side="left")
        ttk.Button(btns, text="Delete selected", style="Danger.TButton",
                   command=self.delete_exercise).pack(side="left", padx=8)
        note = ttk.Label(fb, style="CardMuted.TLabel", justify="left",
                         text="Rep range and increment drive the progression: add reps until the top of the "
                              "range on every set, then add the increment.")
        note.grid(row=3, column=0, columnspan=7, sticky="w", pady=(10, 0))

    def refresh_exercise_list(self):
        self.ex_tree.delete(*self.ex_tree.get_children())
        for n in sorted(self.store.exercises):
            e = self.store.exercises[n]
            self.tree_insert(self.ex_tree, (
                n, e["primary"], ", ".join(e.get("secondary", [])),
                f"{e['rep_min']}-{e['rep_max']}", e["sets"], fmt(e["increment"])), iid=n)

    def load_exercise_form(self, _=None):
        sel = self.ex_tree.selection()
        if not sel:
            return
        n = sel[0]
        e = self.store.exercises[n]
        self.fv["name"].set(n)
        self.fv["primary"].set(e["primary"])
        self.fv["secondary"].set(", ".join(e.get("secondary", [])))
        self.fv["lo"].set(str(e["rep_min"]))
        self.fv["hi"].set(str(e["rep_max"]))
        self.fv["sets"].set(str(e["sets"]))
        self.fv["inc"].set(fmt(e["increment"]))

    def save_exercise(self):
        name = self.fv["name"].get().strip()
        pri = self.fv["primary"].get()
        if not name or pri not in MUSCLES:
            return messagebox.showerror("Missing", "Enter a name and choose a primary muscle.")
        try:
            lo, hi = int(self.fv["lo"].get()), int(self.fv["hi"].get())
            sets, inc = int(self.fv["sets"].get()), float(self.fv["inc"].get())
        except ValueError:
            return messagebox.showerror("Invalid", "Rep range, sets and increment must be numbers.")
        if not (1 <= lo < hi) or sets < 1 or inc <= 0:
            return messagebox.showerror("Invalid", "Need rep min < rep max, sets >= 1, increment > 0.")
        sec = [s.strip().title() for s in self.fv["secondary"].get().split(",") if s.strip()]
        bad = [s for s in sec if s not in MUSCLES]
        if bad:
            return messagebox.showerror("Unknown muscle", f"Not recognised: {', '.join(bad)}\n"
                                                           f"Valid: {', '.join(MUSCLES)}")
        self.store.exercises[name] = {"primary": pri, "secondary": [s for s in sec if s != pri],
                                      "rep_min": lo, "rep_max": hi, "sets": sets, "increment": inc}
        self.store.save()
        self.refresh_all()

    def delete_exercise(self):
        sel = self.ex_tree.selection()
        if not sel:
            return
        n = sel[0]
        used = sum(1 for s in self.store.sessions if s["exercise"] == n)
        if not messagebox.askyesno("Delete", f"Delete '{n}'" +
                                   (f" and its {used} logged sessions?" if used else "?")):
            return
        del self.store.exercises[n]
        for k in self.store.workouts:
            self.store.workouts[k] = [e for e in self.store.workouts[k] if e != n]
        self.store.sessions = [s for s in self.store.sessions if s["exercise"] != n]
        self.store.save()
        self.refresh_all()

    # ====================================================================
    # HISTORY TAB
    # ====================================================================
    def build_history_tab(self):
        f = ttk.Frame(self.nb, padding=(0, 12, 0, 0))
        self.nb.add(f, text="History")
        card = Card(f, pad=10)
        card.pack(fill="both", expand=True)
        wrap, self.h_tree = self.make_tree(card.body, [
            ("d", "Date", 100, "center"), ("e", "Exercise", 200, "w"), ("s", "Sets (weight x reps)", 340, "w"),
            ("v", "Volume", 90, "center"), ("x", "Est. 1RM", 90, "center")], height=14)
        wrap.pack(fill="both", expand=True)
        ttk.Button(f, text="Delete selected session", style="Danger.TButton",
                   command=self.delete_session).pack(anchor="w", pady=(10, 0))

    def refresh_history(self):
        self.h_tree.delete(*self.h_tree.get_children())
        order = sorted(range(len(self.store.sessions)),
                       key=lambda i: self.store.sessions[i]["date"], reverse=True)
        for i in order:
            s = self.store.sessions[i]
            sm = session_summary(s)
            self.tree_insert(self.h_tree, (
                s["date"], s["exercise"], ", ".join(f"{fmt(x['w'])} x {x['r']}" for x in s["sets"]),
                f"{sm['volume']:.0f}", f"{sm['best_e1rm']:.1f}"), iid=str(i))

    def delete_session(self):
        sel = self.h_tree.selection()
        if sel and messagebox.askyesno("Delete", "Delete this session?"):
            del self.store.sessions[int(sel[0])]
            self.store.save()
            self.refresh_all()

    # ====================================================================
    # SETTINGS TAB
    # ====================================================================
    def build_settings_tab(self):
        f = ttk.Frame(self.nb, padding=(0, 12, 0, 0))
        self.nb.add(f, text="Settings")
        cols = ttk.Frame(f)
        cols.pack(fill="both", expand=True)
        cols.columnconfigure(0, weight=3, uniform="s")
        cols.columnconfigure(1, weight=2, uniform="s")

        # ---- colours
        left = Card(cols, "Colors")
        left.grid(row=0, column=0, sticky="new", padx=(0, 8))
        b = left.body
        top = ttk.Frame(b, style="CardBody.TFrame")
        top.pack(fill="x", pady=(0, 10))
        ttk.Label(top, text="Preset", style="Card.TLabel").pack(side="left")
        saved = self.store.settings["preset"]
        self.preset_var = tk.StringVar(value=saved)
        cb = self.combo(top, self.preset_var, list(PRESETS), width=16)
        cb.pack(side="left", padx=10)
        cb.bind("<<ComboboxSelected>>", lambda e: self.apply_preset(self.preset_var.get()))
        ttk.Button(top, text="Reset colors", command=lambda: self.apply_preset(self.last_preset)).pack(side="left")

        grid = ttk.Frame(b, style="CardBody.TFrame")
        grid.pack(fill="x")
        self.color_widgets = {}
        for i, (key, label) in enumerate(THEME_KEYS):
            ttk.Label(grid, text=label, style="Card.TLabel").grid(row=i, column=0, sticky="w", pady=4)
            sw = tk.Label(grid, width=6, relief="solid", bd=1, cursor="hand2")
            sw.grid(row=i, column=1, padx=12, pady=4)
            sw.bind("<Button-1>", lambda e, k=key: self.pick_color(k))
            var = tk.StringVar()
            ent = ttk.Entry(grid, textvariable=var, width=10)
            ent.grid(row=i, column=2, pady=4)
            ent.bind("<Return>", lambda e, k=key, v=var: self.set_color(k, v.get()))
            ent.bind("<FocusOut>", lambda e, k=key, v=var: self.set_color(k, v.get()))
            self.color_widgets[key] = (sw, var)
        note = ttk.Label(b, style="CardMuted.TLabel", justify="left",
                         text="Click a swatch to pick a color, or type a hex code like #3b82f6 and press Enter. "
                              "Text on the accent color picks black or white automatically. "
                              "Changes apply instantly and are saved.")
        note.pack(fill="x", pady=(12, 0))
        autowrap(note, b)
        self.theme_hooks.append(self.refresh_color_widgets)

        # ---- general
        right = Card(cols, "General")
        right.grid(row=0, column=1, sticky="new", padx=(8, 0))
        g = right.body
        ttk.Label(g, text="Weight unit", style="Card.TLabel").grid(row=0, column=0, sticky="w", pady=6)
        self.unit_var = tk.StringVar(value=self.store.unit)
        ucb = self.combo(g, self.unit_var, ["kg", "lb"], width=6)
        ucb.grid(row=0, column=1, sticky="w", padx=12)
        ucb.bind("<<ComboboxSelected>>", self.change_unit)

        ttk.Label(g, text="Weekly sets target: low", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Label(g, text="Weekly sets target: high", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=6)
        self.low_var = tk.StringVar(value=str(self.store.settings["set_low"]))
        self.high_var = tk.StringVar(value=str(self.store.settings["set_high"]))
        for row, var in ((1, self.low_var), (2, self.high_var)):
            sp = ttk.Spinbox(g, from_=1, to=60, width=6, textvariable=var, command=self.commit_range)
            sp.grid(row=row, column=1, sticky="w", padx=12)
            sp.bind("<Return>", lambda e: self.commit_range())
            sp.bind("<FocusOut>", lambda e: self.commit_range())
        info = ttk.Label(g, style="CardMuted.TLabel", justify="left",
                         text="The weekly sets target colors the Muscle groups table and chart. "
                              "Changing the unit only changes labels; existing numbers are not converted.\n\n"
                              f"Data file:\n{DATA_FILE}")
        info.grid(row=3, column=0, columnspan=2, sticky="w", pady=(14, 0))
        autowrap(info, g)

    def refresh_color_widgets(self):
        for key, (sw, var) in self.color_widgets.items():
            sw.configure(bg=self.theme[key])
            var.set(self.theme[key])

    def apply_preset(self, name):
        if name not in PRESETS:
            return
        self.last_preset = name
        self.theme = dict(PRESETS[name])
        self.preset_var.set(name)
        self.store.settings.update(preset=name, theme=dict(self.theme))
        self.store.save()
        self.apply_theme_all()

    def pick_color(self, key):
        label = dict(THEME_KEYS)[key]
        _, hx = colorchooser.askcolor(color=self.theme[key], title=f"Pick color: {label}", parent=self.root)
        if hx:
            self.set_color(key, hx)

    def set_color(self, key, value):
        value = value.strip()
        if not value.startswith("#"):
            value = "#" + value
        if not HEX_RE.match(value):
            self.color_widgets[key][1].set(self.theme[key])  # revert bad input
            return
        value = value.lower()
        if value == self.theme[key].lower():
            return
        self.theme[key] = value
        self.preset_var.set("Custom")
        self.store.settings.update(preset="Custom", theme=dict(self.theme))
        self.store.save()
        self.apply_theme_all()

    def change_unit(self, _=None):
        self.store.unit = self.unit_var.get()
        self.store.save()
        self.refresh_all()

    def commit_range(self):
        try:
            lo, hi = int(self.low_var.get()), int(self.high_var.get())
        except ValueError:
            lo = hi = None
        if lo is None or not 1 <= lo < hi:
            self.low_var.set(str(self.store.settings["set_low"]))
            self.high_var.set(str(self.store.settings["set_high"]))
            return
        if (lo, hi) != (self.store.settings["set_low"], self.store.settings["set_high"]):
            self.store.settings.update(set_low=lo, set_high=hi)
            self.store.save()
            self.refresh_muscles()


def main():
    root = tk.Tk()
    root.title("Progressive Overload Tracker")
    root.geometry("1040x800")
    root.minsize(940, 700)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()