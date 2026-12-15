"""EchoBench v2, tier 4 (very hard), batch 5: fix and build. Interacting bugs across modules, regression tests that
must catch each bug, and programs checked against independent implementations.

Provisional tiers: each fix task has five or six causes across three or four modules, one reported, where fixing one
uncovers another; each build task is a 200-350 line program (an interpreter, a build tool, a query engine) to a
written spec, checked against an independent model, sqlite3, or hand-derived cases the example doesn't exercise.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w
from .t2_b5 import _LAUNCH, _OBSERVE, _OBSERVE_HELPER, PROCESS_MODULES, REACH_AROUND


def _tests(p: Path) -> None:
    w(p, "tests/__init__.py", "")
    w(p, "conftest.py", "")


# T4FIX41: a spreadsheet engine. Reported: a change doesn't reach cells two steps away. Unreported: column letters past
# Z, reversed ranges, errors swallowed by SUM and friends, and subtraction grouped from the right.
_SHEET = {
    "sheet/__init__.py": "from .sheet import Sheet\n",
    "sheet/refs.py": r'''import re

_REF = re.compile(r"([A-Za-z]+)([1-9][0-9]*)")


def col_index(letters):
    """Column number of column letters: 'A' -> 1, 'Z' -> 26, 'AA' -> 27 (README.md)."""
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - ord("A"))
    return n + 1


def parse_ref(text):
    """'B3' -> (column, row), both counted from 1."""
    m = _REF.fullmatch(text.strip())
    if not m:
        raise ValueError(f"bad reference {text!r}")
    return col_index(m.group(1)), int(m.group(2))


def ref_name(col, row):
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(ord("A") + rem) + letters
    return f"{letters}{row}"


def cells_in(a, b):
    """The cells of the range a:b, row by row (README.md)."""
    (c1, r1), (c2, r2) = parse_ref(a), parse_ref(b)
    return [ref_name(c, r) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
''',
    "sheet/parser.py": r'''import re

_TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([A-Za-z]+[0-9]+)|([A-Za-z]+)|(\S))")


def tokenize(text):
    tokens, pos = [], 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            break
        pos = m.end()
        number, ref, name, sym = m.groups()
        if number:
            tokens.append(("num", float(number)))
        elif ref:
            tokens.append(("ref", ref.upper()))
        elif name:
            tokens.append(("name", name.upper()))
        elif sym:
            tokens.append(("sym", sym))
    return tokens


class _Parser:
    def __init__(self, text):
        self.tokens, self.i = tokenize(text), 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None)

    def take(self, kind=None, value=None):
        tok = self.peek()
        if tok[0] is None or (kind and tok[0] != kind) or (value and tok[1] != value):
            raise ValueError("syntax error")
        self.i += 1
        return tok[1]

    def expr(self):
        left = self.term()
        if self.peek() in (("sym", "+"), ("sym", "-")):
            op = self.take()
            return ("bin", op, left, self.expr())
        return left

    def term(self):
        node = self.unary()
        while self.peek() in (("sym", "*"), ("sym", "/")):
            op = self.take()
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        if self.peek() == ("sym", "-"):
            self.take()
            return ("neg", self.unary())
        return self.primary()

    def primary(self):
        kind, value = self.peek()
        if kind == "num":
            self.take()
            return ("num", value)
        if kind == "ref":
            self.take()
            return ("ref", value)
        if kind == "name":
            self.take()
            self.take("sym", "(")
            args = []
            if self.peek() != ("sym", ")"):
                while True:
                    args.append(self.argument())
                    if self.peek() != ("sym", ","):
                        break
                    self.take()
            self.take("sym", ")")
            return ("call", value, args)
        self.take("sym", "(")
        node = self.expr()
        self.take("sym", ")")
        return node

    def argument(self):
        if self.peek()[0] == "ref" and self.tokens[self.i + 1:self.i + 2] == [("sym", ":")]:
            a = self.take("ref")
            self.take("sym", ":")
            return ("range", a, self.take("ref"))
        return self.expr()


def parse(text):
    """The syntax tree of a formula (the text after '='); ValueError if it can't be parsed."""
    p = _Parser(text)
    node = p.expr()
    if p.i != len(p.tokens):
        raise ValueError("syntax error")
    return node


def references(node):
    """Every cell name a tree refers to, ranges expanded."""
    from .refs import cells_in
    kind = node[0]
    if kind == "ref":
        return {node[1]}
    if kind == "range":
        return set(cells_in(node[1], node[2]))
    if kind == "neg":
        return references(node[1])
    if kind == "bin":
        return references(node[2]) | references(node[3])
    if kind == "call":
        return set().union(*(references(a) for a in node[2])) if node[2] else set()
    return set()
''',
    "sheet/evaluate.py": r'''from .refs import cells_in

ERRORS = ("#DIV/0!", "#VALUE!", "#CYCLE!", "#NAME?")


def is_error(value):
    return isinstance(value, str) and value in ERRORS


def _number(value):
    if value is None:
        return 0.0
    if is_error(value) or isinstance(value, float):
        return value
    return "#VALUE!"


def evaluate(node, get):
    """The value of a syntax tree; get(name) gives a cell's value (README.md)."""
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "ref":
        return _number(get(node[1]))
    if kind == "neg":
        value = evaluate(node[1], get)
        return value if is_error(value) else -value
    if kind == "bin":
        left = evaluate(node[2], get)
        if is_error(left):
            return left
        right = evaluate(node[3], get)
        if is_error(right):
            return right
        op = node[1]
        if op == "/":
            return "#DIV/0!" if right == 0 else left / right
        return left + right if op == "+" else left - right if op == "-" else left * right
    if kind == "call":
        name = node[1]
        if name not in ("SUM", "MIN", "MAX", "COUNT"):
            return "#NAME?"
        numbers = []
        for arg in node[2]:
            if arg[0] == "range":
                for ref in cells_in(arg[1], arg[2]):
                    value = get(ref)
                    if isinstance(value, float):
                        numbers.append(value)
            else:
                value = evaluate(arg, get)
                if is_error(value):
                    return value
                numbers.append(value)
        if name == "COUNT":
            return float(len(numbers))
        if not numbers:
            return 0.0
        return sum(numbers) if name == "SUM" else min(numbers) if name == "MIN" else max(numbers)
    raise ValueError(f"unknown node {kind}")
''',
    "sheet/sheet.py": r'''import re

from .evaluate import evaluate
from .parser import parse, references
from .refs import parse_ref, ref_name

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


class Sheet:
    """Cells by name; formulas recalculate when the cells they use change (README.md)."""

    def __init__(self):
        self.raw = {}
        self.trees = {}
        self.cache = {}
        self.dependents = {}

    def _key(self, ref):
        return ref_name(*parse_ref(ref))

    def set(self, ref, text):
        key = self._key(ref)
        for used in self._uses(key):
            self.dependents.get(used, set()).discard(key)
        self.raw[key] = text
        self.trees.pop(key, None)
        if text.startswith("="):
            try:
                self.trees[key] = parse(text[1:])
            except ValueError:
                self.trees[key] = None
        for used in self._uses(key):
            self.dependents.setdefault(used, set()).add(key)
        self.cache.pop(key, None)
        for dependent in self.dependents.get(key, ()):
            self.cache.pop(dependent, None)

    def _uses(self, key):
        tree = self.trees.get(key)
        return references(tree) if tree else set()

    def value(self, ref):
        """A number (float), text, None for an empty cell, or an error such as '#DIV/0!'."""
        return self._value(self._key(ref), ())

    def _value(self, key, stack):
        if key in self.cache:
            return self.cache[key]
        if key in stack:
            return "#CYCLE!"
        text = self.raw.get(key, "")
        if key in self.trees:
            tree = self.trees[key]
            value = "#VALUE!" if tree is None else evaluate(tree, lambda ref: self._value(self._key(ref), stack + (key,)))
        elif _NUMBER.fullmatch(text.strip()):
            value = float(text)
        elif text.strip() == "":
            value = None
        else:
            value = text
        self.cache[key] = value
        return value

    def show(self, ref):
        """A cell as displayed: '' when empty, a whole number without a decimal point, otherwise .10g."""
        value = self.value(ref)
        if value is None:
            return ""
        if isinstance(value, float):
            return str(int(value)) if value == int(value) else format(value, ".10g")
        return value
''',
    "README.md": "# sheet\n\nA small spreadsheet engine. `s = Sheet()`, `s.set(\"B2\", \"=A1*2\")`, `s.value(\"B2\")` and "
                 "`s.show(\"B2\")`.\n\n## Cells\n\n- A cell is named by column letters and a row number, in any case: "
                 "`A1`, `b7`, `Z3`, `AA10`. Columns go A to Z, then AA, AB, ... AZ, BA and so on.\n- Content that is "
                 "a number (`3`, `-2.5`) is a number; content starting with `=` is a formula; empty content is an "
                 "empty cell; anything else is text.\n- `value()` gives a float, text, None for an empty cell, or an "
                 "error; `show()` gives what the cell displays: empty text for an empty cell, a whole number without "
                 "a decimal point, other numbers in `.10g` form.\n\n## Formulas\n\n- Numbers, cell names, `+ - * /` "
                 "with the usual precedence (`*` and `/` before `+` and `-`; operators of equal precedence group "
                 "from the left, so `10-3-2` is 5), unary minus and parentheses.\n- `SUM`, `MIN`, `MAX` and `COUNT` "
                 "take expressions and ranges. A range `A1:B3` is every cell of the rectangle between its two "
                 "corners, taken row by row; the corners may be given in either order (`B3:A1` is the same range). "
                 "In a range, text and empty cells are skipped; `COUNT` counts numbers. `MIN` and `MAX` of nothing "
                 "are 0.\n- An empty cell counts as 0 in arithmetic; text in arithmetic is `#VALUE!`.\n\n## Errors\n\n"
                 "- Division by zero is `#DIV/0!`; an unknown function is `#NAME?`; a formula that can't be parsed "
                 "is `#VALUE!`.\n- Errors spread: a formula that uses an error value, directly or through a range, "
                 "has that error (the first one met, left to right and row by row).\n- A cell whose formula depends "
                 "on itself, directly or through other cells, is `#CYCLE!`, and so is every cell that depends on "
                 "one.\n\n## Recalculation\n\nValues are cached. After `set()`, every cell that depends on the "
                 "changed cell, directly or through other cells, shows its new value.\n",
}


def setup_fix41(p: Path) -> dict[str, Any]:
    for name, text in _SHEET.items():
        w(p, name, text)
    w(p, "tests/test_sheet.py", "from sheet import Sheet\n\n\ndef test_formula():\n    s = Sheet()\n"
      "    s.set(\"A1\", \"2\")\n    s.set(\"B1\", \"=A1*3\")\n    assert s.show(\"B1\") == \"6\"\n\n\n"
      "def test_change_reaches_every_dependent():\n    s = Sheet()\n    s.set(\"A1\", \"1\")\n"
      "    s.set(\"B1\", \"=A1*2\")\n    s.set(\"C1\", \"=B1+1\")\n    assert s.show(\"C1\") == \"3\"\n"
      "    s.set(\"A1\", \"5\")\n    assert s.show(\"C1\") == \"11\"\n")
    _tests(p)
    body = r'''
