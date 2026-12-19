"""Bits and pieces that more than one part of iyz needs."""

import re
import urllib.request

# fnfpaths only ever names its path pictures like this, anything else is refused before it touches the disk
SAFE_IMAGE_NAME = re.compile(r'^[\w.\-]+\.png$')


def fetch(address, wait_s=60):
    """Download url and return the raw bytes."""
    req = urllib.request.Request(address, headers={"User-Agent": "iyz"})
    with urllib.request.urlopen(req, timeout=wait_s) as answer:
        return answer.read()


def mmss(secs):
    """Minutes and seconds the way Festival shows its timer. Never below 0:00."""
    secs = max(0.0, secs)
    minutes, rest = divmod(secs, 60)
    return f"{int(minutes)}:{int(rest):02d}"


def say_shift(secs):
    """A timing shift in words. A bare "-15" doesn't tell anyone which direction it goes."""
    millis = round(secs * 1000, 1)
    if millis == 0:
        return "spot on (0 ms)"
    return f"{abs(millis):g} ms {'early' if millis < 0 else 'late'}"
