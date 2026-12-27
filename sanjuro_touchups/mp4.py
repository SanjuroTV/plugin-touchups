"""Reading an MP4's index (`moov`) and writing a corrected copy of it, for Touch-ups' fixes. The video data is never
read or written: only the `moov` box, which `/media` sends in place of the file's own (`plugin_host.media_header`).

Measured on 2026-12-14 (Sanjuro’s docs/plans/2026-12-14-22-34-04-touchups.md): browsers built on Chrome read a picture's shape
from `pasp`, Apple's players from `tkhd` and `pasp`; neither from the H.264 stream settings (SPS). The shape fix
writes all three, the SPS only when it already says a shape.

A box is `size` (32 bits, or 1 and then 64 bits), `type`, then its payload. The boxes on the way to the video's
sample entry are parsed into `Box` trees and written again with new sizes; every other box is kept as its bytes.
When `moov` changes length, everything after it moves, and so does every chunk offset (`stco`, `co64`) that points
there. Offsets kept elsewhere (`saio`, `iloc`) aren't rewritten: a file with them is refused instead.
"""

import struct
from dataclasses import dataclass, field
from fractions import Fraction

# The most of a `moov` read into memory: a feature film's is a few MB.
MAX_MOOV = 64 * 1024 * 1024
CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}
# A visual sample entry's fields before its own boxes: reserved, data reference, then the picture's.
ENTRY_FIELDS = 78
# Profiles whose SPS carries the chroma format and scaling lists.
HIGH_PROFILES = {100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135}


class CantFix(Exception):
    """This file can't be corrected; the message says why, to a person."""


@dataclass
class Box:
    type: bytes
    # The payload before any child boxes (a full box's version and flags, a sample entry's fields), or the whole
    # payload of a box that isn't parsed.
    head: bytes = b""
    children: list = field(default_factory=list)
    parsed: bool = False

    def find(self, kind):
        return next((c for c in self.children if c.type == kind), None)

    def payload(self):
        return self.head + b"".join(c.bytes() for c in self.children)

    def bytes(self):
        body = self.payload()
        if len(body) + 8 <= 0xFFFFFFFF:
            return struct.pack(">I4s", len(body) + 8, self.type) + body
        return struct.pack(">I4sQ", 1, self.type, len(body) + 16) + body


def _boxes(data, start=0, end=None):
    """`(type, header length, payload start, end)` for each box in `data[start:end]`."""
    end = len(data) if end is None else end
    at = start
    while at + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, at)
        header = 8
        if size == 1:
            if at + 16 > end:
                raise CantFix("The file’s index is cut short.")
            size = struct.unpack_from(">Q", data, at + 8)[0]
            header = 16
        elif size == 0:
            size = end - at
        if size < header or at + size > end:
            raise CantFix("The file’s index is cut short.")
        yield kind, header, at + header, at + size
        at += size


def _parse(data, kind, start, end):
    """A box tree: containers and the sample descriptions parsed, everything else kept as bytes."""
    if kind in CONTAINERS:
        return Box(kind, b"", [_parse(data, k, s, e) for k, _h, s, e in _boxes(data, start, end)], True)
    if kind == b"stsd":
        if end - start < 8:
            raise CantFix("The file’s index is cut short.")
        return Box(kind, data[start : start + 8], [_entry(data, k, s, e) for k, _h, s, e in _boxes(data, start + 8, end)], True)
    return Box(kind, data[start:end])


def _entry(data, kind, start, end):
    """A sample entry: a video one's own boxes (`avcC`, `pasp`) parsed, others kept as bytes."""
    if kind in (b"avc1", b"avc3", b"hvc1", b"hev1", b"mp4v", b"av01", b"vp09") and end - start >= ENTRY_FIELDS:
        return Box(kind, data[start : start + ENTRY_FIELDS], [Box(k, data[s:e]) for k, _h, s, e in _boxes(data, start + ENTRY_FIELDS, end)], True)
    return Box(kind, data[start:end])


@dataclass
class Index:
    """A file's `moov`: where it is, its tree, and the file's size."""

    start: int
    length: int
    file_size: int
    moov: Box


def read_index(path):
    """Find and read the file's `moov`. Raises CantFix."""
    with open(path, "rb") as file:
        file.seek(0, 2)
        size = file.tell()
        at, found = 0, None
        while at + 8 <= size:
            file.seek(at)
            head = file.read(16)
            length, kind = struct.unpack_from(">I4s", head)
            if length == 1 and len(head) >= 16:
                length = struct.unpack_from(">Q", head, 8)[0]
            elif length == 0:
                length = size - at
            if length < 8:
                raise CantFix("The file isn’t laid out as an MP4.")
            if kind == b"moov":
                found = (at, length)
            elif kind == b"moof":
                raise CantFix("The file is in fragments, which this can’t correct.")
            at += length
        if found is None:
            raise CantFix("The file has no index (moov) to correct.")
        start, length = found
        if length > MAX_MOOV:
            raise CantFix("The file’s index is too big to correct.")
        file.seek(start)
        data = file.read(length)
    if len(data) != length:
        raise CantFix("The file’s index is cut short.")
    (kind, _header, body, end), *_rest = list(_boxes(data))
    moov = _parse(data, kind, body, end)
    if moov.find(b"mvex") is not None:
        raise CantFix("The file is in fragments, which this can’t correct.")
    return Index(start, length, size, moov)