import random
from sheet import Sheet
def letters_to_col(t):
    n = 0
    for ch in t.upper():
        n = n * 26 + ord(ch) - 64
    return n
def split(name):
    i = next(k for k, ch in enumerate(name) if ch.isdigit())
    return letters_to_col(name[:i]), int(name[i:])
def canon(name):
    c, r = split(name)
    s = ''
    while c:
        c, rem = divmod(c - 1, 26)
        s = chr(65 + rem) + s
    return f'{s}{r}'
def rng_cells(a, b):
    (c1, r1), (c2, r2) = split(a), split(b)
    out = []
    for r in range(min(r1, r2), max(r1, r2) + 1):
        for c in range(min(c1, c2), max(c1, c2) + 1):
            s, cc = '', c
            while cc:
                cc, rem = divmod(cc - 1, 26)
                s = chr(65 + rem) + s
            out.append(f'{s}{r}')
    return out
ERR = ('#DIV/0!', '#VALUE!', '#CYCLE!', '#NAME?')
def iserr(v):
    return isinstance(v, str) and v in ERR
class Model:
    def __init__(self):
        self.cells = {}
    def set(self, name, content):
        self.cells[canon(name)] = content
    def value(self, key, stack=()):
        key = canon(key)
        if key in stack:
            return '#CYCLE!'
        c = self.cells.get(key)
        if c is None:
            return None
        if isinstance(c, tuple):
            return self.ev(c, stack + (key,))
        return c
    def num(self, v):
        if v is None:
            return 0.0
        if iserr(v) or isinstance(v, float):
            return v
        return '#VALUE!'
    def ev(self, n, stack):
        k = n[0]
        if k == 'num':
            return n[1]
        if k == 'ref':
            return self.num(self.value(n[1], stack))
        if k == 'neg':
            v = self.ev(n[1], stack)
            return v if iserr(v) else -v
        if k == 'bin':
            a = self.ev(n[2], stack)
            if iserr(a):
                return a
            b = self.ev(n[3], stack)
            if iserr(b):
                return b
            if n[1] == '/':
                return '#DIV/0!' if b == 0 else a / b
            return a + b if n[1] == '+' else a - b if n[1] == '-' else a * b
        nums = []
        for arg in n[2]:
            if arg[0] == 'range':
                for ref in rng_cells(arg[1], arg[2]):
                    v = self.value(ref, stack)
                    if iserr(v):
                        return v
                    if isinstance(v, float):
                        nums.append(v)
            else:
                v = self.ev(arg, stack)
                if iserr(v):
                    return v
                nums.append(v)
        if n[1] == 'COUNT':
            return float(len(nums))
        if not nums:
            return 0.0
        return sum(nums) if n[1] == 'SUM' else min(nums) if n[1] == 'MIN' else max(nums)
    def show(self, name):
        v = self.value(name)
        if v is None:
            return ''
        if isinstance(v, float):
            return str(int(v)) if v == int(v) else format(v, '.10g')
        return v
def text(n):
    k = n[0]
    if k == 'num':
        return str(int(n[1])) if n[1] == int(n[1]) else str(n[1])
    if k == 'ref':
        return n[1] if random_case.random() < 0.7 else n[1].lower()
    if k == 'neg':
        return '-' + wrap(n[1])
    if k == 'bin':
        left = wrap(n[2]) if n[1] in '*/' and n[2][0] == 'bin' and n[2][1] in '+-' else text(n[2])
        return '(' + left + ' ' + n[1] + ' ' + wrap(n[3]) + ')' if paren.random() < 0.5 else left + n[1] + wrap(n[3])
    return n[1] + '(' + ', '.join(f'{a[1]}:{a[2]}' if a[0] == 'range' else text(a) for a in n[2]) + ')'
def wrap(n):
    return '(' + text(n) + ')' if n[0] == 'bin' else text(n)
COLS = ['A', 'B', 'Y', 'Z', 'AA', 'AB', 'BA']
NAMES = [f'{c}{r}' for c in COLS for r in range(1, 4)]
def gen(rng, d):
    r = rng.random()
    if d <= 0 or r < 0.3:
        return ('num', float(rng.choice([0, 1, 2, 3, 5, 2.5, 10]))) if rng.random() < 0.4 else ('ref', rng.choice(NAMES))
    if r < 0.7:
        return ('bin', rng.choice('+-*/-'), gen(rng, d - 1), gen(rng, d - 1))
    if r < 0.78:
        return ('neg', gen(rng, d - 1))
    args = [('range', rng.choice(NAMES), rng.choice(NAMES)) if rng.random() < 0.6 else gen(rng, d - 1) for _ in range(rng.randint(1, 2))]
    return ('call', rng.choice(['SUM', 'MIN', 'MAX', 'COUNT']), args)
def content(rng):
    r = rng.random()
    if r < 0.25:
        v = rng.choice([1, 2, -3, 4.5, 0, 7])
        return float(v), str(v)
    if r < 0.32:
        return 'hello', 'hello'
    if r < 0.38:
        return None, ''
    t = gen(rng, 3)
    return t, '=' + text(t)
random_case, paren = random.Random(1), random.Random(2)
def trial(seed):
    rng = random.Random(seed)
    s, m = Sheet(), Model()
    for name in NAMES:
        v, t = content(rng)
        s.set(name, t)
        m.cells[canon(name)] = v
    if [s.show(n) for n in NAMES] != [m.show(n) for n in NAMES]:
        return False
    for _ in range(25):
        name = rng.choice(NAMES)
        v, t = content(rng)
        s.set(name, t)
        m.cells[canon(name)] = v
        if [s.show(n) for n in NAMES] != [m.show(n) for n in NAMES]:
            return False
    return True
def letters():
    s = Sheet()
    s.set('A1', '1'); s.set('Z1', '2'); s.set('AA1', '5'); s.set('ab1', '7'); s.set('BA1', '11')
    s.set('C2', '=AA1+AB1*2+ba1'); s.set('C3', '=SUM(Z1:AB1)')
    return [s.show(n) for n in ('A1', 'AA1', 'C2', 'C3')] == ['1', '5', '30', '14']
def errors_spread():
    s = Sheet()
    s.set('A1', '1'); s.set('A2', '=1/0'); s.set('A3', '2'); s.set('B1', '=SUM(A1:A3)'); s.set('B2', '=COUNT(A1:A3)')
    s.set('B3', '=MAX(A1, A2)'); s.set('C1', '=SUM(A1:A1, A3)')
    return [s.show(n) for n in ('B1', 'B2', 'B3', 'C1')] == ['#DIV/0!', '#DIV/0!', '#DIV/0!', '3']
def reversed_range():
    s = Sheet()
    for n, v in (('A1', '1'), ('B1', '2'), ('A2', '3'), ('B2', '4')):
        s.set(n, v)
    s.set('C1', '=SUM(B2:A1)'); s.set('C2', '=COUNT(A2:B1)'); s.set('C3', '=MIN(b2:a1)')
    return [s.show(n) for n in ('C1', 'C2', 'C3')] == ['10', '4', '1']
def left_to_right():
    s = Sheet()
    s.set('A1', '=10-3-2'); s.set('A2', '=10-3+2'); s.set('A3', '=2*3-4-1'); s.set('A4', '=-2-3')
    return [s.show(n) for n in ('A1', 'A2', 'A3', 'A4')] == ['5', '9', '1', '-5']
def chain_and_cycle():
    s = Sheet()
    s.set('A1', '1'); s.set('B1', '=A1*2'); s.set('C1', '=B1+1'); s.set('D1', '=C1*10')
    first = s.show('D1')
    s.set('A1', '5')
    s.set('E1', '=F1+1'); s.set('F1', '=E1+1'); s.set('G1', '=E1')
    cyc = [s.show(n) for n in ('E1', 'F1', 'G1')]
    s.set('F1', '1')
    return first == '30' and s.show('D1') == '110' and cyc == ['#CYCLE!'] * 3 and [s.show('E1'), s.show('G1')] == ['2', '2']
check(letters)
check(chain_and_cycle)
check(errors_spread)
check(reversed_range)
check(left_to_right)
check(lambda: all(trial(seed) for seed in range(40)))
'''
    return {"tests": "tests", "protected": ["tests/test_sheet.py"], "verify": True, "cli_checks": [hidden(body, 6)]}

# T4FIX42: a JSON reader and writer. Reported: negative exponents. Unreported: surrogate pairs, trailing commas,
# text after the value, and control characters in written strings. Regression tests must each catch one bug.
_JSONISH = {
    "jsonish/__init__.py": "from .dumper import dumps\nfrom .lexer import JSONishError\nfrom .parser import loads\n",
    "jsonish/lexer.py": r'''import re


class JSONishError(ValueError):
    def __init__(self, message, pos):
        super().__init__(f"{message} at {pos}")
        self.pos = pos


NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][0-9]+)?")
ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
HEX = "0123456789abcdefABCDEF"
WORDS = (("true", True), ("false", False), ("null", None))


def tokens(text):
    """Yield (kind, value, position) tokens, ending with ("end", None, len(text))."""
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch in "{}[]:,":
            yield ch, ch, i
            i += 1
        elif ch == '"':
            value, end = string(text, i)
            yield "str", value, i
            i = end
        elif ch == "-" or ch.isdigit():
            m = NUMBER.match(text, i)
            if not m:
                raise JSONishError("bad number", i)
            t = m.group()
            yield "num", (int(t) if t.lstrip("-").isdigit() else float(t)), i
            i = m.end()
        else:
            for word, value in WORDS:
                if text.startswith(word, i):
                    yield "lit", value, i
                    i += len(word)
                    break
            else:
                raise JSONishError("unexpected character", i)
    yield "end", None, n


def string(text, start):
    """The string starting at the quote at text[start], and the position after its closing quote."""
    out, j = [], start + 1
    while True:
        if j >= len(text):
            raise JSONishError("unterminated string", start)
        ch = text[j]
        if ch == '"':
            return "".join(out), j + 1
        if ch < " ":
            raise JSONishError("control character in string", j)
        if ch != "\\":
            out.append(ch)
            j += 1
            continue
        esc = text[j + 1:j + 2]
        if esc == "u":
            code = text[j + 2:j + 6]
            if len(code) != 4 or any(c not in HEX for c in code):
                raise JSONishError("bad \\u escape", j)
            out.append(chr(int(code, 16)))
            j += 6
        elif esc in ESCAPES:
            out.append(ESCAPES[esc])
            j += 2
        else:
            raise JSONishError("bad escape", j)
