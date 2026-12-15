"""Unified diff of two text files with a minimal edit script (longest common subsequence), like `diff -u`."""
import sys

CONTEXT = 3


def edit_script(a, b):
    """('=', i, j), ('-', i, None) and ('+', None, j) operations turning a into b, with as few - and + as possible."""
    n, m = len(a), len(b)
    lcs = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            lcs[i][j] = lcs[i + 1][j + 1] + 1 if a[i] == b[j] else max(lcs[i + 1][j], lcs[i][j + 1])
    ops, i, j = [], 0, 0
    while i < n or j < m:
        if i < n and j < m and a[i] == b[j]:
            ops.append(("=", i, j))
            i, j = i + 1, j + 1
        elif j < m and (i == n or lcs[i][j + 1] >= lcs[i + 1][j]):
            ops.append(("+", None, j))
            j += 1
        else:
            ops.append(("-", i, None))
            i += 1
    # within each run of changes, deletions first
    out, run = [], []
    for op in ops + [("=", None, None)]:
        if op[0] == "=":
            out += [o for o in run if o[0] == "-"] + [o for o in run if o[0] == "+"]
            run = []
            if op[1] is not None:
                out.append(op)
        else:
            run.append(op)
    return out


def hunks(ops):
    changes = [k for k, op in enumerate(ops) if op[0] != "="]
    groups = []
    for k in changes:
        if groups and k - groups[-1][1] - 1 <= 2 * CONTEXT:
            groups[-1][1] = k
        else:
            groups.append([k, k])
    return [(max(0, first - CONTEXT), min(len(ops), last + CONTEXT + 1)) for first, last in groups]


def _range(start, count):
    if count == 0:
        return f"{start},0"
    return f"{start + 1}" if count == 1 else f"{start + 1},{count}"


def unified(a, b, old_name, new_name):
    ops = edit_script(a, b)
    if all(op[0] == "=" for op in ops):
        return []
    lines = [f"--- {old_name}", f"+++ {new_name}"]
    for lo, hi in hunks(ops):
        part = ops[lo:hi]
        old_count = sum(op[0] != "+" for op in part)
        new_count = sum(op[0] != "-" for op in part)
        old_start = sum(op[0] != "+" for op in ops[:lo])
        new_start = sum(op[0] != "-" for op in ops[:lo])
        lines.append(f"@@ -{_range(old_start, old_count)} +{_range(new_start, new_count)} @@")
        for kind, i, j in part:
            lines.append({"=": " ", "-": "-", "+": "+"}[kind] + (a[i] if kind != "+" else b[j]))
    return lines


def main(argv):
    if len(argv) != 2:
        print("usage: mydiff.py OLD NEW", file=sys.stderr)
        return 2
    texts = []
    for name in argv:
        with open(name, encoding="utf-8") as handle:
            texts.append(handle.read().splitlines())
    lines = unified(texts[0], texts[1], argv[0], argv[1])
    for line in lines:
        print(line)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