def _handler(trak):
    mdia = trak.find(b"mdia")
    hdlr = mdia.find(b"hdlr") if mdia is not None else None
    return hdlr.head[8:12] if hdlr is not None and len(hdlr.head) >= 12 else None


def video_track(index):
    """The first video track's `(trak, sample entry)`. Raises CantFix."""
    for trak in index.moov.children:
        if trak.type == b"trak" and _handler(trak) == b"vide":
            stbl = trak.find(b"mdia").find(b"minf")
            stbl = stbl.find(b"stbl") if stbl is not None else None
            stsd = stbl.find(b"stsd") if stbl is not None else None
            if stsd is None or not stsd.children:
                raise CantFix("The file’s video has no description.")
            entry = stsd.children[0]
            if entry.type != b"avc1":
                names = {b"avc3": "H.264 with its settings in the stream (avc3)", b"hvc1": "HEVC", b"hev1": "HEVC", b"av01": "AV1"}
                raise CantFix(f"Only H.264 video (avc1) can be corrected; this file’s is {names.get(entry.type, entry.type.decode('latin-1'))}.")
            return trak, entry
    raise CantFix("The file has no video track.")


def entry_size(entry):
    """A visual sample entry's picture size, `(width, height)`."""
    return struct.unpack_from(">HH", entry.head, 24)


# The shape fix


def shape_values(width, height, shape):
    """For a picture stored `width` × `height` shown at `shape` (a Fraction, 4/3): `(pixel shape, display width)`,
    the pixel shape as a Fraction (`pasp`'s hSpacing / vSpacing)."""
    display = Fraction(height) * shape
    return display / width, display


def set_shape(index, shape):
    """Write `shape` (a Fraction) into the video's `pasp`, `tkhd` and, when it already says a shape, its SPS. Raises
    CantFix."""
    trak, entry = video_track(index)
    width, height = entry_size(entry)
    if not width or not height:
        raise CantFix("The file doesn’t say its picture’s size.")
    pixel, display = shape_values(width, height, shape)
    pixel = pixel.limit_denominator(0xFFFF)
    pasp = Box(b"pasp", struct.pack(">II", pixel.numerator, pixel.denominator))
    for i, child in enumerate(entry.children):
        if child.type == b"pasp":
            entry.children[i] = pasp
            break
    else:
        # After `avcC` (and any `btrt`), where encoders put it.
        entry.children.append(pasp)
    tkhd = trak.find(b"tkhd")
    if tkhd is None or len(tkhd.head) < 84:
        raise CantFix("The file’s video track has no header.")
    shown_height = struct.unpack_from(">I", tkhd.head, len(tkhd.head) - 4)[0] or (height << 16)
    shown_width = round(Fraction(shown_height) * shape)
    tkhd.head = tkhd.head[:-8] + struct.pack(">II", shown_width, shown_height)
    avcc = entry.find(b"avcC")
    if avcc is not None:
        entry.children[entry.children.index(avcc)] = Box(b"avcC", _avcc_with_shape(avcc.head, pixel))
    return display


def _avcc_with_shape(data, pixel):
    """`avcC` with each SPS saying `pixel` where it already says a pixel shape; as it was where it doesn't, or when
    it can't be read."""
    try:
        if len(data) < 7:
            return data
        out = bytearray(data[:5])
        count = data[5] & 0x1F
        out.append(data[5])
        at = 6
        for _ in range(count):
            size = struct.unpack_from(">H", data, at)[0]
            sps = data[at + 2 : at + 2 + size]
            if len(sps) != size:
                return data
            patched = patch_sps(sps, pixel.numerator, pixel.denominator) or sps
            out += struct.pack(">H", len(patched)) + patched
            at += 2 + size
        out += data[at:]
        return bytes(out)
    except (struct.error, IndexError):
        return data


# Chunk offsets


def move_offsets(moov, after, delta):
    """Move every chunk offset at or past `after` by `delta`. Raises CantFix when a 32-bit offset would overflow."""
    for trak in moov.children:
        if trak.type != b"trak":
            continue
        minf = trak.find(b"mdia")
        minf = minf.find(b"minf") if minf is not None else None
        stbl = minf.find(b"stbl") if minf is not None else None
        if stbl is None:
            continue
        for i, box in enumerate(stbl.children):
            if box.type not in (b"stco", b"co64"):
                continue
            wide = box.type == b"co64"
            if len(box.head) < 8:
                raise CantFix("The file’s index is cut short.")
            count = struct.unpack_from(">I", box.head, 4)[0]
            fmt = ">Q" if wide else ">I"
            step = 8 if wide else 4
            if len(box.head) < 8 + count * step:
                raise CantFix("The file’s index is cut short.")
            head = bytearray(box.head)
            for n in range(count):
                at = 8 + n * step
                offset = struct.unpack_from(fmt, head, at)[0]
                if offset >= after:
                    offset += delta
                    if offset < 0 or (not wide and offset > 0xFFFFFFFF):
                        raise CantFix("The file is too big for its index to grow.")
                    struct.pack_into(fmt, head, at, offset)
            stbl.children[i] = Box(box.type, bytes(head))


