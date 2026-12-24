"""Counters kept in the database, so one limit holds across every gunicorn worker and replica.

The default Django cache is private to each process: a "used once" marker or a counter kept there can be passed again on
another worker. The row lock here makes check-and-count atomic.
"""
import datetime as dt
import math

from django.db import transaction
from django.utils import timezone

from .models import UsageCounter


def take(key: str, limit: int, seconds: int) -> int:
    """Count one use of `key`. Returns 0 when allowed, else the seconds left until the window ends."""
    now = timezone.now()
    with transaction.atomic():
        row, _ = UsageCounter.objects.select_for_update().get_or_create(
            key=key, defaults={"expires_at": now + dt.timedelta(seconds=seconds)})
        if row.expires_at <= now:
            row.count, row.expires_at = 0, now + dt.timedelta(seconds=seconds)
        if row.count >= limit:
            return max(1, math.ceil((row.expires_at - now).total_seconds()))
        row.count += 1
        row.save(update_fields=["count", "expires_at"])
    return 0


def purge():
    UsageCounter.objects.filter(expires_at__lte=timezone.now()).delete()