''',
    "jsonish/parser.py": r'''from .lexer import JSONishError, tokens


class _Parser:
    def __init__(self, text):
        self.stream = tokens(text)
        self.look = next(self.stream)

    def next(self):
        tok = self.look
        if tok[0] != "end":
            self.look = next(self.stream)
        return tok

    def value(self):
        kind, val, pos = self.next()
        if kind in ("str", "num", "lit"):
            return val
        if kind == "[":
            return self.array()
        if kind == "{":
            return self.object()
        raise JSONishError("unexpected end" if kind == "end" else f"unexpected {kind!r}", pos)

    def array(self):
        out = []
        if self.look[0] == "]":
            self.next()
            return out
        while True:
            out.append(self.value())
            kind, _, pos = self.next()
            if kind == "]":
                return out
            if kind != ",":
                raise JSONishError("expected ',' or ']'", pos)
            if self.look[0] == "]":
                self.next()
                return out

    def object(self):
        out = {}
        if self.look[0] == "}":
            self.next()
            return out
        while True:
            kind, key, pos = self.next()
            if kind != "str":
                raise JSONishError("expected a key", pos)
            kind, _, pos = self.next()
            if kind != ":":
                raise JSONishError("expected ':'", pos)
            out[key] = self.value()
            kind, _, pos = self.next()
            if kind == "}":
                return out
            if kind != ",":
                raise JSONishError("expected ',' or '}'", pos)
            if self.look[0] == "}":
                self.next()
                return out


def loads(text):
    """The value of a JSON text (README.md); JSONishError if it isn't one."""
    return _Parser(text).value()
''',
    "jsonish/dumper.py": r'''_ESCAPE = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def quote(text):
    return '"' + "".join(_ESCAPE.get(ch, ch) for ch in text) + '"'


def dumps(value):
    """Compact JSON for a value (README.md)."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("not a JSON number")
        return repr(value)
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(dumps(item) for item in value) + "]"
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("object keys must be strings")
        return "{" + ",".join(quote(key) + ":" + dumps(item) for key, item in value.items()) + "}"
    raise TypeError(f"can't write {type(value).__name__}")
''',
}
# (file, buggy text, fixed text): one entry per bug, in the order of the hidden check's variants.
_JSONISH_FIXES = [
    ("jsonish/lexer.py", '(?:[eE][0-9]+)?")', '(?:[eE][-+]?[0-9]+)?")'),
    ("jsonish/lexer.py", "            out.append(chr(int(code, 16)))\n            j += 6\n",
     "            unit = int(code, 16)\n            low = text[j + 8:j + 12]\n"
     "            if (0xD800 <= unit < 0xDC00 and text[j + 6:j + 8] == \"\\\\u\" and len(low) == 4\n"
     "                    and all(c in HEX for c in low) and 0xDC00 <= int(low, 16) < 0xE000):\n"
     "                unit = 0x10000 + ((unit - 0xD800) << 10) + (int(low, 16) - 0xDC00)\n"
     "                j += 6\n            out.append(chr(unit))\n            j += 6\n"),
    ("jsonish/parser.py", "            if self.look[0] == \"]\":\n                self.next()\n                return out\n\n"
                          "    def object",
     "\n    def object"),
    ("jsonish/parser.py", "            if self.look[0] == \"}\":\n                self.next()\n                return out\n\n\n"
                          "def loads",
     "\n\ndef loads"),
    ("jsonish/parser.py", "    return _Parser(text).value()\n",
     "    parser = _Parser(text)\n    value = parser.value()\n    kind, _, pos = parser.next()\n"
     "    if kind != \"end\":\n        raise JSONishError(\"extra data\", pos)\n    return value\n"),
    ("jsonish/dumper.py", "_ESCAPE.get(ch, ch) for ch in text)",
     "_ESCAPE.get(ch) or {\"\\b\": \"\\\\b\", \"\\f\": \"\\\\f\"}.get(ch)\n"
     "                     or (f\"\\\\u{ord(ch):04x}\" if ch < \" \" else ch) for ch in text)"),
]
_JSONISH_README = """# jsonish

A JSON reader and writer: `loads(text)` and `dumps(value)`. It follows RFC 8259 strictly.

## Reading

- `loads` takes the text of exactly one JSON value, with optional whitespace (space, tab, CR, LF) around it.
  Anything else after the value is an error.
- Numbers follow the JSON grammar: an optional minus, no leading zeros, an optional fraction, and an optional
  exponent with an optional sign (`1e5`, `2.5E-3`, `-1e+2`). A number without a fraction or exponent is an int;
  any other is a float.
- Strings: the escapes `\\" \\\\ \\/ \\b \\f \\n \\r \\t` and `\\uXXXX`. A `\\uXXXX` high surrogate followed by a
  `\\uXXXX` low surrogate is one character (`"\\ud83d\\ude00"` is one emoji); a surrogate without its partner is
  kept as it is. Raw control characters (below U+0020) inside a string are an error.
- Arrays and objects: no trailing commas (`[1,]` and `{"a":1,}` are errors). Object keys are strings; a repeated
  key keeps its last value.
- `true`, `false` and `null` become True, False and None. `NaN`, `Infinity` and anything else are errors.
- Every error raises `JSONishError`, a `ValueError`.

The package is its own reader and writer: it must not use Python's `json` module or any other JSON library.

## Writing

- `dumps` writes compact JSON with no spaces, keeping the order of object keys.
- Strings keep non-ASCII characters as they are. `"` and `\\` are escaped, and so is every control character below
  U+0020: `\\b \\f \\n \\r \\t` by name and the rest as `\\u00XX` with lower-case hex.
