"""DRF's per-scope limits, counted in the database so they hold across every gunicorn worker (see core/quota.py)."""
import hashlib

from rest_framework.throttling import ScopedRateThrottle

from . import quota


class SharedScopedThrottle(ScopedRateThrottle):
    def allow_request(self, request, view):
        self.scope = getattr(view, self.scope_attr, None)
        if not self.scope:
            return True
        limit, seconds = self.parse_rate(self.get_rate())
        key = self.get_cache_key(request, view)  # holds the client address, so only its hash is stored
        self._wait = quota.take("t:" + hashlib.sha256(key.encode()).hexdigest(), limit, seconds)
        return not self._wait

    def wait(self):
        return self._wait
