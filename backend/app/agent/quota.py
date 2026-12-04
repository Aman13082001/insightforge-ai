from collections import deque
from dataclasses import dataclass
from math import ceil
from time import monotonic


@dataclass
class Reservation:
    at: float
    tokens: int


class ProviderQuota:
    """Reserve upstream requests and tokens before dispatch in one worker."""

    def __init__(self, config):
        self.windows = (
            (60, config.provider_rpm, config.provider_tpm, deque()),
            (86400, config.provider_rpd, config.provider_tpd, deque()),
        )
        self.blocked_until = 0.0

    def reserve(self, tokens: int) -> tuple[Reservation | None, int]:
        now = monotonic()
        retry = max(0.0, self.blocked_until - now)
        for duration, max_requests, max_tokens, entries in self.windows:
            while entries and entries[0].at <= now - duration:
                entries.popleft()
            total = tokens + sum(entry.tokens for entry in entries)
            excess_requests = len(entries) + 1 - max_requests
            for entry in entries:
                if excess_requests <= 0 and total <= max_tokens:
                    break
                retry = max(retry, entry.at + duration - now)
                total -= entry.tokens
                excess_requests -= 1
            if total > max_tokens:
                retry = max(retry, 60)
        if retry:
            return None, ceil(retry)
        reservation = Reservation(now, tokens)
        for _, _, _, entries in self.windows:
            entries.append(reservation)
        return reservation, 0

    def pause(self, retry_after: int) -> None:
        self.blocked_until = max(self.blocked_until, monotonic() + retry_after)
