"""Conway's Life (and other B/S rules) on an unbounded plane, read and written in the RLE format."""
import re
import sys

_HEADER = re.compile(r"\s*x\s*=\s*(\d+)\s*,\s*y\s*=\s*(\d+)\s*(?:,\s*rule\s*=\s*(\S+)\s*)?", re.I)
_RULE = re.compile(r"B([0-8]*)/S([0-8]*)", re.I)


def parse_rule(text):
    match = _RULE.fullmatch(text or "B3/S23")
    if not match:
        raise ValueError(f"bad rule {text!r}")
    return frozenset(int(c) for c in match.group(1)), frozenset(int(c) for c in match.group(2))


def rule_text(birth, survive):
    return "B" + "".join(map(str, sorted(birth))) + "/S" + "".join(map(str, sorted(survive)))


def read_rle(text):
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    header_at = next(i for i, line in enumerate(lines) if line.strip())
    match = _HEADER.fullmatch(lines[header_at])
    if not match:
        raise ValueError("bad header")
    birth, survive = parse_rule(match.group(3))
    body = "".join(lines[header_at + 1:])
    cells, x, y = set(), 0, 0
    for count, tag in re.findall(r"(\d*)([bo$!])", re.sub(r"\s+", "", body)):
        n = int(count) if count else 1
        if tag == "!":
            break
        if tag == "b":
            x += n
        elif tag == "o":
            cells.update((x + k, y) for k in range(n))
            x += n
        else:
            y, x = y + n, 0
    return cells, birth, survive


def step(cells, birth, survive):
    counts = {}
    for x, y in cells:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx or dy:
                    counts[(x + dx, y + dy)] = counts.get((x + dx, y + dy), 0) + 1
    return {cell for cell, n in counts.items() if (n in survive if cell in cells else n in birth)}


def write_rle(cells, birth, survive):
    rule = rule_text(birth, survive)
    if not cells:
        return f"x = 0, y = 0, rule = {rule}\n!\n"
    xs, ys = [x for x, _ in cells], [y for _, y in cells]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    tokens = []
    pending_rows = 0
    for y in range(y0, y1 + 1):
        row = [(x, y) in cells for x in range(x0, x1 + 1)]
        while row and not row[-1]:
            row.pop()
        if not row:
            pending_rows += 1
            continue
        if tokens or pending_rows:
            ends = pending_rows + 1 if tokens else pending_rows
            if ends:
                tokens.append(f"{ends if ends > 1 else ''}$")
        pending_rows = 0
        i = 0
        while i < len(row):
            j = i
            while j < len(row) and row[j] == row[i]:
                j += 1
            tokens.append(f"{j - i if j - i > 1 else ''}{'o' if row[i] else 'b'}")
            i = j
    tokens[-1] += "!"
    lines, current = [], ""
    for token in tokens:
        if current and len(current) + len(token) > 70:
            lines.append(current)
            current = ""
        current += token
    lines.append(current)
    return f"x = {x1 - x0 + 1}, y = {y1 - y0 + 1}, rule = {rule}\n" + "\n".join(lines) + "\n"


def main(argv):
    with open(argv[0], encoding="utf-8") as handle:
        cells, birth, survive = read_rle(handle.read())
    for _ in range(int(argv[1])):
        cells = step(cells, birth, survive)
    sys.stdout.write(write_rle(cells, birth, survive))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
