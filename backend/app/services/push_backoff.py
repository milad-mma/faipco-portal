"""Small per-process breaker. It never stores a subscription or marks an event delivered."""
import math
from time import monotonic


class ProviderBackoff:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.failures = {}
        self.until = {}

    def delay(self, host):
        deadline = self.until.get(host)
        if deadline is None:
            return 0
        now = self.clock()
        if deadline > now:
            return math.ceil(deadline - now)
        # One probe per worker. If it is cancelled this lease also expires.
        self.until[host] = now + 20
        return 0

    def unreachable(self, host):
        count = self.failures[host] = min(5, self.failures.get(host, 0) + 1)
        if count >= 2:
            self.until[host] = self.clock() + min(60, 10 * 2 ** (count - 2))

    def reachable(self, host):
        self.failures.pop(host, None)
        self.until.pop(host, None)


providers = ProviderBackoff()
