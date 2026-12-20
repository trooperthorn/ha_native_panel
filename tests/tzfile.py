"""Zone files built in memory, so a test needs no tz database on the host.

`make_zone` returns a `zoneinfo.ZoneInfo` read from a minimal TZif v2 file: one standard
offset, optionally a daylight offset, and a POSIX TZ rule for every instant.
"""

import io
import struct
from zoneinfo import ZoneInfo


def make_zone(key: str, footer: str, std: tuple[str, int], dst: tuple[str, int] | None) -> ZoneInfo:
    types = [(std[1], 0, std[0])] + ([(dst[1], 1, dst[0])] if dst else [])
    names = b"".join(name.encode("ascii") + b"\0" for _o, _d, name in types)
    ttinfos = b""
    cursor = 0
    for offset, is_dst, name in types:
        ttinfos += struct.pack(">lbB", offset, is_dst, cursor)
        cursor += len(name) + 1
    header = b"TZif2" + b"\0" * 15 + struct.pack(">6l", 0, 0, 0, 0, len(types), len(names))
    block = header + ttinfos + names
    data = block + block + b"\n" + footer.encode("ascii") + b"\n"
    return ZoneInfo.from_file(io.BytesIO(data), key=key)


def chicago() -> ZoneInfo:
    return make_zone("America/Chicago", "CST6CDT,M3.2.0,M11.1.0", ("CST", -21600), ("CDT", -18000))


def kolkata() -> ZoneInfo:
    return make_zone("Asia/Kolkata", "IST-5:30", ("IST", 19800), None)


def utc() -> ZoneInfo:
    return make_zone("UTC", "UTC0", ("UTC", 0), None)
