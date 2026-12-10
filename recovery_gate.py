"""Fail-closed recovery decision; no network or market writes."""
from datetime import datetime

ACTIVE = ('queued', 'in_progress', 'requested', 'pending', 'waiting')
COOLDOWN = 3600


def recovery_allowed(report, counts, manual, now, audited_sha, remote_sha):
    if report.get('recovery_due') is not True or report.get('errors') != []:
        return False
    if audited_sha != remote_sha:
        return False
    if set(counts) != set(ACTIVE) or any(type(v) is not int or v != 0 for v in counts.values()):
        return False
    if not isinstance(manual, list) or len(manual) > 1:
        return False
    if manual:
        try:
            created = datetime.fromisoformat(manual[0]['created_at'].replace('Z', '+00:00'))
            if created.tzinfo is None or now - created.timestamp() < COOLDOWN:
                return False
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return False
    return True
