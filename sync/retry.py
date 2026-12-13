"""Shared transient-error retry for the API pollers (Google Health, Strava).

Both APIs return sporadic 5xx that succeed on a re-ask seconds later; without
this, a single blip aborted a whole cycle and paged Healthchecks.
"""

from __future__ import annotations

import sys
import time
import urllib.error

# 429 is deliberately NOT here (back off to next cycle).
RETRYABLE_STATUS = {500, 502, 503, 504}
RETRY_DELAYS = (5, 20, 60)  # seconds slept before attempts 2, 3, 4


def with_retries(fn, *args, delays=RETRY_DELAYS, sleep=time.sleep):
    """Call fn(*args), retrying retryable HTTP statuses and network errors
    (OSError: DNS, reset, timeout). fn returns (status, body) or a plain
    value; an HTTPError it raises (e.g. the token endpoint) is retried only
    for retryable statuses. After the last attempt the final result is
    returned / the error re-raised."""
    for attempt in range(len(delays) + 1):
        last = attempt == len(delays)
        try:
            result = fn(*args)
        except urllib.error.HTTPError as e:
            if e.code not in RETRYABLE_STATUS or last:
                raise
            why = f"HTTP {e.code}"
        except OSError as e:
            if last:
                raise
            why = f"{type(e).__name__}: {e}"
        else:
            status = result[0] if isinstance(result, tuple) else 200
            if status not in RETRYABLE_STATUS or last:
                return result
            why = f"HTTP {status}"
        delay = delays[attempt]
        print(f"  transient {why}; retry {attempt + 1}/{len(delays)} in {delay}s",
              file=sys.stderr)
        sleep(delay)
