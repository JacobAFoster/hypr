"""
Data store: loading, migrating, saving and changing the user's data.
No tkinter in here, so it can be tested without a display.

DATA FILE (version 2)
---------------------
{
  "version": 2,
  "unit": "kg" | "lb",
  "settings": {preset, theme, set_low, set_high, body_weight},
  "exercises": {name: {primary, secondary, rep_min, rep_max, sets, increment,
                       bodyweight, archived}},
  "workouts": {name: [exercise names]},
  "sessions": [{id, date, exercise, workout, notes,
                sets: [{w, r, rpe, type}]}]        # type: working | warmup | drop
}

SAFETY
------
* Saves are atomic (write a temp file, then os.replace), so a crash mid-save can
  never leave a half-written data file.
* The previous good file is kept as <file>.bak on every save.
* A file that can't be read is moved aside (<file>.corrupt-<time>.json), never
  overwritten. The app then tries the .bak copy before starting fresh.
* Before a migration, a bulk unit conversion or a permanent delete, the data file
  is copied to <file>.pre-migrate.bak / .pre-convert.bak / .pre-delete.bak.
"""

import json
import os
import shutil
import uuid
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from core import (DEFAULT_EXERCISES, DEFAULT_WORKOUTS, MUSCLES, SET_TYPES, UNITS,
                  convert_body_weight, convert_increment, convert_weight, exercise_trend,
                  fmt_set, parse_date, recommend, session_summary, week_start)
from theme import DEFAULT_PRESET, HEX_RE, PRESETS

DATA_FILE = Path.home() / ".progressive_overload_data.json"
DATA_VERSION = 2


# --------------------------------------------------------------------------
# Cleaning / migration (pure functions)
# --------------------------------------------------------------------------
def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def clean_exercise(e):
    """Return a valid exercise dict (with v2 fields filled in) or None if unusable."""
    if not isinstance(e, dict):
        return None
    try:
        primary = e["primary"]
        lo, hi, sets = int(e["rep_min"]), int(e["rep_max"]), int(e["sets"])
        inc = float(e["increment"])
    except (KeyError, TypeError, ValueError):
        return None
    if primary not in MUSCLES or not (1 <= lo < hi) or sets < 1 or not inc > 0:
        return None
    sec = e.get("secondary", [])
    sec = [m for m in sec if m in MUSCLES and m != primary] if isinstance(sec, list) else []
    return {"primary": primary, "secondary": sec, "rep_min": lo, "rep_max": hi, "sets": sets,
            "increment": inc, "bodyweight": bool(e.get("bodyweight", False)),
            "archived": bool(e.get("archived", False))}


def clean_set(s):
    if not isinstance(s, dict) or not _is_num(s.get("w")):
        return None
    try:
        r = int(s["r"])
    except (KeyError, TypeError, ValueError):
        return None
    if r < 1:
        return None
    rpe = s.get("rpe")
    rpe = float(rpe) if _is_num(rpe) else None
    typ = s.get("type")
    return {"w": float(s["w"]), "r": r, "rpe": rpe, "type": typ if typ in SET_TYPES else "working"}


def clean_session(s):
    if not isinstance(s, dict):
        return None
    try:
        parse_date(s["date"])
        name = s["exercise"]
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(name, str) or not isinstance(s.get("sets"), list):
        return None
    sets = [c for c in (clean_set(x) for x in s["sets"]) if c]
    if not sets:
        return None
    wk = s.get("workout")
    notes = s.get("notes")
    return {"id": s.get("id") if isinstance(s.get("id"), str) and s.get("id") else None,
            "date": s["date"], "exercise": name,
            "workout": wk if isinstance(wk, str) and wk else None,
            "notes": notes if isinstance(notes, str) else "", "sets": sets}


def merge_settings(saved):
    """Fill in anything missing or invalid so old data files keep working."""
    out = {"preset": DEFAULT_PRESET, "theme": dict(PRESETS[DEFAULT_PRESET]),
           "set_low": 10, "set_high": 20, "body_weight": 0.0}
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
    bw = saved.get("body_weight")
    if _is_num(bw) and 0 <= bw <= 700:
        out["body_weight"] = float(bw)
    return out


