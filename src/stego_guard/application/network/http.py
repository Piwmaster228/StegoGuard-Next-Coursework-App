"""Conservative HTTP/1.x framing over the anchored TCP byte stream."""

from dataclasses import dataclass
from datetime import datetime
import re
from urllib.parse import unquote

from .contracts import Endpoint
from .reassembly import Direction, assemble


HEADER_BYTES = 64 * 1024
REQUEST = re.compile(rb"GET ([^ \t]+) HTTP/1\.[01]")
RESPONSE = re.compile(rb"(HTTP/1\.[01]) ([0-9]{3})(?: [^\r\n]*)?")
TOKEN = re.compile(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
FILENAME = re.compile(rb'(?:^|;)\s*filename\s*=\s*(?:"([^"]*)"|([^;]*))', re.IGNORECASE)


@dataclass(frozen=True)
class Response:
    name: str
    protocol: str
    stream: int
    sender: Endpoint
    receiver: Endpoint
    first_frame: int | None
    last_frame: int | None
    frame_time: datetime | None
    mime: str | None
    body: memoryview
    state: str
    reason: str | None


def headers(raw, offset):
    end = raw.find(b"\r\n\r\n", offset, offset + HEADER_BYTES)
    if end == -1:
        return None
    start_line, *lines = raw[offset:end].split(b"\r\n")
    values = {}
    for line in lines:
        name, sep, value = line.partition(b":")
        if not sep or not TOKEN.fullmatch(name) or any(c < 32 and c != 9 or c == 127 for c in value):
            return None
        values.setdefault(bytes(name.lower()), []).append(bytes(value.strip()))
    return start_line, values, end + 4


def length(values):
    lengths = values.get(b"content-length", [])
    if len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 12:
        return None
    return int(lengths[0])


def request_names(raw):
    offset = 0
    while True:
        header = headers(raw, offset)
        if header is None:
            return
        line, values, offset = header
        match = REQUEST.fullmatch(line)
        if (not match or b"transfer-encoding" in values or b"upgrade" in values or
                (b"content-length" in values and length(values) != 0)):
            return
        yield bytes(match[1]).split(b"?", 1)[0].split(b"#", 1)[0]


def display_name(values, request):
    disposition = values.get(b"content-disposition", [b""])[0]
    match = FILENAME.search(disposition)
    if match:
        name = (match[1] if match[1] is not None else match[2]).decode("utf-8", "replace")
    else:
        name = unquote((request or b"").decode("utf-8", "replace"))
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    printable = "".join(char for char in name if char.isprintable()).strip(" .")
    return printable[:150] or "HTTP-объект"


def tls_prefix(data):
    return (len(data) >= 5 and data[0] in (20, 21, 22, 23) and data[1] == 3 and
            data[2] <= 4 and 0 < int.from_bytes(data[3:5], "big") <= 18432)


def flow_responses(stream, endpoints, server, client, check):
    raw = server.data
    names = request_names(client.data)
    sender, receiver = endpoints
    offset = 0
    while offset < len(raw):
        check()
        start = offset
        if not raw.startswith((b"HTTP/1.0 ", b"HTTP/1.1 "), start):
            return
        header = headers(raw, offset)
        if header is None:
            yield Response("HTTP-объект", bytes(raw[start:start + 8]).decode("ascii"), stream, sender, receiver,
                           None, None, None, None, memoryview(b""), "unconfirmed", "http_header")
            return
        line, values, body_start = header
        status = RESPONSE.fullmatch(line)
        if not status:
            return
        protocol, code = status[1].decode("ascii"), int(status[2])
        if 100 <= code < 200 and code != 101 and b"transfer-encoding" not in values and b"content-length" not in values:
            offset = body_start
            continue
        request = next(names, None)
        size = length(values)
        state, reason = "complete", None
        if not (server.anchored and client.anchored and not client.conflict and request is not None):
            state, reason = "unconfirmed", "request_or_origin_missing"
        elif b"transfer-encoding" in values:
            state, reason = "unconfirmed", "transfer_encoding"
        elif code < 200 or code == 101:
            state, reason = "unconfirmed", "protocol_upgrade"
        elif code in (204, 304):
            size = 0
        elif size is None:
            state, reason = "unconfirmed", "content_length"
        elif size > len(raw) - body_start:
            state, reason = "incomplete", "tcp_gap_or_truncated_body"
        elif (code != 200 or b"content-range" in values or
              [value.lower() for value in values.get(b"content-encoding", [b"identity"])] != [b"identity"]):
            state, reason = "rejected", "response_status_or_encoding"
        boundary = min(len(raw), body_start + size) if size is not None else len(raw)
        first, last, at = ((None, None, None) if state == "unconfirmed" else server.frame_range(start, boundary))
        if state == "unconfirmed":
            boundary = min(boundary, body_start + 8)
        mime = values.get(b"content-type", [b""])[0].split(b";", 1)[0].decode("ascii", "ignore").lower()
        mime = mime if re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime) else None
        yield Response(display_name(values, request), protocol, stream, sender, receiver, first, last, at, mime,
                       memoryview(raw)[body_start:boundary], state, reason)
        if state in ("incomplete", "unconfirmed"):
            return
        offset = boundary


def responses(streams, info, check):
    for stream, packets_by_endpoint in streams.items():
        check()
        # A captured SYN+ACK identifies the server direction, without port heuristics.
        servers = [key for key, frames in packets_by_endpoint.items() if any(p.syn and p.ack for p in frames)]
        if len(servers) == 1:
            server_key = servers[0]
        else:
            partial = [key for key, frames in packets_by_endpoint.items()
                       if next((p.data for p in frames if p.data), b"").startswith((b"HTTP/1.0 ", b"HTTP/1.1 "))]
            if len(partial) != 1:
                first_data = (next((p.data for p in frames if p.data), b"")
                              for frames in packets_by_endpoint.values())
                if any(tls_prefix(data) for data in first_data):
                    info.tls_streams += 1
                else:
                    info.unsupported_streams += 1
                continue
            server_key = partial[0]
        server = assemble(packets_by_endpoint[server_key], check)
        reverse = server_key[::-1]
        client = assemble(packets_by_endpoint[reverse], check) if reverse in packets_by_endpoint else Direction()
        if tls_prefix(server.data) or tls_prefix(client.data):
            info.tls_streams += 1
            continue
        if server.conflict:
            first = next((p for p in packets_by_endpoint[server_key] if p.data), None)
            if first and first.data.startswith((b"HTTP/1.0 ", b"HTTP/1.1 ")):
                yield Response("HTTP-объект", first.data[:8].decode("ascii"), stream, *server_key, None,
                               None, None, None, memoryview(b""), "unconfirmed",
                               "conflicting_retransmission")
                continue
        if not server.data.startswith((b"HTTP/1.0 ", b"HTTP/1.1 ")):
            info.unsupported_streams += 1
            continue
        yield from flow_responses(stream, server_key, server, client, check)
