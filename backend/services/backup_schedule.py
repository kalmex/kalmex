"""S34 operator backup schedule, shared by recovery settings and diagnostics."""
import math
import os


def interval_hours():
    try:
        value = float(os.getenv('KALMEX_BACKUP_INTERVAL_HOURS', ''))
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def max_age_seconds():
    hours = interval_hours()
    # Allow 10% of a cycle for publishing the outside copy, at least 5 minutes.
    return hours * 3600 + max(300, hours * 360) if hours else None
