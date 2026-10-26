"""Cricket rates and the thresholds from CLAUDE.md ("Cricket rules").

Rates round half up, like PostgreSQL round(), so the API matches the SQL checks.
A rate is None when its divisor is 0. The UI shows "–" for None.
"""
from decimal import ROUND_HALF_UP, Decimal

LOW_SAMPLE_BALLS = 30        # heat grid and tables warn under this
PITCH_DOT_DASHED_BALLS = 15  # pitch-map dots are dashed under this
WEAKEST_GROUP_MIN_BALLS = 60  # weakest bowling group needs at least this many balls
VENUE_MIN_BALLS = 60         # "faster or slower here" needs this many balls at the venue (and elsewhere)

PHASES = {1: "Powerplay", 2: "Middle", 3: "Death"}
GROUPS = ["Right-arm pace", "Left-arm pace", "Off-spin", "Leg-spin", "Left-arm orthodox", "Left-arm wrist-spin"]
UNKNOWN_GROUP = "Unknown"

# Pitch map rows (length) and columns (line), in display order, with the labels from the mockups.
LENGTHS = {
    "FULL_TOSS": "Full toss",
    "YORKER": "Yorker",
    "FULL": "Full",
    "GOOD_LENGTH": "Good length",
    "SHORT_OF_A_GOOD_LENGTH": "Back of length",
    "SHORT": "Short",
}
LINES = {
    "WIDE_OUTSIDE_OFFSTUMP": "Wide off",
    "OUTSIDE_OFFSTUMP": "Off",
    "ON_THE_STUMPS": "Stumps",
    "DOWN_LEG": "Leg",
    "WIDE_DOWN_LEG": "Wide leg",
}


def _rate(numerator: int, denominator: int, scale: int, places: int) -> float | None:
    if not denominator:
        return None
    value = Decimal(numerator * scale) / Decimal(denominator)
    return float(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def strike_rate(runs: int, balls: int) -> float | None:
    """Batter: runs x 100 / balls faced."""
    return _rate(runs, balls, 100, 1)


def economy(runs_conceded: int, legal_balls: int) -> float | None:
    """Bowler: runs conceded x 6 / legal balls."""
    return _rate(runs_conceded, legal_balls, 6, 2)


def run_rate(runs: int, legal_balls: int) -> float | None:
    return _rate(runs, legal_balls, 6, 2)


def average(runs: int, outs: int) -> float | None:
    """Batting average (runs / outs) or bowling average (runs conceded / wickets). None when 0 outs."""
    return _rate(runs, outs, 1, 1)


def per(balls: int, events: int) -> float | None:
    """Balls per dismissal or per wicket."""
    return _rate(balls, events, 1, 1)


def percent(part: int, whole: int) -> float | None:
    return _rate(part, whole, 100, 1)