def migrate(raw):
    """Turn any supported data file into a clean version-2 dict.
    Returns (clean, dropped, from_version). `dropped` counts entries that were
    unusable and had to be skipped. `clean['workouts']` is None if the file had none."""
    ver = raw.get("version", 1)
    ver = ver if isinstance(ver, int) else 1
    dropped = 0

    exercises = {}
    raw_ex = raw.get("exercises")
    for name, e in (raw_ex.items() if isinstance(raw_ex, dict) else []):
        ex = clean_exercise(e)
        if ex is None:
            dropped += 1
        else:
            exercises[str(name)] = ex

    sessions, seen = [], set()
    raw_sessions = raw.get("sessions")
    for s in (raw_sessions if isinstance(raw_sessions, list) else []):
        c = clean_session(s)
        if c is None:
            dropped += 1
            continue
        if not c["id"] or c["id"] in seen:  # missing or duplicated id -> mint a new one
            c["id"] = uuid.uuid4().hex[:12]
        seen.add(c["id"])
        sessions.append(c)

    workouts = None
    raw_w = raw.get("workouts")
    if isinstance(raw_w, dict):
        workouts = {str(n): [e for e in v if isinstance(e, str)] if isinstance(v, list) else []
                    for n, v in raw_w.items()}

    unit = raw.get("unit")
    return ({"unit": unit if unit in UNITS else "kg", "settings": merge_settings(raw.get("settings")),
             "exercises": exercises, "workouts": workouts, "sessions": sessions},
            dropped, ver)


