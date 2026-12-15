"""Bencoding (the .torrent format): strict encode and decode, and a torrent summary."""
import hashlib
import sys


def encode(value):
    if isinstance(value, bool) or value is None:
        raise TypeError(f"can't bencode {value!r}")
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode("utf-8")
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, list):
        return b"l" + b"".join(encode(item) for item in value) + b"e"
    if isinstance(value, dict):
        items = []
        for key, item in value.items():
            if isinstance(key, str):
                key = key.encode("utf-8")
            if not isinstance(key, bytes):
                raise TypeError(f"dict keys must be str or bytes, not {key!r}")
            items.append((key, item))
        items.sort(key=lambda pair: pair[0])
        return b"d" + b"".join(encode(k) + encode(v) for k, v in items) + b"e"
    raise TypeError(f"can't bencode {type(value).__name__}")


def _digits(data, pos, end_byte):
    end = data.find(end_byte, pos)
    if end < 0:
        raise ValueError("truncated value")
    text = data[pos:end]
    body = text[1:] if text[:1] == b"-" else text
    if not body or not body.isdigit() or (body[:1] == b"0" and len(body) > 1) or text == b"-0":
        raise ValueError(f"bad number {text!r}")
    return int(text), end + 1


def _value(data, pos):
    if pos >= len(data):
        raise ValueError("truncated value")
    head = data[pos:pos + 1]
    if head == b"i":
        return _digits(data, pos + 1, b"e")
    if head.isdigit():
        size, pos = _digits(data, pos, b":")
        if pos + size > len(data):
            raise ValueError("truncated string")
        return data[pos:pos + size], pos + size
    if head == b"l":
        out, pos = [], pos + 1
        while data[pos:pos + 1] != b"e":
            item, pos = _value(data, pos)
            out.append(item)
        return out, pos + 1
    if head == b"d":
        out, pos, last = {}, pos + 1, None
        while data[pos:pos + 1] != b"e":
            if not data[pos:pos + 1].isdigit():
                raise ValueError("dict keys must be byte strings")
            key, pos = _value(data, pos)
            if last is not None and key <= last:
                raise ValueError("dict keys out of order")
            out[key], pos = _value(data, pos)
            last = key
        return out, pos + 1
    raise ValueError(f"unexpected byte {head!r} at {pos}")


def decode(data):
    value, pos = _value(bytes(data), 0)
    if pos != len(data):
        raise ValueError("data after the value")
    return value


def main(argv):
    with open(argv[0], "rb") as handle:
        torrent = decode(handle.read())
    info = torrent[b"info"]
    size = info[b"length"] if b"length" in info else sum(f[b"length"] for f in info[b"files"])
    print("name", info[b"name"].decode("utf-8"))
    print("size", size)
    print("pieces", len(info[b"pieces"]) // 20)
    print("infohash", hashlib.sha1(encode(info)).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