def _other_offsets(moov):
    """Whether the index keeps file offsets other than chunk offsets: `saio` (in a track's sample table) or `iloc`
    (in a `meta`, kept as bytes, so looked for in them)."""
    for box in moov.children:
        if box.type == b"meta" and b"iloc" in box.head:
            return True
        if box.type != b"trak":
            continue
        for child in box.children:
            if child.type == b"meta" and b"iloc" in child.head:
                return True
        mdia = box.find(b"mdia")
        minf = mdia.find(b"minf") if mdia is not None else None
        stbl = minf.find(b"stbl") if minf is not None else None
        if stbl is not None and stbl.find(b"saio") is not None:
            return True
    return False


def write(index):
    """The corrected `moov`'s bytes. When its length changes, the chunk offsets past it move by as much, wherever it
    is (first, last, or between two `mdat`s). Raises CantFix when the index keeps offsets it can't move."""
    data = index.moov.bytes()
    delta = len(data) - index.length
    if delta:
        if index.start + index.length < index.file_size and _other_offsets(index.moov):
            raise CantFix("The file keeps offsets this can’t move (saio or iloc), so its index can’t grow.")
        move_offsets(index.moov, index.start + index.length, delta)
        data = index.moov.bytes()
    return data


# H.264 stream settings (SPS)


class _Bits:
    def __init__(self, data):
        self.bits = "".join(f"{b:08b}" for b in data)
        self.at = 0

    def u(self, n):
        if self.at + n > len(self.bits):
            raise ValueError("past the end")
        value = int(self.bits[self.at : self.at + n], 2) if n else 0
        self.at += n
        return value

    def ue(self):
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
            if zeros > 31:
                raise ValueError("bad exp-Golomb code")
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self):
        value = self.ue()
        return (value + 1) // 2 if value % 2 else -(value // 2)


def _unescape(data):
    """A NAL unit's payload without its emulation-prevention bytes (00 00 03 → 00 00)."""
    out, zeros = bytearray(), 0
    for byte in data:
        if zeros >= 2 and byte == 3:
            zeros = 0
            continue
        out.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return bytes(out)


def _escape(data):
    out, zeros = bytearray(), 0
    for byte in data:
        if zeros >= 2 and byte <= 3:
            out.append(3)
            zeros = 0
        out.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return bytes(out)


def _scaling_list(bits, size):
    last, following = 8, 8
    for _ in range(size):
        if following:
            following = (last + bits.se() + 256) % 256
        last = following or last


def sps_shape(sps):
    """`(where the aspect-ratio flag is, in bits of the unescaped payload, where its information ends, (w, h) or
    None)`, or None when the SPS has no VUI. Raises ValueError when it can't be read."""
    bits = _Bits(_unescape(sps[1:]))
    profile = bits.u(8)
    bits.u(16)
    bits.ue()
    if profile in HIGH_PROFILES:
        chroma = bits.ue()
        if chroma == 3:
            bits.u(1)
        bits.ue()
        bits.ue()
        bits.u(1)
        if bits.u(1):
            for i in range(12 if chroma == 3 else 8):
                if bits.u(1):
                    _scaling_list(bits, 16 if i < 6 else 64)
    bits.ue()
    order = bits.ue()
    if order == 0:
        bits.ue()
    elif order == 1:
        bits.u(1)
        bits.se()
        bits.se()
        for _ in range(bits.ue()):
            bits.se()
    bits.ue()
    bits.u(1)
    bits.ue()
    bits.ue()
    if not bits.u(1):
        bits.u(1)
    bits.u(1)
    if bits.u(1):
        for _ in range(4):
            bits.ue()
    if not bits.u(1):
        return None
    flag = bits.at
    shape = None
    if bits.u(1):
        idc = bits.u(8)
        if idc == 255:
            shape = (bits.u(16), bits.u(16))
        else:
            shape = ("idc", idc)
    return flag, bits.at, shape


def patch_sps(sps, width, height):
    """The SPS saying a pixel shape of `width`:`height`, when it already says one (in its VUI); else None."""
    try:
        found = sps_shape(sps)
    except ValueError:
        return None
    if found is None or found[2] is None or not (0 < width <= 0xFFFF and 0 < height <= 0xFFFF):
        return None
    flag, end, _shape = found
    bits = "".join(f"{b:08b}" for b in _unescape(sps[1:]))
    stop = bits.rstrip("0")
    if not stop.endswith("1") or len(stop) - 1 < end:
        return None
    body = bits[:flag] + "1" + "11111111" + f"{width:016b}{height:016b}" + stop[end:-1]
    body += "1"
    body += "0" * (-len(body) % 8)
    payload = bytes(int(body[i : i + 8], 2) for i in range(0, len(body), 8))
    patched = sps[:1] + _escape(payload)
    try:
        check = sps_shape(patched)
    except ValueError:
        return None
    return patched if check is not None and check[2] == (width, height) else None