def _read_json(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("top level of the data file is not an object")
    return data


# --------------------------------------------------------------------------
# Store
# --------------------------------------------------------------------------
class Store:
    def __init__(self, path=DATA_FILE):
        self.path = Path(path)
        self.on_error = None   # callable(message) set by the GUI to show save errors
        self.notice = None     # message for the user about something load() had to do
        self.exercises = {}
        self.sessions = []
        self.workouts = {}
        self.unit = "kg"
        self.settings = merge_settings({})
        self.load()

    # ---------------- files
    def _sibling(self, suffix):
        return self.path.with_name(self.path.name + suffix)

    def backup(self, tag):
        """Copy the current data file to <file>.<tag>.bak (silently skipped if impossible)."""
        try:
            if self.path.exists():
                shutil.copy2(self.path, self._sibling(f".{tag}.bak"))
        except OSError:
            pass

    def _move_aside(self):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        aside = self._sibling(f".corrupt-{stamp}.json")
        try:
            os.replace(self.path, aside)
        except OSError:
            try:
                shutil.copy2(self.path, aside)
            except OSError:
                return None
        return aside

    def default_workouts(self):
        return {n: [e for e in exs if e in self.exercises] for n, exs in DEFAULT_WORKOUTS.items()}

    def _apply(self, clean):
        self.unit = clean["unit"]
        self.settings = clean["settings"]
        self.exercises = clean["exercises"]
        self.sessions = clean["sessions"]
        self.workouts = clean["workouts"] if clean["workouts"] is not None else self.default_workouts()

    def _load_defaults(self):
        self.unit = "kg"
        self.settings = merge_settings({})
        self.sessions = []
        self.exercises = {}
        for name, (pri, sec, lo, hi, sets, inc) in DEFAULT_EXERCISES.items():
            self.exercises[name] = {"primary": pri, "secondary": list(sec), "rep_min": lo,
                                    "rep_max": hi, "sets": sets, "increment": inc,
                                    "bodyweight": False, "archived": False}
        self.workouts = self.default_workouts()

    def load(self):
        notes = []
        raw, restored, was_corrupt = None, False, False
        if self.path.exists():
            try:
                raw = _read_json(self.path)
            except (ValueError, OSError):  # JSONDecodeError and UnicodeDecodeError are ValueErrors
                was_corrupt = True
                aside = self._move_aside()
                notes.append("Your data file couldn't be read."
                             + (f" It was kept (not deleted) as:\n{aside}" if aside else ""))
        if raw is None:
            bak = self._sibling(".bak")
            if bak.exists():
                try:
                    raw, restored = _read_json(bak), True
                    notes.append("Your data was restored from the automatic backup, so the "
                                 "most recent changes before the problem may be missing.")
                except (ValueError, OSError):
                    raw = None
        if raw is None:
            self._load_defaults()
            if was_corrupt:
                notes.append("No usable backup was found, so the app started with fresh default data.")
            self.notice = "\n\n".join(notes) or None
            self.save()
            return

        clean, dropped, ver = migrate(raw)
        self._apply(clean)
        if dropped:
            notes.append(f"{dropped} unreadable entr{'y was' if dropped == 1 else 'ies were'} skipped. "
                         f"A copy of the original file was kept as {self._sibling('.pre-migrate.bak').name}.")
        self.notice = "\n\n".join(notes) or None
        if ver < DATA_VERSION or dropped or restored or raw.get("workouts") is None:
            if self.path.exists() and not restored:
                self.backup("pre-migrate")
            self.save()

    def save(self):
        """Atomic save. Returns True on success; reports failures via on_error."""
        payload = {"version": DATA_VERSION, "unit": self.unit, "settings": self.settings,
                   "exercises": self.exercises, "workouts": self.workouts, "sessions": self.sessions}
        tmp = self._sibling(".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps(payload, indent=2))
                f.flush()
                os.fsync(f.fileno())
            if self.path.exists():
                try:  # only rotate the backup if the file on disk is itself readable
                    _read_json(self.path)
                    shutil.copy2(self.path, self._sibling(".bak"))
                except (ValueError, OSError):
                    pass
            os.replace(tmp, self.path)
            return True
        except OSError as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            if self.on_error:
                self.on_error(str(e))
            return False

    # ---------------- reading
    @property
    def body_weight(self):
        return self.settings.get("body_weight", 0.0)

    def active_names(self):
        """Sorted names of exercises that aren't archived."""
        return sorted(n for n, e in self.exercises.items() if not e.get("archived"))

    def for_exercise(self, name):
        s = [x for x in self.sessions if x["exercise"] == name]
        return sorted(s, key=lambda x: x["date"])

    def summary(self, sess):
        return session_summary(sess, self.exercises.get(sess["exercise"]), self.body_weight)

    def fmt_set(self, sess, s):
        return fmt_set(s, self.exercises.get(sess["exercise"]))

    def recommend(self, name):
        return recommend(self.exercises[name], self.for_exercise(name), self.body_weight)

    def first_week(self):
        """Monday of the week of the earliest logged session, or None."""
        dates = [s["date"] for s in self.sessions]
        return week_start(parse_date(min(dates))) if dates else None

    # ---------------- muscle aggregation
    def weekly_sets(self):
        """{muscle: {week_monday: weighted hard sets}}"""
        out = defaultdict(lambda: defaultdict(float))
        for s in self.sessions:
            ex = self.exercises.get(s["exercise"])
            if not ex:
                continue
            wk = week_start(parse_date(s["date"]))
            n = self.summary(s)["hard_sets"]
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
            out[ex["primary"]][wk] += self.summary(s)["volume"]
        return out

    def muscle_strength_index(self, muscle):
        """[(week_monday, index)] where index = best score / first-ever score * 100,
        averaged over the muscle's primary exercises trained that week."""
        per_week = defaultdict(list)
        for name, ex in self.exercises.items():
            if ex["primary"] != muscle:
                continue
            sl = self.for_exercise(name)
            if not sl:
                continue
            base = self.summary(sl[0])["best_e1rm"]
            if base <= 0:
                continue
            weekly_best = defaultdict(float)
            for s in sl:
                wk = week_start(parse_date(s["date"]))
                weekly_best[wk] = max(weekly_best[wk], self.summary(s)["best_e1rm"])
            for wk, b in weekly_best.items():
                per_week[wk].append(b / base * 100)
        return [(wk, sum(v) / len(v)) for wk, v in sorted(per_week.items())]

    def muscle_trend(self, muscle, today):
        vals = []
        for name, ex in self.exercises.items():
            if ex["primary"] == muscle:
                t = exercise_trend(self.for_exercise(name), today, ex, self.body_weight)
                if t is not None:
                    vals.append(t)
        return sum(vals) / len(vals) if vals else None

    # ---------------- sessions
    @staticmethod
    def new_id():
        return uuid.uuid4().hex[:12]

    @staticmethod
    def make_set(w, r, rpe=None, typ="working"):
        return {"w": float(w), "r": int(r), "rpe": rpe, "type": typ if typ in SET_TYPES else "working"}

    def new_session(self, d, exercise, sets, workout=None, notes=""):
        """Build (but don't store) a session. `d` is a date or 'YYYY-MM-DD' string."""
        return {"id": self.new_id(), "date": d.isoformat() if isinstance(d, date) else d,
                "exercise": exercise, "workout": workout, "notes": notes,
                "sets": [dict(s) for s in sets]}

    def _same_day(self, ns):
        return [s for s in self.sessions if s["exercise"] == ns["exercise"] and s["date"] == ns["date"]]

    def find_duplicates(self, new_sessions):
        """Existing sessions on the same exercise and date as any of the new ones."""
        out = []
        for ns in new_sessions:
            out.extend(self._same_day(ns))
        return out

    def add_sessions(self, new_sessions, mode="both"):
        """Store sessions. If one already exists for that exercise and date:
        mode 'merge'   -> append the new sets to it
        mode 'replace' -> swap its sets for the new ones (extra same-day duplicates are removed)
        mode 'both'    -> keep both as separate sessions
        Returns the number of sessions handled."""
        for ns in new_sessions:
            ns.setdefault("id", self.new_id())
            existing = self._same_day(ns)
            if existing and mode in ("merge", "replace"):
                first = existing[0]
                if mode == "merge":
                    first["sets"].extend(ns["sets"])
                    if ns.get("notes"):
                        first["notes"] = (first.get("notes", "") + "\n" + ns["notes"]).strip()
                else:
                    first["sets"] = list(ns["sets"])
                    first["notes"] = ns.get("notes", "")
                    drop = {s["id"] for s in existing[1:]}
                    self.sessions = [s for s in self.sessions if s["id"] not in drop]
                if ns.get("workout"):
                    first["workout"] = ns["workout"]
            else:
                self.sessions.append(ns)
        self.save()
        return len(new_sessions)

    def delete_session(self, session_id):
        before = len(self.sessions)
        self.sessions = [s for s in self.sessions if s["id"] != session_id]
        if len(self.sessions) != before:
            self.save()
            return True
        return False

    # ---------------- exercises
    def set_archived(self, names, archived=True):
        for n in names:
            if n in self.exercises:
                self.exercises[n]["archived"] = archived
        self.save()

    def session_count(self, name):
        return sum(1 for s in self.sessions if s["exercise"] == name)

    def delete_exercise(self, name):
        """Permanently remove an exercise, its sessions and its place in workouts."""
        if name not in self.exercises:
            return
        self.backup("pre-delete")
        del self.exercises[name]
        self.sessions = [s for s in self.sessions if s["exercise"] != name]
        for wk in self.workouts:
            self.workouts[wk] = [e for e in self.workouts[wk] if e != name]
        self.save()

    # ---------------- units
    def set_unit(self, new_unit, convert=False):
        """Switch kg/lb. With convert=True every logged weight, every increment and the
        body weight are converted (weights to the nearest 0.5, increments to usable
        plate steps). A backup of the old file is written first."""
        old = self.unit
        if new_unit == old or new_unit not in UNITS:
            return False
        if convert:
            self.backup("pre-convert")
            for s in self.sessions:
                for st in s["sets"]:
                    st["w"] = convert_weight(st["w"], old, new_unit)
            for ex in self.exercises.values():
                ex["increment"] = convert_increment(ex["increment"], old, new_unit)
            self.settings["body_weight"] = convert_body_weight(self.body_weight, old, new_unit)
        self.unit = new_unit
        self.save()
        return True