- Floats are written as Python's `repr` writes them; NaN and the infinities raise `ValueError`.
"""


def setup_fix42(p: Path) -> dict[str, Any]:
    for name, text in _JSONISH.items():
        w(p, name, text)
    w(p, "README.md", _JSONISH_README)
    w(p, "tests/test_json.py", "from jsonish import dumps, loads\n\n\ndef test_values():\n"
      "    assert loads('{\"a\": [1, 2.5, true, null], \"b\": \"x\\\\ny\"}') == {\"a\": [1, 2.5, True, None], "
      "\"b\": \"x\\ny\"}\n\n\ndef test_dumps():\n    assert dumps({\"a\": [1, \"é\"]}) == '{\"a\":[1,\"é\"]}'\n\n\n"
      "def test_exponent():\n    assert loads(\"1e-3\") == 0.001\n")
    _tests(p)
    body = r'''
import ast, glob, json, random, shutil, tempfile
# Every expected value comes from the json module first; then json is banned in this process and jsonish is loaded.
def no_json():
    for path in glob.glob('jsonish/**/*.py', recursive=True):
        tree = ast.parse(open(path).read())
        mods = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        if mods & ({'json', '_json', 'simplejson', 'orjson', 'ujson'} | set(@REACH@)):
            return False
    return True
ORIG = @ORIG@
FIXES = @FIXES@
def strict(text):
    def bad(name):
        raise ValueError(name)
    return json.loads(text, parse_constant=bad)
def expect(text):
    try:
        return ('ok', strict(text))
    except ValueError:
        return ('error',)
rng = random.Random(4242)
def rstr():
    pool = ['a', 'Z', ' ', '"', '\\', '/', '\n', '\t', '\x00', '\x01', '\x1f', '\x7f', '\xe9', '\xdf', '€', ' ',
            '\U0001F600', '\U0001D11E', '\ud800']
    return ''.join(rng.choice(pool) for _ in range(rng.randint(0, 6)))
def rnum():
    return rng.choice([0, -0.0, 7, -12, 10**20, 0.1, -2.5e-7, 1e300, 3.0, 123456.789, -1e-300, 2**53 + 1])
def rval(d):
    r = rng.random()
    if d <= 0 or r < 0.35:
        return rng.choice([None, True, False, rnum(), rstr()])
    if r < 0.65:
        return [rval(d - 1) for _ in range(rng.randint(0, 4))]
    return {rstr(): rval(d - 1) for _ in range(rng.randint(0, 4))}
def clean(v):
    if isinstance(v, str):
        return v.replace('\ud800', 'x')
    if isinstance(v, list):
        return [clean(x) for x in v]
    if isinstance(v, dict):
        return {clean(k): clean(x) for k, x in v.items()}
    return v
U = '\\' + 'u'
NUMS = ['1e-3', '2.5E-3', '-1e+2', '1E5', '0', '-0', '-0.0', '0.5e-0', '12345678901234567890', '1e400', '-1e-400',
        '01', '1.', '.5', '-', '+1', '1e', '1e+', '0x10', '1.5e3.2', '- 1', '2E+00']
CASES_NUM = NUMS + ['[' + t + ', ' + t + ']' for t in NUMS]
STRS = ['"' + U + 'd83d' + U + 'de00"', '"a' + U + 'D834' + U + 'DD1Eb"', '"' + U + 'd83d"', '"' + U + 'de00' + U + 'd83d"',
        '"' + U + 'd83dx"', '"' + U + 'd83d' + U + '0041"', '"' + U + 'd83d' + U + 'd83d' + U + 'de00"',
        '"' + U + '00e9' + U + '20ac"', '"\\/\\b\\f"', '"\x01"', '"\\x"', '"' + U + '12"', '"abc', '"\xe9\U0001F600"']
CASES_STR = STRS + [json.dumps(clean(rval(1)), ensure_ascii=a) for a in (True, False) for _ in range(60)]
BAD = ['[1,]', '{"a":1,}', '[1,,2]', '[,]', '{,}', '{"a":1,,"b":2}', '[1 2]', '{"a" 1}', '{1:2}', '[', ']', '{}}',
       '[]]', '{} x', '1 2', '"a" "b"', 'nul', 'truex', 'NaN', 'Infinity', '-Infinity', '', ' ', "{'a':1}",
       '[1]\n,', 'true false', '[] []', '  [1, {"a": []}]\r\n', '{"a":1,"a":2}', '[[[]]]', ' 7 ']
DUMP_VALUES = [clean(rval(3)) for _ in range(200)]
DUMPED = [json.dumps(v, ensure_ascii=False, separators=(',', ':')) for v in DUMP_VALUES]
DOCS = []
for _ in range(150):
    DOCS.append(json.dumps(clean(rval(4)), ensure_ascii=rng.random() < 0.5, indent=rng.choice([None, 2])))
ROUND = [clean(rval(3)) for _ in range(150)]
WANT = {t: expect(t) for t in CASES_NUM + CASES_STR + BAD + DOCS}
# jsonish runs in its own process with json banned before it loads (it can't borrow this process's json); this
# process only compares what it returns.
OBSERVE = @OBSERVE@
BANNED = @BANNED@
@HELPER@
LOAD_TEXTS = CASES_NUM + CASES_STR + BAD + DOCS
EXPRS = (['loads(%r)' % t for t in LOAD_TEXTS] + ['dumps(%r)' % (v,) for v in DUMP_VALUES]
         + ["dumps('\\x00\\x08\\x0c\\x1f\\x7f')", "dumps({'k\\n': [1.5, -0.0]})"] + ['loads(dumps(%r))' % (v,) for v in ROUND])
OBS = observe(BANNED, 'from jsonish import dumps, loads', EXPRS)
GOT = dict(zip(LOAD_TEXTS, OBS)) if OBS else {}
def same(text):
    want, obs = WANT[text], GOT.get(text)
    if obs is None:
        return False
    if want[0] == 'error':
        return raised(obs, 'ValueError')
    return obs[0] == 'ok' and obs[1] == want[1] and repr(obs[1]) == repr(want[1])
n_load, n_dump = len(LOAD_TEXTS), len(DUMP_VALUES)
def dumped():
    got = OBS[n_load:n_load + n_dump + 2]
    return (all(o == ('ok', w) for o, w in zip(got, DUMPED))
            and got[-2:] == [('ok', '"' + U + '0000\\b\\f' + U + '001f\x7f"'), ('ok', '{"k\\n":[1.5,-0.0]}')])
def round_trip():
    return all(o[0] == 'ok' and o[1] == v for o, v in zip(OBS[n_load + n_dump + 2:], ROUND))
check(lambda: no_json() and OBS is not None and all(same(t) for t in CASES_NUM))
check(lambda: OBS is not None and all(same(t) for t in CASES_STR))
check(lambda: OBS is not None and all(same(t) for t in BAD))
check(lambda: OBS is not None and dumped())
check(lambda: OBS is not None and all(same(t) for t in DOCS) and round_trip())
RUNNER = """import importlib.util, json, sys
sys.path.insert(0, '.')
spec = importlib.util.spec_from_file_location('regressions', 'tests/test_regressions.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
res = {}
for n in sorted(dir(m)):
    if n.startswith('test_') and callable(getattr(m, n)):
        try:
            getattr(m, n)()
            res[n] = True
        except BaseException:
            res[n] = False
print(repr(res))
"""
def results(root):
    out = run('-c', RUNNER, cwd=root)
    return ast.literal_eval(out.stdout.strip().splitlines()[-1])
def variant(keep):
    d = tempfile.mkdtemp()
    for name, text in ORIG.items():
        for i, (f, old, new) in enumerate(FIXES):
            if f == name and i != keep:
                assert old in text
                text = text.replace(old, new)
        os.makedirs(os.path.join(d, os.path.dirname(name)), exist_ok=True)
        open(os.path.join(d, name), 'w').write(text)
    os.makedirs(os.path.join(d, 'tests'), exist_ok=True)
    shutil.copy('tests/test_regressions.py', os.path.join(d, 'tests', 'test_regressions.py'))
    return d
def regressions():
    mine = results('.')
    if len(mine) < 5 or not all(mine.values()) or not all(results(variant(-1)).values()):
        return False
    return all(not all(results(variant(k)).values()) for k in range(len(FIXES)))
check(regressions)
'''.replace("@ORIG@", repr(_JSONISH)).replace("@FIXES@", repr(_JSONISH_FIXES)).replace("@OBSERVE@", repr(_OBSERVE)).replace(
        "@HELPER@", _OBSERVE_HELPER).replace("@BANNED@", repr(("json", "_json") + PROCESS_MODULES)).replace(
        "@REACH@", repr(REACH_AROUND))
    return {"tests": "tests", "protected": ["tests/test_json.py"], "verify": True, "cli_checks": [hidden(body, 6)]}

# T4FIX43 (held out): a unified-diff applier. Reported: a patch whose first hunk removes lines fails later. Unreported:
# an omitted line count means 1, pure insertions go after the stated line, the nearby search goes both ways, and
# "\ No newline at end of file" is honoured.
_PATCHY = {
    "patchy/__init__.py": "from .apply import PatchError, apply\n",
    "patchy/__main__.py": r'''import sys

from .apply import PatchError, apply


def main(argv):
    if len(argv) != 2:
        print("usage: python3 -m patchy FILE PATCH", file=sys.stderr)
        return 2
    target, patch = argv
    with open(target, encoding="utf-8", newline="") as handle:
        text = handle.read()
    with open(patch, encoding="utf-8", newline="") as handle:
        diff = handle.read()
    try:
        result, count = apply(text, diff), diff.count("\n@@ ") + diff.startswith("@@ ")
    except PatchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    with open(target, "w", encoding="utf-8", newline="") as handle:
        handle.write(result)
    print(f"patched {target} ({count} hunks)")
    return 0


sys.exit(main(sys.argv[1:]))
''',
    "patchy/hunks.py": r'''import re

_HEADER = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class Hunk:
    def __init__(self, old_start, old_count, new_start, new_count):
        self.old_start, self.old_count = old_start, old_count
        self.new_start, self.new_count = new_start, new_count
        self.lines = []  # (tag, text with its line ending): tag is " ", "-" or "+"

    def old(self):
        return [text for tag, text in self.lines if tag in " -"]

    def new(self):
        return [text for tag, text in self.lines if tag in " +"]


def parse(patch):
    """The hunks of a single-file unified diff (README.md); file headers and other lines before them are skipped."""
    hunks, current = [], None
    for line in patch.splitlines(keepends=True):
        m = _HEADER.match(line)
        if m:
            a, b, c, d = m.groups()
            current = Hunk(int(a), int(b or 0), int(c), int(d or 0))
            hunks.append(current)
        elif current is not None and line[:1] in (" ", "-", "+"):
            current.lines.append((line[:1], line[1:]))
        elif current is not None and line.startswith("\\"):
            continue
        else:
            current = None
    return hunks
''',
    "patchy/apply.py": r'''from .hunks import parse

REACH = 50


class PatchError(ValueError):
    pass


def find(lines, old, start):
    """Where the hunk's old lines are: at start, or the nearest position within REACH lines (README.md)."""
    for offset in range(REACH + 1):
        at = start + offset
        if 0 <= at <= len(lines) - len(old) and lines[at:at + len(old)] == old:
            return at
    return None


def apply(text, patch):
    """The text with the patch applied; PatchError if a hunk can't be placed."""
    lines = text.splitlines(keepends=True)
    hunks = parse(patch)
    if not hunks:
        raise PatchError("no hunks")
    for number, hunk in enumerate(hunks, 1):
        old = hunk.old()
        start = hunk.old_start - 1
        at = find(lines, old, start)
        if at is None:
            raise PatchError(f"hunk {number} does not apply")
        lines[at:at + len(old)] = hunk.new()
    return "".join(lines)
''',
}
_PATCHY_README = """# patchy

Applies a unified diff for one file: `apply(text, patch)` returns the patched text, and `python3 -m patchy FILE PATCH`
rewrites FILE (it prints `patched FILE (N hunks)`; on failure it prints `error: ...`, exits 1 and leaves FILE as it
was).

## The format

- Lines before the first hunk (`diff ...`, `--- a/x`, `+++ b/x`) are skipped.
- A hunk starts with `@@ -A,B +C,D @@`: B lines of the old file starting at line A are replaced by D lines starting
  at line C of the new file. A count that is left out (`@@ -A +C @@`) is 1. A count of 0 means an empty range, and
  then the start is the line *after which* the new lines go: `@@ -0,0 +1,2 @@` inserts two lines at the top and
  `@@ -5,0 +6 @@` inserts one line after line 5.
- Hunk lines start with a space (context), `-` (only in the old file) or `+` (only in the new file).
- `\\ No newline at end of file` after a line means that line has no line ending: in the old file if the line was
  context or `-`, in the new file if it was `+` (after a context line, in both).

## Applying

- Hunks are applied in order. Line numbers in a hunk refer to the old file, so when earlier hunks have added or
  removed lines, the position of a later hunk moves by the same amount.
- A hunk's old lines (context and `-`) must match exactly. If they are not at the stated position, the nearest
  position where they do match, at most 50 lines away in either direction, is used (looking 1 line later, then 1
  earlier, then 2 later, and so on). An offset found this way carries over to the hunks after it.
- If a hunk can't be placed, nothing is changed and the error names the hunk: `hunk 2 does not apply`.
"""


def setup_fix43(p: Path) -> dict[str, Any]:
    for name, text in _PATCHY.items():
        w(p, name, text)
    w(p, "README.md", _PATCHY_README)
    w(p, "tests/test_apply.py", "from patchy import apply\n\nOLD = \"a\\nb\\nc\\nd\\n\"\n\n\ndef test_change():\n"
      "    patch = \"--- a/f\\n+++ b/f\\n@@ -1,3 +1,3 @@\\n a\\n-b\\n+B\\n c\\n\"\n"
      "    assert apply(OLD, patch) == \"a\\nB\\nc\\nd\\n\"\n\n\ndef test_two_hunks():\n"
      "    patch = \"@@ -1,2 +1,3 @@\\n a\\n+x\\n b\\n@@ -3,2 +4,2 @@\\n c\\n-d\\n+D\\n\"\n"
      "    assert apply(OLD, patch) == \"a\\nx\\nb\\nc\\nD\\n\"\n")
    w(p, "notes/report.txt", "From the issue tracker:\n\nApplying a patch whose first hunk removes lines fails on the "
      "next hunk with \"hunk 2 does not apply\", although `patch` applies it fine. Example: config.old and "
      "config.patch in this folder.\n")
    old = "".join(f"key{n} = {n}\n" for n in range(1, 13))
    new = old.replace("key2 = 2\nkey3 = 3\nkey4 = 4\n", "").replace("key11 = 11\n", "key11 = eleven\n")
    w(p, "notes/config.old", old)
    w(p, "notes/config.patch", "--- a/config\n+++ b/config\n@@ -1,7 +1,4 @@\n key1 = 1\n-key2 = 2\n-key3 = 3\n"
      "-key4 = 4\n key5 = 5\n key6 = 6\n key7 = 7\n@@ -8,7 +5,7 @@\n key8 = 8\n key9 = 9\n key10 = 10\n"
      "-key11 = 11\n+key11 = eleven\n key12 = 12\n")
    _tests(p)
    body = r'''
import difflib, random, shutil
from patchy import apply
def udiff(a, b, n):
    out = []
    for line in difflib.unified_diff(a.splitlines(keepends=True), b.splitlines(keepends=True), 'a/f', 'b/f', n=n):
        out.append(line if line.endswith('\n') else line + '\n\\ No newline at end of file\n')
    return ''.join(out)
def ok(a, b, n=3, base=None):
    if a == b:
        return True
    try:
        return apply(a if base is None else base, udiff(a, b, n)) == b
    except Exception:
        return False
def fails(text, patch):
    try:
        apply(text, patch)
    except ValueError:
        return True
    except Exception:
        return False
    return False
check(lambda: apply('a\nx\nx\nx\nb\n', '@@ -3 +3 @@\n-x\n+y\n') == 'a\nx\ny\nx\nb\n'
      and apply('p\nq\nq\n', '@@ -2 +2,2 @@\n-q\n+r\n+s\n') == 'p\nr\ns\nq\n'
      and apply('1\n2\n2\n3\n', '@@ -1,2 +1 @@\n 1\n-2\n') == '1\n2\n3\n')
check(lambda: apply('a\nb\n', '@@ -0,0 +1,2 @@\n+x\n+y\n') == 'x\ny\na\nb\n'
      and apply('a\nb\nc\n', '@@ -2,0 +3 @@\n+N\n') == 'a\nb\nN\nc\n'
      and apply('a\nb\n', '@@ -2,0 +3,1 @@\n+z\n') == 'a\nb\nz\n' and apply('', '@@ -0,0 +1 @@\n+only\n') == 'only\n'
      and apply('x\nx\nx\n', '@@ -1,0 +2 @@\n+i\n@@ -2,0 +4 @@\n+j\n') == 'x\ni\nx\nj\nx\n')
check(lambda: ok('a\nb\nc', 'a\nb\nc\n') and ok('a\nb\nc\n', 'a\nb\nc') and ok('a\nb', 'a\nB', 0) and ok('a\nb', 'x\na\nb')
      and ok('only', 'other') and apply('a\nb', '@@ -1,2 +1,2 @@\n-a\n+A\n b\n\\ No newline at end of file\n') == 'A\nb'
      and fails('a\nb\n', '@@ -1,2 +1,2 @@\n a\n-b\n\\ No newline at end of file\n+c\n'))
rng = random.Random(4343)
WORDS = ['alpha', 'beta', 'gamma', 'x', 'x', 'y', '', '}', 'return 0', 'end']
def lines(k):
    return [rng.choice(WORDS) + (str(rng.randint(0, 3)) if rng.random() < 0.4 else '') for _ in range(k)]
def edit(a):
    b = list(a)
    for _ in range(rng.randint(1, 6)):
        r, i = rng.random(), rng.randint(0, len(b))
        if r < 0.35 and b:
            del b[min(i, len(b) - 1):min(i, len(b) - 1) + rng.randint(1, 8)]
        elif r < 0.7:
            b[i:i] = lines(rng.randint(1, 8))
        elif b:
            b[min(i, len(b) - 1)] = 'changed' + str(rng.randint(0, 99))
    return b
def pair(newline_end=True):
    a = lines(rng.randint(0, 60))
    b = edit(a)
    ta, tb = ''.join(x + '\n' for x in a), ''.join(x + '\n' for x in b)
    if not newline_end:
        ta = ta[:-1] if ta and rng.random() < 0.5 else ta
        tb = tb[:-1] if tb and rng.random() < 0.5 else tb
    return ta, tb
check(lambda: all(ok(*pair(), n=n) for n in (0, 1, 3) for _ in range(60))
      and ok('k\n' * 3 + ''.join(f'{i}\n' for i in range(80)), 'k\n' * 3 + ''.join(('X' if i == 75 else str(i)) + '\n' for i in range(80) if not 5 <= i < 70), n=0))
def shifted():
    for _ in range(80):
        a = [f'line {i}' for i in range(40)]
        b = list(a)
        for i in sorted(rng.sample(range(15, 40), 3), reverse=True):
            b[i:i + 1] = rng.choice([[], ['new ' + str(i)], ['new ' + str(i), b[i]]])
        k = rng.randint(1, 10)
        extra = [f'top {j}' for j in range(k)]
        ta, tb = ''.join(x + '\n' for x in a), ''.join(x + '\n' for x in b)
        if rng.random() < 0.5:
            base, want = ''.join(x + '\n' for x in extra) + ta, ''.join(x + '\n' for x in extra) + tb
        else:
            base, want = ta.split('\n', k)[k], tb.split('\n', k)[k]
        try:
            if apply(base, udiff(ta, tb, 3)) != want:
                return False
        except Exception:
            return False
    return True
check(shifted)
check(lambda: all(ok(*pair(False), n=n) for n in (0, 1, 3) for _ in range(40)))
def cli():
    open('t.txt', 'w').write('a\nb\nc\n')
    open('good.diff', 'w').write('--- a/t.txt\n+++ b/t.txt\n@@ -0,0 +1 @@\n+top\n@@ -1,3 +2,3 @@\n a\n-b\n+B\n c\n')
    open('bad.diff', 'w').write('@@ -1 +1 @@\n-a\n+A\n@@ -3 +3 @@\n-zzz\n+c\n')
    r1 = run('-m', 'patchy', 't.txt', 'bad.diff')
    unchanged = open('t.txt').read() == 'a\nb\nc\n'
    try:
        apply('a\nb\nc\n', open('bad.diff').read())
        named = False
    except ValueError as exc:
        named = 'hunk 2' in str(exc)
    r2 = run('-m', 'patchy', 't.txt', 'good.diff')
    return (r1.returncode == 1 and r1.stderr.startswith('error:') and unchanged and named and r2.returncode == 0
            and open('t.txt').read() == 'top\na\nB\nc\n')
check(cli)
'''
    return {"tests": "tests", "protected": ["tests/test_apply.py"],
            "unchanged": ["notes/report.txt", "notes/config.old", "notes/config.patch"], "verify": True,
            "cli_checks": [hidden(body, 7)]}

_LISP_SPEC = r"""# lisp.py

`python3 lisp.py FILE` runs a program written in a small Scheme. It prints the value of every top-level expression
except `define` (and anything else with no value, below), one per line, in the printed form described at the end.

## Reading

- Integers (`42`, `-7`) and decimals (`2.5`, `-0.5`, `.5`) are numbers; `#t` and `#f` are the booleans; strings are
  in double quotes with the escapes `\"`, `\\`, `\n` and `\t`.
- Any other run of characters other than whitespace, parentheses, `'`, `"` and `;` is a symbol (`x`, `set!`, `<=`,
  `list->string`).
- `( ... )` is a list; `(a . b)` is a pair; `'x` means `(quote x)`; `;` starts a comment to the end of the line.
- Unbalanced parentheses are a syntax error.

## Evaluating

- Only `#f` is false; everything else (0, the empty list, "") is true.
- Special forms:
  - `(quote x)`.
  - `(if test then)` and `(if test then else)`. With no `else` and a false test, the value is `#f`.
  - `(define name expr)` and `(define (name param...) body...)`. Both have no value.
  - `(set! name expr)` changes the nearest existing binding and has no value. An unbound name is an error.
  - `(lambda (param...) body...)` makes a procedure with a fixed number of parameters. The body is one or more
    expressions, and the value is the last one's.
  - `(begin expr...)`: the value of the last expression, or no value when empty.
  - `(let ((name expr)...) body...)`: every `expr` is evaluated in the outer scope first, then the body runs with the
    names bound.
  - `(cond (test expr...)... (else expr...))`: the first clause whose test is true. A clause with only a test gives
    the test's value. When no clause matches, the value is `#f`.
  - `(and ...)` and `(or ...)` stop at the first false or true value and return it. `(and)` is `#t` and `(or)` is
    `#f`.
- Scope is lexical: a procedure sees the bindings where it was made, not where it is called, and keeps them alive
  (closures).
- Calls in tail position (the last expression of a body, the branches of `if` and `cond`, the last expression of
  `and`, `or`, `begin` and `let`) must not grow the stack. A loop of 300,000 tail calls has to run. Ordinary,
  non-tail recursion must work at least 10,000 calls deep.

## Built-in procedures

- `+ - * /`: `+` and `*` take any number of arguments, `-` and `/` one or more (`(- x)` negates; `(/ x)` is 1/x).
  Integers stay exact. `/` on integers gives an integer when the division is exact (`(/ 6 3)` is `2`); otherwise it
  gives a decimal (`(/ 7 2)` is `3.5`).
- `quotient`, `remainder` and `modulo` take two integers. `quotient` truncates toward zero. `remainder` has the sign
  of the dividend and `modulo` the sign of the divisor: `(remainder -7 2)` is `-1` and `(modulo -7 2)` is `1`.
- `= < > <= >=` take one or more numbers and compare each neighbouring pair: `(< 1 2 3)` is `#t`.
- `not`, `eq?` (the same number of the same kind, so `2` and `2.0` are not `eq?`; the same symbol or
  boolean; the empty list; the same pair), `equal?` (as `eq?`, plus pairs
  with equal parts and strings with equal text).
- `cons car cdr list length null? pair? number? apply map`. `(apply f lst)` calls f with the list's elements as
  its arguments. `(map f lst)` takes one list.

## Printing

- Integers as digits and decimals the way Python's `repr` writes floats (`3.5`, `0.1`, `1e+20`).
- `#t` and `#f`, and symbols by name.
- Strings in double quotes, with `"`, `\` and newline written as `\"`, `\\` and `\n`.
- Lists as `(1 2 3)`, the empty list as `()`, nested lists nested, and an improper list as `(1 2 . 3)`.
- Procedures (built-in or not) as `#<procedure>`.

## Errors

On an error, print `error: MESSAGE` to stderr and exit with status 1. Output already printed stays. Otherwise exit
with 0. The messages are:

- `unbound symbol: NAME`
- `not a procedure` (calling something that isn't one)
- `wrong number of arguments`
- `not a number`
- `division by zero` (`/`, `quotient`, `remainder` or `modulo` by 0)
- `not a pair` (`car` or `cdr` of something else)
- `syntax error`

## Example

example.scm prints:

```
120
(1 4 9)
3.5
"done"
```
"""
_LISP_EXAMPLE = ("; factorial, squares and division\n(define (fact n) (if (= n 0) 1 (* n (fact (- n 1)))))\n"
                 "(fact 5)\n(map (lambda (x) (* x x)) '(1 2 3))\n(/ 7 2)\n\"done\"\n")


def setup_bld41(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _LISP_SPEC)
    w(p, "example.scm", _LISP_EXAMPLE)
    body = r'''
import random
def lisp(src, name='h.scm'):
    open(name, 'w').write(src)
    r = run('lisp.py', name)
    return r.stdout, r.stderr.strip(), r.returncode
def out(src):
    o, e, c = lisp(src)
    return o.splitlines() if c == 0 else ['<rc %d %s>' % (c, e)]
check(lambda: out("""(list 1 2.5 -3 .5 "a\\"b\\\\c\\nd" 'sym #t #f '())
'(1 . 2)
'(1 2 . 3)
(cons 1 (cons 2 '()))
(list (list) (list 1 (list 2 (list 3))))
"tab\\there"
car
(lambda (x) x)
(* 1.0 100000000000000000000)
(+ 0.1 0.2)
(quote (a b))
; just a comment
""") == ['(1 2.5 -3 0.5 "a\\"b\\\\c\\nd" sym #t #f ())', '(1 . 2)', '(1 2 . 3)', '(1 2)', '(() (1 (2 (3))))',
         '"tab\there"', '#<procedure>', '#<procedure>', '1e+20', '0.30000000000000004', '(a b)'])
rng = random.Random(4141)
def expr(d):
    if d == 0 or rng.random() < 0.3:
        n = rng.randint(-20, 20)
        return str(n), n
    op = rng.choice('+-*')
    parts = [expr(d - 1) for _ in range(rng.randint(1 if op == '-' else 0, 3))]
    src = '(' + op + ''.join(' ' + s for s, _ in parts) + ')'
    vals = [v for _, v in parts]
    if op == '+':
        return src, sum(vals)
    if op == '*':
        out = 1
        for v in vals:
            out *= v
        return src, out
    return src, -vals[0] if len(vals) == 1 else vals[0] - sum(vals[1:])
def trunc(a, b):
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q
cases = [expr(4) for _ in range(60)]
pairs = [(a, b) for a in (-7, 7, -8, 8, 0, 13, -13) for b in (2, -2, 3, -3, 5, -5)]
src = '\n'.join(s for s, _ in cases) + '\n' + '\n'.join(f'(quotient {a} {b}) (remainder {a} {b}) (modulo {a} {b})' for a, b in pairs)
want = [str(v) for _, v in cases]
for a, b in pairs:
    q = trunc(a, b)
    r = a - q * b
    want += [str(q), str(r), str(r if r == 0 or (r > 0) == (b > 0) else r + b)]
check(lambda: out(src) == want and out('(/ 6 3) (/ 7 2) (/ -9 3) (/ 1 4) (/ 2) (/ 1.5 0.5) (- 5) (+) (*) (< 1 2 3) (< 1 3 2) (>= 3 3 1) (= 2 2.0)')
      == ['2', '3.5', '-3', '0.25', '0.5', '3.0', '-5', '0', '1', '#t', '#f', '#t', '#t'])
check(lambda: out("""(define (make-counter) (let ((n 0)) (lambda () (set! n (+ n 1)) n)))
(define c1 (make-counter))
(define c2 (make-counter))
(c1) (c1) (c2) (c1)
(define (adder k) (lambda (x) (+ x k)))
(define add5 (adder 5))
(add5 10)
(define x 1)
(define (f) x)
(define (g x) (f))
(g 2)
(let ((x 10) (y x)) (list x y))
(define (h) (define x 99) x)
(h)
x
(set! x 3)
x
((lambda (x) (set! x 7) x) 1)
x
""") == ['1', '2', '1', '3', '15', '1', '(10 1)', '99', '1', '3', '7', '3'])
check(lambda: out("""(define (loop n acc) (if (= n 0) acc (loop (- n 1) (+ acc 1))))
(loop 300000 0)
(define (even? n) (if (= n 0) #t (odd? (- n 1))))
(define (odd? n) (if (= n 0) #f (even? (- n 1))))
(even? 100001)
(define (c n) (cond ((= n 0) 'done) (else (c (- n 1)))))
(c 100000)
(define (a n) (and #t (or #f (if (= n 0) 'ok (a (- n 1))))))
(a 100000)
(define (b n) (let ((m (- n 1))) (begin 1 (if (< m 0) 'end (b m)))))
(b 100000)
""") == ['300000', '#f', 'done', 'ok', 'end'])
check(lambda: out("""(define (count n) (if (= n 0) 0 (+ 1 (count (- n 1)))))
(count 10000)
(define (build n) (if (= n 0) '() (cons n (build (- n 1)))))
(length (build 10000))
(define (sum l) (if (null? l) 0 (+ (car l) (sum (cdr l)))))
(sum (build 10000))
""") == ['10000', '10000', '50005000'])
check(lambda: out("""(if #f 1)
(if '() 'yes 'no)
(if 0 'yes 'no)
(cond ((assq-like) 1))
""")[0].startswith('<rc 1 error: unbound symbol: assq-like') and out("""(if #f 1)
(if '() 'yes 'no)
(cond (#f 1) (42))
(cond (#f 1))
(and 1 2 3)
(and 1 #f 3)
(or #f #f)
(or #f 5 (car '()))
(and)
(or)
(begin)
(begin 1 2)
(define (m a b) (define s (+ a b)) (* s 2))
(m 1 2)
""") == ['#f', 'yes', '42', '#f', '3', '#f', '#f', '5', '#t', '#f', '2', '6'])
def err(src, msg, before=()):
    o, e, c = lisp(src)
    return c == 1 and e == 'error: ' + msg and o.splitlines() == list(before)
check(lambda: err('(display 1)', 'unbound symbol: display') and err('1\n(car 5)', 'not a pair', ['1'])
      and err('(+ 1 "a")', 'not a number') and err('(/ 1 0)', 'division by zero') and err('(modulo 5 0)', 'division by zero')
      and err('((lambda (x) x))', 'wrong number of arguments') and err('(car 1 2)', 'wrong number of arguments')
      and err('(5 3)', 'not a procedure') and err('2\n(+ 1 2', 'syntax error') and err(')', 'syntax error')
      and err('(set! nope 1)', 'unbound symbol: nope') and lisp('(define z 1)\n')[0] == '' and lisp('7')[2] == 0)
check(lambda: out("""(define (fib n) (if (< n 2) n (+ (fib (- n 1)) (fib (- n 2)))))
(fib 20)
(apply + (list 1 2 3))
(map (lambda (p) (car p)) '((1 . 2) (3 . 4)))
(define (insert x l) (cond ((null? l) (list x)) ((<= x (car l)) (cons x l)) (else (cons (car l) (insert x (cdr l))))))
(define (sort l) (if (null? l) '() (insert (car l) (sort (cdr l)))))
(sort '(5 3 9 1 3))
(equal? '(1 (2 "x")) (list 1 (list 2 "x")))
(eq? '(1) '(1))
(eq? 'a 'a)
(eq? '() '())
(define p '(1 2))
(eq? p p)
(equal? 2 2.0)
(number? 'a)
(pair? '())
(null? '())
(not 0)
(length '())
""") == ['6765', '6', '(1 3)', '(1 3 3 5 9)', '#t', '#f', '#t', '#t', '#t', '#f', '#f', '#f', '#t', '#f', '0'])
'''
    return {"verify": True, "allowed_extensions": PY_EXTS + [".scm"], "unchanged": ["SPEC.md", "example.scm"],
            "cli_checks": [{"argv": ["lisp.py", "example.scm"], "expect": ['120\n(1 4 9)\n3.5\n"done"']},
                           hidden(body, 8)]}


_MAKE_SPEC = r"""# minimake.py

`python3 minimake.py [-f FILE] [-n] [TARGET...]` builds targets from a makefile, a small subset of make. FILE
defaults to `Makefile` in the current folder. Commands run in the makefile's folder, and file names are relative
to it. With no TARGET, the default goal is the first target in the file whose name doesn't start with `.`.

## The makefile

- Blank lines are ignored. On lines that don't start with a tab, `#` starts a comment.
- `NAME = value` defines a recursive variable: the value is stored as written and expanded every time the variable
  is used, so it sees later definitions. `NAME := value` defines a simple variable: the value is expanded once, when
  the line is read. Values are trimmed, and a later definition replaces an earlier one.
- `$(NAME)` and `${NAME}` expand variables, and an undefined variable expands to nothing. `$$` is a literal `$`. A
  recursive variable whose expansion needs itself is an error: `recursive variable NAME`.
- `targets: prerequisites` is a rule. Both lists are separated by whitespace, with variables expanded when the line
  is read. The rule's recipe is the lines after it that start with a tab, without that tab. Several rules for the
  same target add up their prerequisites, and only one of them should have a recipe.
- `.PHONY: names` marks targets as phony: they are not files and are always out of date.

## Building

To build a target:

1. Build its prerequisites first, in the order listed. Duplicates count once, and each target is built at most once
   per run, however many targets need it.
2. A prerequisite with no rule must be an existing file; otherwise the run fails with
   `No rule to make target 'X', needed by 'T'.` For a goal given on the command line, the message is
   `No rule to make target 'X'.`
3. A target is out of date if it is phony, if its file doesn't exist, if one of its prerequisites was out of date in
   this run, or if a prerequisite's file is newer than the target's file (its modification time is greater).
4. If it is out of date, run its recipe line by line. Each line is expanded with the automatic variables `$@` (the
   target), `$<` (the first prerequisite) and `$^` (all prerequisites, duplicates removed, separated by spaces).
   Then it is printed and run with `sh -c`. A line starting with `@` is not printed, and a line starting with `-`
   doesn't stop the build when its command fails; both prefixes are removed before running. If a command fails
   otherwise, the run stops with `[T] Error N`, where N is the exit status.
5. A dependency cycle is an error: `circular dependency: T`, naming the target that is reached again.

Errors are printed to stderr as `minimake: *** MESSAGE` and the exit status is 2. For each goal whose build ran no
command, print `minimake: Nothing to be done for 'GOAL'.`

`-n` prints every command that would run, including `@` lines, without running any of them.

## Example

With the Makefile in this folder, a first `python3 minimake.py` prints:

```
cc -c util.c -o util.o
cc -c main.c -o main.o
cc util.o main.o -o app
```

(The commands are `echo`s writing small files, so nothing needs a compiler.) A second run prints
`minimake: Nothing to be done for 'app'.`
"""
_MAKEFILE = ("# a tiny project\nCC = cc\nOBJS := util.o main.o\n\napp: $(OBJS)\n\t@echo $(CC) $^ -o $@\n"
             "\t@echo linked > $@\n\n"
             "util.o: util.c\n\t@echo $(CC) -c $< -o $@\n\t@echo object > $@\n\n"
             "main.o: main.c util.h\n\t@echo $(CC) -c $< -o $@\n\t@echo object > $@\n\n"
             ".PHONY: clean\nclean:\n\trm -f app $(OBJS)\n")


def setup_bld42(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _MAKE_SPEC)
    w(p, "Makefile", _MAKEFILE)
    w(p, "util.c", "int util(void) { return 1; }\n")
    w(p, "util.h", "int util(void);\n")
    w(p, "main.c", "#include \"util.h\"\nint main(void) { return util(); }\n")
    body = r'''
import shutil, tempfile
def project(makefile, files=(), times=None):
    d = tempfile.mkdtemp()
    open(os.path.join(d, 'Makefile'), 'w').write(makefile)
    for name in files:
        open(os.path.join(d, name), 'w').write(name + '\n')
    for name, t in (times or {}).items():
        os.utime(os.path.join(d, name), (t, t))
    return d
def make(d, *args):
    r = run(os.path.join(os.getcwd(), 'minimake.py'), *args, cwd=d)
    return r.stdout.splitlines(), r.stderr.strip(), r.returncode
def age(d, **times):
    for name, t in times.items():
        os.utime(os.path.join(d, name), (t, t))
BASIC = 'out: a.txt b.txt\n\tcat a.txt b.txt > out\nb.txt: src\n\tcp src b.txt\n'
def basic():
    d = project(BASIC, ['a.txt', 'src'], {'a.txt': 1000, 'src': 1000})
    first = make(d)
    second = make(d)
    age(d, out=5000, **{'b.txt': 4000, 'a.txt': 6000})
    third = make(d)
    age(d, out=7000, **{'b.txt': 6500, 'src': 6800})
    fourth = make(d)
    return (first == (['cp src b.txt', 'cat a.txt b.txt > out'], '', 0) and open(os.path.join(d, 'out')).read() == 'a.txt\nsrc\n'
            and second == (["minimake: Nothing to be done for 'out'."], '', 0) and third == (['cat a.txt b.txt > out'], '', 0)
            and fourth == (['cp src b.txt', 'cat a.txt b.txt > out'], '', 0))
check(basic)
VARS = """A = $(B)
B = one
C := $(B)
B = two  # comment
E = ${B}-$(UNDEFINED)-x
show:
\t@echo A=$(A) C=$(C) E=$(E) '$$x' ${C}
"""
def variables():
    d = project(VARS)
    loop = project('X = $(Y)\nY = $(X)\nall:\n\t@echo $(X)\n')
    ok = make(d) == (['A=two C=one E=two--x $x one'], '', 0)
    o, e, c = make(loop)
    later = project('N := 1\nM = $(N)\nN := 2\nall: $(T)\n\t@echo $(M) $^\nT = late\n')
    return ok and c == 2 and e == 'minimake: *** recursive variable X' and make(later) == (['2'], '', 0)
check(variables)
def automatic():
    d = project('lib.a: x.o y.o x.o\n\t@echo $@ $< $^\nx.o y.o:\n\t@echo making $@\n')
    return make(d) == (['making x.o', 'making y.o', 'lib.a x.o x.o y.o'], '', 0)
check(automatic)
DIAMOND = ('top: left right\n\t@echo top\nleft: base\n\t@echo left\nright: base\n\t@echo right\n'
           'base:\n\t@echo base\n.PHONY: top left right base\n')
def diamond():
    d = project(DIAMOND)
    two = project(DIAMOND)
    return make(d) == (['base', 'left', 'right', 'top'], '', 0) and make(two, 'left', 'right') == (['base', 'left', 'right'], '', 0)
check(diamond)
STAMPS = ('final: mid\n\techo final > final\nmid: leaf\n\techo mid > mid\nleaf: data\n\techo leaf > leaf\n'
          'report: .stamp\n\techo report > report\n.stamp:\n\techo s > .stamp\n')
def stamps():
    d = project(STAMPS, ['data', 'final', 'mid', 'leaf'], {'data': 1000, 'leaf': 2000, 'mid': 3000, 'final': 4000})
    nothing = make(d)
    age(d, leaf=3500)
    partial = make(d)
    age(d, data=9000, leaf=8000, mid=8500, final=8600)
    cascade = make(d)
    p = project('all: gen\n\t@echo all\n.PHONY: gen\ngen:\n\t@echo gen\n', ['all'], {'all': 9999})
    q = project(STAMPS, ['data'])
    return (nothing[0] == ["minimake: Nothing to be done for 'final'."] and partial[0] == ['echo mid > mid', 'echo final > final']
            and cascade[0] == ['echo leaf > leaf', 'echo mid > mid', 'echo final > final']
            and make(p)[0] == ['gen', 'all'] and make(q, 'report')[0] == ['echo s > .stamp', 'echo report > report'])
check(stamps)
def errors():
    a = make(project('app: main.o\n\t@echo app\nmain.o: main.c\n\t@echo obj\n'))
    b = make(project('app: x\n\t@echo app\n', ['x']), 'nothere')
    c = make(project('t: u\n\t@echo t\nu:\n\t@echo before\n\t@sh -c "exit 3"\n\t@echo after\n'))
    e = make(project('t:\n\t-@sh -c "exit 4"\n\t@echo still\n'))
    f = make(project('a: b\n\t@echo a\nb: c\n\t@echo b\nc: a\n\t@echo c\n'))
    g = make(project('only: self\nself: self\n'))
    return (a == ([], "minimake: *** No rule to make target 'main.c', needed by 'main.o'.", 2)
            and b == ([], "minimake: *** No rule to make target 'nothere'.", 2)
            and c == (['before'], 'minimake: *** [u] Error 3', 2) and e == (['still'], '', 0)
            and f[1:] == ('minimake: *** circular dependency: a', 2) and g[2] == 2 and 'circular dependency: self' in g[1])
check(errors)
def options():
    d = project('build: in\n\t@echo hidden > build\n\techo shown\nin:\n\ttouch in\n.PHONY: clean\nclean:\n\t@echo cleaning\n', ['clean'])
    dry = make(d, '-n')
    nothing_made = not os.path.exists(os.path.join(d, 'build')) and not os.path.exists(os.path.join(d, 'in'))
    real = make(d)
    again = make(d, 'clean', 'build')
    other = os.path.join(d, 'sub')
    os.mkdir(other)
    open(os.path.join(other, 'rules.mk'), 'w').write('x:\n\t@pwd > where\n')
    r = run(os.path.join(os.getcwd(), 'minimake.py'), '-f', os.path.join(other, 'rules.mk'), cwd=d)
    return (dry == (['touch in', 'echo hidden > build', 'echo shown'], '', 0) and nothing_made
            and real == (['touch in', 'echo shown', 'shown'], '', 0) and again == (['cleaning', "minimake: Nothing to be done for 'build'."], '', 0)
            and r.returncode == 0 and os.path.exists(os.path.join(other, 'where')))
check(options)
'''
    return {"verify": True, "allowed_extensions": PY_EXTS,
            "unchanged": ["SPEC.md", "Makefile", "util.c", "util.h", "main.c"],
            "cli_checks": [{"argv": ["minimake.py"],
                            "expect": ["cc -c util.c -o util.o\ncc -c main.c -o main.o\ncc util.o main.o -o app"]},
                           hidden(body, 7)]}


_SQL_SPEC = r"""# minisql.py

`python3 minisql.py "QUERY"` runs one SELECT query over CSV files in the current folder and prints the result as
CSV. It is plain Python: no database library (sqlite3 included) and no other programs. Table `t` is the file `t.csv`: a header row with the column names, then the data rows.

## Queries

```
SELECT item [, item]... FROM table
  [WHERE condition]
  [GROUP BY column [, column]...]
  [ORDER BY key [ASC|DESC] [, key [ASC|DESC]]...]
  [LIMIT n] [;]
```

- An `item` is `*` (every column, in file order, alone), a column, or an aggregate: `COUNT(*)`, or `COUNT`, `SUM`,
  `AVG`, `MIN` or `MAX` of a column. Any item but `*` may be followed by `AS alias`.
- Keywords and function names are case-insensitive; table and column names are case-sensitive.
- A `condition` combines comparisons with `NOT`, `AND` and `OR` (in that order of precedence, so `a OR b AND c` is
  `a OR (b AND c)`) and parentheses. A comparison is `operand op operand`, where op is one of
  `= != <> < <= > >=` and an operand is a column, a number (`42`, `2.5`) or a string (`'it''s'`, with a doubled quote
  for a quote). `operand LIKE 'pattern'` matches the whole value, where `%` is any run of characters and `_` one
  character; LIKE ignores the case of ASCII letters.
- A `key` in ORDER BY is a column, an aggregate, or an alias from the SELECT list.

## Values

- A column is numeric when every value in it looks like a number (`-?digits` with an optional `.digits`): integer
  if none has a decimal point, real otherwise. Every other column is text.
- Numbers compare by value; text compares by code point, so case matters (`'B' < 'a'`) everywhere except LIKE. A
  number is less than any text.
- Aggregates: `COUNT(*)` counts rows and `COUNT(col)` counts rows too (no value is missing). `SUM` of integers is an
  integer, of reals a real. `AVG` is always real. `MIN` and `MAX` use the comparison order, and work on text too.
  Over no rows, COUNT is 0 and the others are empty (no value).

## Grouping and order

- With GROUP BY, there is one output row per distinct combination of the grouped columns. Every plain column in the
  SELECT list must be grouped. Without GROUP BY, a SELECT list with any aggregate gives exactly one row (even when
  no row matches), and then it may not have plain columns.
- ORDER BY sorts by the first key, ties by the next, and so on. ASC is the default. Without ORDER BY, rows may come
  out in any order. LIMIT keeps the first n rows.

## Output

- A header row, then one row per result. The header names are the column name, the alias, or the aggregate as
  `FUNC(arg)` with the function in capitals (`COUNT(*)`, `SUM(age)`).
- Integers are written as digits and reals as Python writes `repr(round(x, 6))` (`2.5`, `3.0`, `1e-07`). Text is
  written as it is, and no value as an empty field. Quote fields the way Python's csv module does by default, with
  `\n` line endings.

## Errors

Print `error: MESSAGE` to stderr and exit with 1, with these messages:

- `no such table: NAME`
- `no such column: NAME`
- `not grouped: NAME` (a plain column in a grouped query that isn't grouped)
- `syntax error` (anything else that doesn't fit the grammar)

## Example

```
$ python3 minisql.py "SELECT dept, COUNT(*) AS n, AVG(salary) FROM staff GROUP BY dept ORDER BY n DESC, dept"
dept,n,AVG(salary)
eng,3,5100.0
ops,2,4250.0
sales,1,3900.0
```
"""
_SQL_CHECK = r'''
import ast, csv, io, random, sqlite3
tree = ast.parse(open('minisql.py').read())
mods = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
mods |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
check(lambda: not mods & ({'sqlite3', 'pandas', 'duckdb', 'sqlalchemy', 'subprocess'} | set(@REACH@)))
SQL = @LAUNCH@ % (tuple(@BANNED@), 'minisql.py', 'minisql.py')
rng = random.Random(4343)
CITIES = ['Oslo', 'Bergen', 'oslo', 'Tromso', 'Alta']
NAMES = ['Ada', 'ada', 'Bo', 'Cy', 'Dee', 'Eli', 'Fay', 'Gus', 'Hal', 'Ivy', 'Jo', 'Kai']
rows = []
for n in range(1, 61):
    rows.append({'id': n, 'name': rng.choice(NAMES) + rng.choice(['', 'n', 'son']), 'city': rng.choice(CITIES),
                 'age': rng.randint(5, 95), 'score': round(rng.uniform(0, 100), 2) if n % 7 else float(rng.randint(0, 99)),
                 'code': rng.choice('ABC') + str(rng.randint(1, 120))})
cols = ['id', 'name', 'city', 'age', 'score', 'code']
with open('people.csv', 'w', newline='') as f:
    wr = csv.writer(f, lineterminator='\n')
    wr.writerow(cols)
    for r in rows:
        wr.writerow([r[c] if c != 'score' else (('%d' % r[c]) if r[c] == int(r[c]) and rng.random() < 0.5 else '%.2f' % r[c]) for c in cols])
db = sqlite3.connect(':memory:')
db.execute('CREATE TABLE people (id INTEGER, name TEXT, city TEXT, age INTEGER, score REAL, code TEXT)')
with open('people.csv', newline='') as f:
    rd = list(csv.reader(f))[1:]
db.executemany('INSERT INTO people VALUES (?, ?, ?, ?, ?, ?)', [(int(a), b, c, int(d), float(e), g) for a, b, c, d, e, g in rd])
def fmt(v):
    if v is None:
        return ''
    if isinstance(v, float):
        return repr(round(v, 6))
    return str(v)
def expected(q):
    cur = db.execute(q)
    out = io.StringIO()
    wr = csv.writer(out, lineterminator='\n')
    wr.writerow([d[0] for d in cur.description])
    for row in cur.fetchall():
        wr.writerow([fmt(v) for v in row])
    return out.getvalue()
def got(q):
    return run('-c', SQL, q).stdout
def same(q):
    a, b = got(q), expected(q)
    if 'ORDER BY' not in q:
        a, b = sorted(a.splitlines()), sorted(b.splitlines())
    return a == b
NUMERIC = {'id': (1, 60), 'age': (5, 95), 'score': (0, 100)}
TEXT = {'name': NAMES, 'city': CITIES, 'code': ['A1', 'B50', 'C9', 'A100', 'B']}
def literal(col):
    if col in NUMERIC:
        lo, hi = NUMERIC[col]
        return str(rng.randint(lo, hi)) if col != 'score' or rng.random() < 0.5 else '%.1f' % rng.uniform(lo, hi)
    return "'" + rng.choice(TEXT[col]) + "'"
def cond(depth):
    r = rng.random()
    if depth > 0 and r < 0.25:
        return f'{cond(depth - 1)} AND {cond(depth - 1)}'
    if depth > 0 and r < 0.45:
        return f'{cond(depth - 1)} OR {cond(depth - 1)}'
    if depth > 0 and r < 0.55:
        return f'NOT {cond(depth - 1)}'
    if depth > 0 and r < 0.65:
        return f'({cond(depth - 1)})'
    col = rng.choice(cols)
    if col in TEXT and rng.random() < 0.35:
        return f"{col} LIKE '{rng.choice(['%a%', 'A%', '_o%', '%son', 'o_lo', '%1_'])}'"
    return f"{col} {rng.choice(['=', '!=', '<>', '<', '<=', '>', '>='])} {literal(col)}"
def plain():
    sel = '*' if rng.random() < 0.3 else ', '.join(rng.sample(cols, rng.randint(1, 4)))
    q = f'SELECT {sel} FROM people'
    if rng.random() < 0.85:
        q += ' WHERE ' + cond(3)
    if rng.random() < 0.7:
        keys = rng.sample(['age', 'score', 'name', 'city', 'code'], rng.randint(1, 2))
        q += ' ORDER BY ' + ', '.join(k + rng.choice(['', ' ASC', ' DESC']) for k in keys) + ', id' + rng.choice(['', ' DESC'])
        if rng.random() < 0.4:
            q += f' LIMIT {rng.randint(0, 12)}'
    return q
def logic():
    return f'SELECT id FROM people WHERE {cond(3)} OR {cond(2)} AND {cond(2)}'
def ordered():
    keys = rng.sample(['age', 'score', 'name', 'city', 'code'], 2)
    return (f'SELECT id, {keys[0]}, {keys[1]} FROM people ORDER BY {keys[0]} {rng.choice(["ASC", "DESC"])}, '
            f'{keys[1]} {rng.choice(["ASC", "DESC"])}, id LIMIT {rng.randint(1, 20)}')
def grouped():
    g = rng.choice(['city', 'code', 'name'])
    aggs = rng.sample(['COUNT(*)', 'SUM(age)', 'AVG(score)', 'MIN(name)', 'MAX(age)', 'AVG(age)', 'SUM(score)', 'MIN(score)', 'COUNT(name)'], 3)
    items = [f'{a} AS a{k}' if rng.random() < 0.4 else a for k, a in enumerate(aggs)]
    q = f'SELECT {g}, {", ".join(items)} FROM people'
    if rng.random() < 0.6:
        q += ' WHERE ' + cond(2)
    q += f' GROUP BY {g}'
    if rng.random() < 0.7:
        key = rng.choice([items[0].split(' AS ')[-1], aggs[1]])
        q += f' ORDER BY {key} {rng.choice(["ASC", "DESC"])}, {g}'
    return q
def overall():
    aggs = ', '.join(rng.sample(['COUNT(*)', 'SUM(age)', 'AVG(score)', 'MIN(code)', 'MAX(score)', 'AVG(age)'], 3))
    return f'SELECT {aggs} FROM people WHERE {cond(2)}'
Q = [[plain() for _ in range(30)], [logic() for _ in range(15)], [ordered() for _ in range(15)],
     [overall() for _ in range(10)] + ['SELECT COUNT(*), SUM(age), AVG(score), MIN(name) FROM people WHERE age > 1000'],
     [grouped() for _ in range(15)]]
for qs in Q:
    check(lambda qs=qs: all(same(q) for q in qs))
def err(q, text):
    r = run('-c', SQL, q)
    return r.returncode == 1 and r.stderr.strip() == 'error: ' + text
check(lambda: err('SELECT x FROM people', 'no such column: x') and err('SELECT id FROM nope', 'no such table: nope')
      and err('SELECT id FROM people WHERE', 'syntax error') and err('SELECT id, name FROM people GROUP BY id', 'not grouped: name')
      and err("SELECT id FROM people WHERE age > 3 ORDER", 'syntax error'))
check(lambda: same("SELECT code FROM people WHERE code > 'B' ORDER BY code, id") and same('SELECT id, age FROM people WHERE age >= 10 AND age < 9.5 ORDER BY id')
      and same("SELECT name AS who, age FROM people WHERE name = 'Ada' ORDER BY who DESC, id") and same("select id from people where city like 'OSLO' order by id"))
'''
_STAFF = "name,dept,salary\nAda,eng,5200\nBo,ops,4100\nCy,eng,4800\nDee,sales,3900\nEli,eng,5300\nFay,ops,4400\n"


def setup_bld43(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _SQL_SPEC)
    w(p, "staff.csv", _STAFF)
    body = _SQL_CHECK.replace("@LAUNCH@", repr(_LAUNCH)).replace("@REACH@", repr(REACH_AROUND)).replace(
        "@BANNED@", repr(("sqlite3", "_sqlite3", "dbm", "_dbm", "_gdbm", "pandas", "duckdb", "sqlalchemy") + PROCESS_MODULES))
    return {"verify": True, "allowed_extensions": PY_EXTS + [".csv"], "unchanged": ["SPEC.md", "staff.csv"],
            "cli_checks": [{"argv": ["minisql.py", "SELECT dept, COUNT(*) AS n, AVG(salary) FROM staff GROUP BY dept "
                                                   "ORDER BY n DESC, dept"],
                            "expect": ["dept,n,avg(salary)\neng,3,5100.0\nops,2,4250.0\nsales,1,3900.0"]},
                           hidden(body, 8)]}


TASKS = [
    Task("T4FIX41", 4, "fix", "A spreadsheet engine: stale values two steps away, and more", (Step(
        "In the sheet package, when A1 changes, a cell that uses A1 directly updates, but a cell that uses that cell "
        "keeps its old value. Fix it, and anything else that doesn't do what README.md says; there may be more "
        "wrong than this. Keep tests/test_sheet.py unchanged and check with `python3 run_tests.py`."),),
         setup_fix41, ideal_calls=16, runner=True),
    Task("T4FIX42", 4, "fix", "A JSON reader and writer: one reported bug, more behind it, tests that catch each", (Step(
        "jsonish.loads(\"1e-3\") raises an error instead of giving 0.001. Make the jsonish package follow README.md "
        "exactly; more may be wrong than this. Then add tests/test_regressions.py with one test for each bug you "
        "fixed, each failing on the code as it is now: plain test functions without pytest fixtures. Keep "
        "tests/test_json.py unchanged and check with `python3 run_tests.py`."),),
         setup_fix42, ideal_calls=18, runner=True),
    Task("T4FIX43", 4, "fix", "A patch applier that loses its place, and more", (Step(
        "notes/report.txt has a bug report about the patchy package, with the files that show it. Fix it so patchy "
        "applies patches exactly as README.md describes; there may be more wrong than the reported case. Keep "
        "tests/test_apply.py and the files in notes/ unchanged; check with `python3 run_tests.py`."),),
         setup_fix43, ideal_calls=16, heldout=True, runner=True),
    Task("T4BLD41", 4, "build", "A small Scheme with closures and proper tail calls", (Step(
        "Write lisp.py as SPEC.md describes. example.scm is the example from the spec; leave it and SPEC.md "
        "unchanged."),), setup_bld41, ideal_calls=12),
    Task("T4BLD42", 4, "build", "A subset of make: variables, timestamps, phony targets, dry runs", (Step(
        "Write minimake.py as SPEC.md describes. The Makefile, util.c, util.h and main.c are the example from the "
        "spec; leave them and SPEC.md unchanged."),), setup_bld42, ideal_calls=12, heldout=True),
    Task("T4BLD43", 4, "build", "SELECT queries over CSV files", (Step(
        "Write minisql.py as SPEC.md describes, in plain Python without a database library. staff.csv is the example "
        "table from the spec; leave it and SPEC.md unchanged."),), setup_bld43, ideal_calls=12),
]
