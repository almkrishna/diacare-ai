"""Synthetic continuous-glucose-monitor (CGM) data and the standard summary metrics.

The readings are SIMULATED. They exist so the glucose screens can be demonstrated without a
sensor or a vendor account, and they are labelled as synthetic wherever they are shown.

The simulation: a baseline, a dawn rise around 6 am, a rise-and-fall after each meal and
smooth random drift. Three patterns set how large those are.
"""
from __future__ import annotations

import math
import random
import statistics
from datetime import datetime, timedelta

from .clinical import thresholds

STEP_MINUTES = 15
# Sizes chosen so that the summary agrees with the label: two weeks of "normal" average about
# 95 mg/dL (GMI 5.6 %), "prediabetes" about 116 mg/dL (GMI 6.1 %), "diabetes" about 190 mg/dL (GMI 7.8 %).
PATTERNS = {
    "normal": {"label": "Typical for normal glucose", "base": 87, "meal": 30, "dawn": 5, "noise": 3.0, "tau": 0.75},
    "prediabetes": {"label": "Typical for prediabetes", "base": 97, "meal": 50, "dawn": 10, "noise": 4.5, "tau": 0.95},
    "diabetes": {"label": "Typical for untreated type 2 diabetes", "base": 146, "meal": 88, "dawn": 22, "noise": 7.0, "tau": 1.25},
}


def generate(days: int = 14, pattern: str = "normal", end: datetime | None = None, seed: int | None = None) -> list[tuple[str, float]]:
    """Return [(timestamp 'YYYY-MM-DD HH:MM:SS', mg/dL)] at 15-minute steps ending at ``end``."""
    cfg = PATTERNS[pattern]
    rng = random.Random(seed)
    end = (end or datetime.now()).replace(second=0, microsecond=0)
    end -= timedelta(minutes=end.minute % STEP_MINUTES)
    start = end - timedelta(days=days)

    meals: list[tuple[datetime, float]] = []          # (time, size of the rise)
    day = start.replace(hour=0, minute=0) - timedelta(days=1)
    while day <= end:
        for hour, spread, size in ((8.0, 0.5, 1.0), (13.25, 0.5, 1.1), (20.25, 0.6, 1.2)):
            when = day + timedelta(hours=hour + rng.uniform(-spread, spread))
            meals.append((when, cfg["meal"] * size * rng.lognormvariate(0, 0.22)))
        if rng.random() < 0.5:
            meals.append((day + timedelta(hours=17 + rng.uniform(-0.5, 0.5)), cfg["meal"] * 0.4))
        day += timedelta(days=1)

    readings, drift, t = [], 0.0, start
    day_offsets: dict = {}
    while t <= end:
        offset = day_offsets.setdefault(t.date(), rng.gauss(0, 4))
        hour = t.hour + t.minute / 60
        value = cfg["base"] + offset + cfg["dawn"] * math.exp(-((hour - 6.0) / 1.6) ** 2)
        for when, size in meals:
            dt = (t - when).total_seconds() / 3600
            if 0 < dt < 6:
                x = dt / cfg["tau"]
                value += size * x * math.exp(1 - x)
        drift = 0.8 * drift + rng.gauss(0, cfg["noise"])
        value = min(380.0, max(48.0, value + drift))
        readings.append((t.strftime("%Y-%m-%d %H:%M:%S"), round(value, 1)))
        t += timedelta(minutes=STEP_MINUTES)
    return readings


def summarise(values: list[float]) -> dict | None:
    """Standard CGM metrics for a list of mg/dL readings."""
    if not values:
        return None
    cfg = thresholds()["cgm"]
    low, high = cfg["range_low"], cfg["range_high"]
    n = len(values)
    mean = statistics.fmean(values)
    sd = statistics.pstdev(values) if n > 1 else 0.0
    below = sum(1 for v in values if v < low)
    above = sum(1 for v in values if v > high)
    time_below, time_above = round(100 * below / n, 1), round(100 * above / n, 1)
    return {
        "n": n,
        "mean": round(mean, 1),
        "sd": round(sd, 1),
        "cv": round(100 * sd / mean, 1) if mean else 0.0,
        # Glucose Management Indicator: the HbA1c this average glucose would usually correspond to.
        "gmi": round(3.31 + 0.02392 * mean, 1),
        # The middle share is the remainder, so the three always add up to exactly 100.
        "time_below": time_below,
        "time_in_range": round(100 - time_below - time_above, 1),
        "time_above": time_above,
        "min": min(values), "max": max(values),
        "range_low": low, "range_high": high, "goal": cfg["time_in_range_goal_pct"],
    }
