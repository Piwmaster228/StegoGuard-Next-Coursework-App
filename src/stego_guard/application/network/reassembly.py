"""Reassemble bounded contiguous TCP ranges using captured sequence numbers."""

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import ipaddress

from .contracts import CaptureError, Endpoint, Packet


FLAGS = {b"0": False, b"1": True, b"False": False, b"True": True}


def timestamp(raw):
    try:
        return datetime.fromtimestamp(float(Decimal(raw.decode("ascii"))), timezone.utc) if raw else None
    except (InvalidOperation, UnicodeError, ValueError, OSError, OverflowError):
        return None


def packets(rows, info, limits):
    """Track capture inventory independently from whether a frame is TCP."""
    for number, row in enumerate(rows, 1):
        if number > limits.frames:
            raise CaptureError("frame_count_limit", "Превышен лимит количества кадров.")
        if int(row[0]) != number:
            raise CaptureError("tshark_fields", "Нарушена нумерация кадров TShark.")
        info.packets = number
        at = timestamp(row[1])
        if at is not None:
            info.first_time = min(info.first_time or at, at)
            info.last_time = max(info.last_time or at, at)
        if int(row[2]) < int(row[3]):
            info.truncated_frames += 1
        if not row[4]:
            continue
        try:
            stream, sender_port, receiver_port, sequence = (int(row[i]) for i in (4, 9, 10, 11))
            if bool(row[5]) == bool(row[7]) or bool(row[6]) == bool(row[8]):
                raise ValueError("ambiguous IP envelope")
            sender = Endpoint(str(ipaddress.ip_address((row[5] or row[7]).decode("ascii"))), sender_port)
            receiver = Endpoint(str(ipaddress.ip_address((row[6] or row[8]).decode("ascii"))), receiver_port)
            if row[12] not in FLAGS or row[13] not in FLAGS:
                raise ValueError("ambiguous SYN/ACK")
            syn, ack = FLAGS[row[12]], FLAGS[row[13]]
            declared = int(row[14])
            data = bytes.fromhex(row[15].replace(b":", b"").decode("ascii"))
            if len(data) > declared or not 0 <= sequence < 2**32:
                raise ValueError("invalid TCP length")
        except (ValueError, UnicodeError):
            info.unparsed_tcp_frames += 1
            continue
        if syn or declared:
            yield Packet(number, at, stream, sender, receiver, sequence, syn, ack, data, declared)


@dataclass
class Direction:
    data: bytearray = field(default_factory=bytearray, repr=False)
    ends: list[int] = field(default_factory=list, repr=False)
    frames: list[Packet] = field(default_factory=list, repr=False)
    anchored: bool = False
    conflict: bool = False

    def frame_range(self, start, end):
        if start >= end:
            return None, None, None
        first = bisect_right(self.ends, start)
        last = bisect_right(self.ends, end - 1)
        contributors = self.frames[first:last + 1]
        if not contributors:
            return None, None, None
        latest = max(contributors, key=lambda packet: packet.number)
        return min(packet.number for packet in contributors), latest.number, latest.timestamp


def assemble(packets_in_direction, check):
    origins = {(packet.sequence + 1) % 2**32 for packet in packets_in_direction if packet.syn}
    if len(origins) > 1:
        return Direction(conflict=True)
    first = packets_in_direction[0]
    origin = next(iter(origins)) if origins else first.sequence
    direction = Direction(anchored=bool(origins))
    segments = []
    for packet in packets_in_direction:
        check()
        if packet.data:
            offset = (packet.sequence + packet.syn - origin) % 2**32
            if offset < 2**31:
                segments.append((offset, packet))
    # Prefer the earliest captured frame for duplicate or overlapping bytes.
    segments.sort(key=lambda pair: (pair[0], pair[1].number))
    for offset, packet in segments:
        check()
        if offset > len(direction.data):
            break
        overlap = min(len(direction.data) - offset, len(packet.data))
        if overlap and direction.data[offset:offset + overlap] != packet.data[:overlap]:
            return Direction(conflict=True)
        if overlap < len(packet.data):
            direction.data.extend(packet.data[overlap:])
            direction.ends.append(len(direction.data))
            direction.frames.append(packet)
    return direction


def collect(source, limits):
    streams = {}
    byte_count = count = 0
    for packet in source:
        byte_count += len(packet.data)
        count += 1
        if (byte_count > limits.tcp_bytes or count > limits.segments or
                (packet.stream not in streams and len(streams) >= limits.flows)):
            raise CaptureError("tcp_budget", "Превышен предел хранения TCP-потоков.")
        directions = streams.setdefault(packet.stream, {})
        directions.setdefault((packet.sender, packet.receiver), []).append(packet)
    return streams
