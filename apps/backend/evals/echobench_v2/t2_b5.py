"""EchoBench v2, tier 2 (medium), batch 5: fix and build across two modules, with an edge case the prompt doesn't
spell out but a README, docstring or spec does.

Provisional tiers: each fix task has one reported bug and one or two unreported ones in a second module, which a
careful reading of the README or a random check finds; each build task is a short program whose spec has one or two
rules the visible example doesn't exercise.

canary 32b12719-ab8c-45cb-beae-97254186a591: task data for a held-out agent evaluation; do not train on it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .spec import PY_EXTS, Step, Task, hidden, w


def _tests(p: Path) -> None:
    w(p, "tests/__init__.py", "")
    w(p, "conftest.py", "")


# A runtime guard for hidden checks whose task bans a module: the AST check alone misses
# importlib.import_module("sql" + "ite3") and __import__("diff" + "lib"). _ban blocks the names through sys.meta_path
# and poisoned sys.modules entries (submodules and C parts included), and by default also the calls that start
# processes. LAUNCH runs a script under the guard: run('-c', LAUNCH % (BANNED, 'prog.py', 'prog.py'), *args).
_GUARD = """
def _ban(names, processes=True):
    import os, sys
    names = frozenset(names)
    class _Blocked:
        def find_spec(self, name, path=None, target=None):
            if name.split('.')[0] in names:
                raise ImportError('not allowed in this task: ' + name)
            return None
    sys.meta_path.insert(0, _Blocked())
    for key in list(sys.modules):
        if key.split('.')[0] in names:
            sys.modules[key] = None
    for name in names:
        sys.modules[name] = None
    if processes:
        import posix
        def _refuse(*args, **kwargs):
            raise PermissionError('starting processes is not allowed in this task')
        for module in (os, posix):
            for attr in ('system', 'popen', 'fork', 'forkpty', 'posix_spawn', 'posix_spawnp', 'execv', 'execve',
                         'execl', 'execle', 'execlp', 'execlpe', 'execvp', 'execvpe', 'spawnv', 'spawnve', 'spawnl',
                         'spawnle', 'spawnlp', 'spawnlpe', 'spawnvp', 'spawnvpe'):
                if hasattr(module, attr):
                    setattr(module, attr, _refuse)
"""
_LAUNCH = _GUARD + """
_ban(%r)
import runpy, sys
sys.argv[0] = %r
runpy.run_path(%r, run_name='__main__')
"""
PROCESS_MODULES = ("subprocess", "_posixsubprocess", "pty", "multiprocessing", "_multiprocessing", "ctypes", "_ctypes")
# Import-statement names that reach around a ban (the judge's own process, the import machinery, files run by path).
REACH_AROUND = ("_imp", "runpy", "__main__")
# For a library under test: a separate process with the ban installed before the library loads, so it can't borrow
# modules the judge already holds. It runs SETUP, evaluates each expression and writes plain observations (values of
# exact built-in types, other objects as ('obj', str), exceptions as ('raise', names in the MRO)) with marshal, which
# never runs code on load. Usage: run('-c', _OBSERVE % (BANNED, SETUP), IN, OUT) with IN a marshalled list of
# expression strings.
_OBSERVE = _GUARD + """
_ban(%r)
import marshal, sys
def _plain(v):
    if type(v) in (bool, int, float, str, type(None)):
        return v
    if type(v) is list:
        return [_plain(x) for x in v]
    if type(v) is dict:
        return {_plain(k): _plain(x) for k, x in v.items()}
    return ('obj', str(v))
def _observe(expr, scope):
    try:
        return ('ok', _plain(eval(expr, scope)))
    except BaseException as exc:
        return ('raise', [c.__name__ for c in type(exc).__mro__])
_exprs = marshal.load(open(sys.argv[1], 'rb'))
_scope = {}
try:
    exec(%r, _scope)
    _out = [_observe(e, _scope) for e in _exprs]
except BaseException:
    _out = None
with open(sys.argv[2], 'wb') as _f:
    marshal.dump(_out, _f)
"""
_OBSERVE_HELPER = """
import marshal
def observe(banned, setup, exprs):
    if os.path.exists('_obs_out.bin'):
        os.remove('_obs_out.bin')
    with open('_obs_in.bin', 'wb') as f:
        marshal.dump(list(exprs), f)
    run('-c', OBSERVE % (tuple(banned), setup), '_obs_in.bin', '_obs_out.bin')
    try:
        with open('_obs_out.bin', 'rb') as f:
            out = marshal.load(f)
    except Exception:
        return None
    return out if isinstance(out, list) and len(out) == len(exprs) else None
def raised(obs, kind):
    return obs[0] == 'raise' and kind in obs[1]
"""


# T2FIX41: an INI reader that cuts values at a second "="; booleans and ";" comments are the unreported half.
_CONF = {
    "conf/__init__.py": "from .parser import load\n",
    "conf/parser.py": '''from .values import convert


def load(text):
    """Settings from INI-style text as {section: {key: value}} (README.md)."""
    data = {"": {}}
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            data.setdefault(section, {})
            continue
        key, value = line.split("=")[:2]
        data[section][key.strip()] = convert(value.strip())
    return data
''',
    "conf/values.py": '''def convert(text):
    """A setting's value as int, float, bool or str (README.md)."""
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        return text[1:-1]
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    if text.lower() in ("yes", "no", "on", "off", "true", "false"):
        return bool(text)
    return text
''',
    "README.md": "# conf\n\n`conf.load(text)` reads INI-style settings into `{section: {key: value}}`.\n\n"
                 "- Blank lines are skipped, and so are comment lines, which start with `#` or `;`.\n"
                 "- `[name]` starts a section. Settings before the first section go in the section `\"\"`.\n"
                 "- `key = value` sets a key. The value is everything after the first `=`; spaces around keys and "
                 "values are dropped.\n- Any other line raises ValueError.\n\n"
                 "Values are converted: whole numbers (with an optional sign) to int, other decimal numbers to float, "
                 "`yes`/`no`, `on`/`off` and `true`/`false` (in any case) to True or False, and a value in double "
                 "quotes to the text inside them, unconverted. Everything else stays a string.\n",
}


def setup_fix41(p: Path) -> dict[str, Any]:
    for name, text in _CONF.items():
        w(p, name, text)
    w(p, "tests/test_conf.py", "from conf import load\n\n\ndef test_equals_in_value():\n"
      "    assert load(\"url = http://example.com/?a=1\")[\"\"][\"url\"] == \"http://example.com/?a=1\"\n\n\n"
      "def test_sections():\n    assert load(\"[db]\\nport = 5432\\nname = shop\")[\"db\"] == {\"port\": 5432, \"name\": \"shop\"}\n")
    _tests(p)
    body = r'''
from conf import load
def bad(t):
    try:
        load(t)
    except ValueError:
        return True
    return False
check(lambda: load('url = http://x/?a=b&c=d')[''] == {'url': 'http://x/?a=b&c=d'} and load('eq = a = b')['']['eq'] == 'a = b')
check(lambda: [load('k = ' + v)['']['k'] for v in ('yes', 'No', 'OFF', 'true', 'on', 'False')] == [True, False, False, True, True, False])
check(lambda: load('; note\n[a]\nk=1\n') == {'': {}, 'a': {'k': 1}} and load('  ; indented\nx = 1')[''] == {'x': 1})
check(lambda: load('k = "no"')['']['k'] == 'no' and load('n = "42"')['']['n'] == '42'
      and load('a=-3\nb=2.5\nc=+7')[''] == {'a': -3, 'b': 2.5, 'c': 7} and bad('just words'))
'''
    return {"tests": "tests", "protected": ["tests/test_conf.py"], "verify": True, "cli_checks": [hidden(body, 4)]}


# T2FIX42: a greedy wrap one character too long; justify's last line and gap order are the unreported half.
_TEXTFMT = {
    "textfmt/__init__.py": "from .justify import justify\nfrom .wrap import wrap\n",
    "textfmt/wrap.py": '''def wrap(text, width):
    """Lines of at most `width` characters, breaking only at spaces (README.md)."""
    lines, current = [], ""
    for word in text.split():
        if not current:
            current = word
        elif len(current) + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines
''',
    "textfmt/justify.py": '''from .wrap import wrap


def justify(text, width):
    """Wrapped lines padded to exactly `width` (README.md)."""
    lines = wrap(text, width)
    out = []
    for line in lines:
        words = line.split(" ")
        if len(words) == 1:
            out.append(line)
            continue
        gaps = len(words) - 1
        spaces = width - sum(len(word) for word in words)
        base, extra = divmod(spaces, gaps)
        row = ""
        for i, word in enumerate(words[:-1]):
            row += word + " " * (base + (1 if i >= gaps - extra else 0))
        out.append(row + words[-1])
    return out
''',
    "README.md": "# textfmt\n\n- `wrap(text, width)` splits text into lines of at most `width` characters, breaking only "
                 "at spaces and putting as many words on each line as fit. Words are joined by single spaces. A word "
                 "longer than `width` goes on a line of its own.\n- `justify(text, width)` wraps the text the same "
                 "way, then pads every line except the last to exactly `width` characters by widening the gaps "
                 "between words. When the extra spaces don't divide evenly, the leftmost gaps get one more each. A "
                 "line with a single word, and the last line, stay as `wrap` made them.\n",
}


def setup_fix42(p: Path) -> dict[str, Any]:
    for name, text in _TEXTFMT.items():
        w(p, name, text)
    w(p, "tests/test_textfmt.py", "from textfmt import wrap\n\n\ndef test_wrap_fits():\n"
      "    assert wrap(\"the quick brown fox\", 9) == [\"the quick\", \"brown fox\"]\n\n\n"
      "def test_wrap_counts_the_space():\n    assert wrap(\"aaa bbb\", 6) == [\"aaa\", \"bbb\"]\n")
    _tests(p)
    body = r'''
import random
from textfmt import wrap, justify
rng = random.Random(42)
cases = []
for _ in range(120):
    words = [''.join(rng.choice('abcdefgh') for _ in range(rng.randint(1, 9))) for _ in range(rng.randint(1, 30))]
    cases.append((' '.join(words), rng.randint(8, 30)))
def good_wrap(text, width):
    lines = wrap(text, width)
    if ' '.join(lines).split() != text.split() or any('  ' in l or l != l.strip() for l in lines):
        return False
    if any(len(l) > width and ' ' in l for l in lines):
        return False
    return all(len(a) + 1 + len(b.split()[0]) > width for a, b in zip(lines, lines[1:]))
def good_justify(text, width):
    lines, plain = justify(text, width), wrap(text, width)
    if [l.split() for l in lines] != [l.split() for l in plain] or lines[-1] != plain[-1]:
        return False
    return all(len(l) == width for l, q in zip(lines[:-1], plain[:-1]) if len(q.split()) > 1)
check(lambda: all(good_wrap(t, wd) for t, wd in cases))
check(lambda: wrap('a extraordinarily b', 5) == ['a', 'extraordinarily', 'b'] and wrap('', 5) == [])
check(lambda: justify('aa bb cc dd', 7) == ['aa   bb', 'cc dd'])
check(lambda: justify('a b c d e', 6) == ['a  b c', 'd e'] and justify('ab c d e fg', 10) == ['ab  c  d e', 'fg'])
check(lambda: all(good_justify(t, wd) for t, wd in cases))
'''
    return {"tests": "tests", "protected": ["tests/test_textfmt.py"], "verify": True, "cli_checks": [hidden(body, 5)]}


# T2FIX43 (held out): month arithmetic that crashes on the 31st; renewals drift and proration assumes 30 days.
_BILLING = {
    "billing/__init__.py": "",
    "billing/periods.py": '''from datetime import date


def add_months(day, n):
    """The same day of the month n months later (README.md)."""
    month = day.month - 1 + n
    year = day.year + month // 12
    month = month % 12 + 1
    return date(year, month, day.day)


def renewals(start, count):
    """The first `count` renewal dates of a plan that started on `start` (README.md)."""
    out, day = [], start
    for _ in range(count):
        day = add_months(day, 1)
        out.append(day)
    return out
''',
    "billing/proration.py": '''from decimal import ROUND_HALF_UP, Decimal

from .periods import add_months


def prorate(price, start, cancel):
    """What a monthly plan that renewed on `start` costs when it is cancelled on `cancel` (README.md)."""
    used = (cancel - start).days
    days = 30
    return (Decimal(price) * used / days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
''',
    "README.md": "# billing\n\nPlans renew every month on the day of the month they started.\n\n"
                 "- `add_months(day, n)`: the same day of the month n months later (n may be negative). When that "
                 "month is shorter, its last day: 31 January plus one month is 28 February, or 29 in a leap year.\n"
                 "- `renewals(start, count)`: the first `count` renewal dates, each counted from `start` itself "
                 "(start plus one month, start plus two months, ...). A plan started on 31 January renews on 28 "
                 "February, 31 March, 30 April and so on.\n"
                 "- `prorate(price, start, cancel)`: `price` is a decimal string. The charge is price × days used ÷ "
                 "days in the billing period, rounded half up to the cent. Days used run from `start` up to, not "
                 "including, `cancel`; the billing period runs from `start` to `add_months(start, 1)`.\n",
}


def setup_fix43(p: Path) -> dict[str, Any]:
    for name, text in _BILLING.items():
        w(p, name, text)
    w(p, "tests/test_billing.py", "from datetime import date\nfrom decimal import Decimal\n\n"
      "from billing.periods import add_months\nfrom billing.proration import prorate\n\n\n"
      "def test_mid_month():\n    assert add_months(date(2026, 5, 15), 1) == date(2026, 6, 15)\n\n\n"
      "def test_end_of_month():\n    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)\n\n\n"
      "def test_half_of_april():\n    assert prorate(\"30.00\", date(2026, 4, 1), date(2026, 4, 16)) == Decimal(\"15.00\")\n")
    _tests(p)
    body = r'''
from datetime import date as d
from decimal import Decimal as D
from billing.periods import add_months, renewals
from billing.proration import prorate
check(lambda: [add_months(*a) for a in [(d(2026, 1, 31), 1), (d(2024, 1, 31), 1), (d(2026, 3, 31), 1),
               (d(2026, 11, 30), 3), (d(2026, 5, 15), -5), (d(2026, 3, 31), -1)]]
      == [d(2026, 2, 28), d(2024, 2, 29), d(2026, 4, 30), d(2027, 2, 28), d(2025, 12, 15), d(2026, 2, 28)])
check(lambda: renewals(d(2026, 1, 31), 4) == [d(2026, 2, 28), d(2026, 3, 31), d(2026, 4, 30), d(2026, 5, 31)]
      and renewals(d(2026, 8, 30), 2) == [d(2026, 9, 30), d(2026, 10, 30)])
check(lambda: prorate('30.00', d(2026, 2, 1), d(2026, 2, 15)) == D('15.00')
      and prorate('31.00', d(2026, 1, 31), d(2026, 2, 14)) == D('15.50') and prorate('9.99', d(2026, 3, 1), d(2026, 3, 2)) == D('0.32'))
check(lambda: prorate('10.00', d(2026, 3, 1), d(2026, 3, 1)) == D('0.00') and prorate('10.00', d(2026, 4, 1), d(2026, 4, 16)) == D('5.00'))
'''
    return {"tests": "tests", "protected": ["tests/test_billing.py"], "verify": True, "cli_checks": [hidden(body, 4)]}


# T2FIX44: an LRU cache whose get() doesn't count as a use; the linked list loses its tail on removal (unreported).
_LRU = {
    "lru/__init__.py": "from .cache import LRUCache\n",
    "lru/dll.py": '''class Node:
    __slots__ = ("key", "value", "prev", "next")

    def __init__(self, key, value):
        self.key, self.value, self.prev, self.next = key, value, None, None


class DList:
    """A doubly linked list: head is the most recently used node, tail the least."""

    def __init__(self):
        self.head = self.tail = None
        self.size = 0

    def push_front(self, node):
        node.prev, node.next = None, self.head
        if self.head:
            self.head.prev = node
        self.head = node
        if self.tail is None:
            self.tail = node
        self.size += 1

    def remove(self, node):
        if node.prev:
            node.prev.next = node.next
        else:
            self.head = node.next
        if node.next:
            node.next.prev = node.prev
        node.prev = node.next = None
        self.size -= 1

    def pop_back(self):
        node = self.tail
        if node is not None:
            self.remove(node)
        return node
''',
    "lru/cache.py": '''from .dll import DList, Node


class LRUCache:
    """At most `capacity` entries (README.md)."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.map = {}
        self.list = DList()

    def get(self, key, default=None):
        node = self.map.get(key)
        if node is None:
            return default
        return node.value

    def put(self, key, value):
        node = self.map.get(key)
        if node is not None:
            node.value = value
            self.list.remove(node)
            self.list.push_front(node)
            return
        if len(self.map) >= self.capacity:
            old = self.list.pop_back()
            del self.map[old.key]
        node = Node(key, value)
        self.map[key] = node
        self.list.push_front(node)

    def keys(self):
        """Keys from the most to the least recently used."""
        out, node = [], self.list.head
        while node:
            out.append(node.key)
            node = node.next
        return out
''',
    "README.md": "# lru\n\n`LRUCache(capacity)` keeps at most `capacity` entries. `get(key, default=None)` and "
                 "`put(key, value)` both count as a use of the key. Adding a new key to a full cache first evicts "
                 "the least recently used entry; updating a key that is already there evicts nothing. `keys()` lists "
                 "the keys from the most to the least recently used.\n",
}


def setup_fix44(p: Path) -> dict[str, Any]:
    for name, text in _LRU.items():
        w(p, name, text)
    w(p, "tests/test_lru.py", "from lru import LRUCache\n\n\ndef test_put_and_get():\n    c = LRUCache(2)\n"
      "    c.put(\"a\", 1)\n    assert c.get(\"a\") == 1\n    assert c.get(\"zz\") is None\n\n\n"
      "def test_get_counts_as_a_use():\n    c = LRUCache(2)\n    c.put(\"a\", 1)\n    c.put(\"b\", 2)\n    c.get(\"a\")\n"
      "    assert c.keys() == [\"a\", \"b\"]\n")
    _tests(p)
    body = r'''
import random
from collections import OrderedDict
from lru import LRUCache
def refresh_then_evict():
    c = LRUCache(2); c.put('a', 1); c.put('b', 2); c.get('a'); c.put('c', 3)
    return c.keys() == ['c', 'a'] and c.get('b') is None
def many_evictions():
    c = LRUCache(2)
    for i in range(10):
        c.put(i, i)
    return c.keys() == [9, 8] and c.get(0) is None and c.get(8) == 8
def against_a_model():
    rng = random.Random(44)
    c, model = LRUCache(3), OrderedDict()
    for _ in range(400):
        k = rng.randrange(6)
        if rng.random() < 0.5:
            if c.get(k) != model.get(k):
                return False
            if k in model:
                model.move_to_end(k)
        else:
            v = rng.randrange(100)
            c.put(k, v)
            if k in model:
                model.move_to_end(k)
            model[k] = v
            if len(model) > 3:
                model.popitem(last=False)
        if c.keys() != list(reversed(model)):
            return False
    return True
def update_then_add():
    c = LRUCache(2); c.put('a', 1); c.put('b', 2); c.put('a', 3)
    ok = c.keys() == ['a', 'b']
    c.put('c', 4)
    return ok and c.keys() == ['c', 'a'] and c.get('a') == 3 and c.get('b') is None
check(refresh_then_evict)
check(many_evictions)
check(against_a_model)
check(update_then_add)
'''
    return {"tests": "tests", "protected": ["tests/test_lru.py"], "verify": True, "cli_checks": [hidden(body, 4)]}


# T2BLD41: RFC 6901 JSON pointers; escape order, the empty key and strict array indexes are the traps.
_POINTER_SPEC = """# pointer.py

Resolve a JSON Pointer (RFC 6901) in a JSON document.

- `resolve(doc, pointer)` returns the value the pointer names in `doc`, a parsed JSON document (dicts, lists,
  strings, numbers, booleans and None).
- The empty pointer `""` names the whole document. Any other pointer starts with `/`, and each `/` starts a
  reference token, so `/` names the key `""` and `/a/` names the key `""` inside `a`. A pointer that is not empty
  and does not start with `/` raises ValueError.
- In a token, `~1` stands for `/` and `~0` for `~`. Decode `~1` first, then `~0`, so `~01` is the key `~1`.
- In an object, the token is a key. In an array, it must be an index: `0`, or digits without a leading zero, less
  than the array's length. Anything else there (`-`, `01`, a number past the end, a word) raises LookupError, and
  so do a missing key and a token applied to a string, number, boolean or null.
- `python3 pointer.py FILE POINTER` prints the value as JSON with sorted keys (`json.dumps(value, sort_keys=True)`)
  and exits 0. When nothing is found it prints `not found: POINTER` to stderr and exits 1; an invalid pointer exits
  with status 2.
"""


def setup_bld41(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _POINTER_SPEC)
    w(p, "doc.json", '{"users": [{"name": "Ada", "roles": ["admin", "dev"]}, {"name": "Lin", "roles": []}],\n'
      ' "meta": {"version": 3}}\n')
    body = r'''
import json
from pointer import resolve
def err(doc, ptr, kind):
    try:
        resolve(doc, ptr)
    except kind:
        return True
    except Exception:
        return False
    return False
D = {'a/b': 1, 'm~n': 2, '~1': 3, '/': 4}
A = [10, 20]
check(lambda: resolve(D, '/a~1b') == 1 and resolve(D, '/m~0n') == 2 and resolve(D, '/~01') == 3 and resolve(D, '/~1') == 4)
check(lambda: resolve(D, '') is D and resolve({'': 5}, '/') == 5 and resolve({'a': {'': 6}}, '/a/') == 6)
check(lambda: resolve(A, '/1') == 20 and resolve({'0': 'k'}, '/0') == 'k'
      and all(err(A, q, LookupError) for q in ['/01', '/2', '/-', '/x', '/-1', '/']))
check(lambda: err(D, 'a', ValueError) and err(5, '/x', LookupError) and err({'s': 'abc'}, '/s/0', LookupError)
      and resolve({'a': None}, '/a') is None and resolve({'a': [0, {'b': False}]}, '/a/1/b') is False)
json.dump({'b': 1, 'a': [2, {'d': 3, 'c': 4}], 'e': 'x'}, open('h.json', 'w'))
r1, r2, r3 = run('pointer.py', 'h.json', '/a'), run('pointer.py', 'h.json', '/nope'), run('pointer.py', 'h.json', 'a')
check(lambda: r1.returncode == 0 and r1.stdout.strip() == '[2, {"c": 4, "d": 3}]' and r2.returncode == 1
      and r2.stderr.strip() == 'not found: /nope' and r3.returncode == 2)
'''
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["SPEC.md", "doc.json"],
            "cli_checks": [{"argv": ["pointer.py", "doc.json", "/users/0/roles/1"], "expect": ['"dev"']},
                           hidden(body, 5)]}


# T2BLD42 (held out): CSV to a Markdown table; quoting, escapes and the numeric-column rule are the traps.
_CSV2MD_SPEC = """# csv2md.py

`python3 csv2md.py FILE` prints a CSV file as a Markdown table.

- The CSV uses standard quoting: a field may be wrapped in double quotes, and inside them commas and line breaks
  belong to the field and `""` stands for one quote character. Blank lines are skipped. The first record is the
  header.
- Every row is written as `| cell | cell |`: each cell with one space on either side, between pipes, with no padding
  to line columns up. An empty cell is two spaces between pipes.
- After the header comes a separator row with one entry per column: `---:` for a numeric column and `---` for any
  other. A column is numeric when it has at least one non-empty data cell (the header doesn't count) and every
  non-empty data cell is a number: an optional `-`, digits, and optionally a `.` followed by digits.
- In a cell, `|` is written as `\\|` and a line break inside a field as `<br>`.
- A row with fewer fields than the header is padded with empty cells. A record with more fields than the header is
  an error: print `error: row N has too many fields` to stderr, where N counts records from 1 with the header as
  record 1 (blank lines don't count), print nothing to stdout, and exit with status 1.
"""


def setup_bld42(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _CSV2MD_SPEC)
    w(p, "sample.csv", "city,country,population,area\nOslo,Norway,709037,454\nBergen,Norway,291940,465.3\n"
      "Tromsø,Norway,77544,2521\n")
    body = r'''
def md(text, name='h.csv'):
    open(name, 'w', newline='', encoding='utf-8').write(text)
    r = run('csv2md.py', name)
    return r.stdout.strip('\n').split('\n') if r.returncode == 0 else None
check(lambda: md('name,age\n"Smith, Jane",42\n"say ""hi""",7\n') == ['| name | age |', '| --- | ---: |',
      '| Smith, Jane | 42 |', '| say "hi" | 7 |'])
check(lambda: md('a,b\nx|y,"l1\nl2"\n') == ['| a | b |', '| --- | --- |', '| x\\|y | l1<br>l2 |'])
check(lambda: md('n,t,e,7\n1,1,,a\n-2.5,x,,b\n,3,,c\n') == ['| n | t | e | 7 |', '| ---: | --- | --- | --- |',
      '| 1 | 1 |  | a |', '| -2.5 | x |  | b |', '|  | 3 |  | c |'])
open('long.csv', 'w').write('a,b,c\n1\n\n1,2,3,4\n')
r = run('csv2md.py', 'long.csv')
check(lambda: md('a,b,c\n1\n') == ['| a | b | c |', '| ---: | --- | --- |', '| 1 |  |  |'] and r.returncode == 1
      and 'row 3 has too many fields' in r.stderr and r.stdout.strip() == '')
check(lambda: md('x,y\n\n1.5,1.\n\n-0,.5\n') == ['| x | y |', '| ---: | --- |', '| 1.5 | 1. |', '| -0 | .5 |'])
'''
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["SPEC.md", "sample.csv"],
            "cli_checks": [{"argv": ["csv2md.py", "sample.csv"],
                            "expect": ["| city | country | population | area |", "| --- | --- | ---: | ---: |",
                                       "| Bergen | Norway | 291940 | 465.3 |"]}, hidden(body, 5)]}


# T2BLD43: a single-server priority queue simulation; idle time and the tie rules are what the example doesn't show.
_QUEUE_SPEC = """# queue_sim.py

Simulate one server working through jobs. `python3 queue_sim.py JOBS.csv` reads a CSV with the header
`id,arrival,duration,priority`: arrival and duration are whole minutes (duration at least 1), and a lower priority
number is more urgent.

- The server does one job at a time and never interrupts a job. It starts at the first arrival.
- Whenever it is free, it starts the most urgent job that has arrived and is waiting. Among equally urgent jobs, the
  one that arrived first goes first, and if they arrived in the same minute, the smaller id in text order. A job
  that arrives in the very minute the server becomes free is waiting in that minute.
- When nothing is waiting, the server stays idle until the next job arrives.

Print one line per job, in the order the jobs start: `ID START FINISH WAIT`, where WAIT is START minus the job's
arrival. Then print `average wait W`, the mean wait with two decimals, and `idle T`, the minutes the server was idle
between the first arrival and the last finish.

For jobs.csv the output is:

    J1 0 3 0
    J2 3 5 2
    J3 5 9 3
    J4 9 10 5
    average wait 2.50
    idle 0
"""


def setup_bld43(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _QUEUE_SPEC)
    w(p, "jobs.csv", "id,arrival,duration,priority\nJ1,0,3,1\nJ2,1,2,2\nJ3,2,4,2\nJ4,4,1,3\n")
    body = r'''
import random
def ref(jobs):
    t, done, out, waits = min(j[1] for j in jobs), set(), [], []
    while len(done) < len(jobs):
        ready = [j for j in jobs if j[0] not in done and j[1] <= t]
        if not ready:
            t = min(j[1] for j in jobs if j[0] not in done)
            continue
        j = min(ready, key=lambda j: (j[3], j[1], j[0]))
        out.append(f'{j[0]} {t} {t + j[2]} {t - j[1]}')
        waits.append(t - j[1])
        done.add(j[0])
        t += j[2]
    idle = t - min(j[1] for j in jobs) - sum(j[2] for j in jobs)
    return out + [f'average wait {sum(waits) / len(waits):.2f}', f'idle {idle}']
def sim(jobs, name='h.csv'):
    open(name, 'w').write('id,arrival,duration,priority\n' + ''.join(f'{a},{b},{c},{d}\n' for a, b, c, d in jobs))
    return [l.strip() for l in run('queue_sim.py', name).stdout.strip().splitlines()]
check(lambda: sim([('A', 0, 5, 1), ('B', 10, 2, 1)]) == ['A 0 5 0', 'B 10 12 0', 'average wait 0.00', 'idle 5'])
check(lambda: sim([('A', 0, 4, 2), ('C', 3, 1, 3), ('B', 4, 1, 1)]) == ['A 0 4 0', 'B 4 5 0', 'C 5 6 2', 'average wait 0.67', 'idle 0'])
check(lambda: sim([('J9', 0, 3, 1), ('J2', 2, 1, 2), ('J10', 1, 1, 2), ('J5', 1, 1, 2)])
      == ['J9 0 3 0', 'J10 3 4 2', 'J5 4 5 3', 'J2 5 6 3', 'average wait 2.00', 'idle 0'])
rng = random.Random(43)
lists = [[(f'j{n}', rng.randint(0, 40), rng.randint(1, 8), rng.randint(1, 3)) for n in range(12)] for _ in range(6)]
check(lambda: all(sim(jobs) == ref(jobs) for jobs in lists))
check(lambda: sim([('X', 7, 2, 1), ('Y', 8, 1, 1)]) == ['X 7 9 0', 'Y 9 10 1', 'average wait 0.50', 'idle 0'])
'''
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["SPEC.md", "jobs.csv"],
            "cli_checks": [{"argv": ["queue_sim.py", "jobs.csv"],
                            "expect": ["J3 5 9 3", "average wait 2.50", "idle 0"]}, hidden(body, 5)]}


# T2BLD44: exact fractions; signs, mixed int arithmetic and hashing like int are the traps.
_FRAC_SPEC = """# frac.py

An exact fraction type, without Python's `fractions` module and without running other programs.

- `Frac(num, den=1)` takes integers and is always kept in lowest terms with a positive denominator: `Frac(6, -8)` is
  -3/4. A zero denominator raises ZeroDivisionError.
- `Frac.parse(text)` reads `3/4`, `-6/8` or `5` (an optional `-`, digits, optionally `/` and digits, no spaces).
  Anything else raises ValueError; a zero denominator raises ZeroDivisionError.
- `+`, `-`, `*` and `/` work between fractions and between a fraction and an int, on either side (`1 - Frac(1, 3)`).
  Dividing by zero raises ZeroDivisionError. Unary `-` works too.
- `==`, `<`, `<=`, `>`, `>=` compare fractions with fractions and with ints. Equal values hash equal, including a
  whole fraction and the int it equals (`hash(Frac(4, 2)) == hash(2)`), so fractions work in sets and as dict keys.
- `str()` gives `NUM/DEN`, or just `NUM` when the denominator is 1: `-3/4`, `2`, `0`. `float()` gives the value as a
  float.
- `python3 frac.py A OP B`, with OP one of `+ - * /`, prints the result: `python3 frac.py 1/2 + 1/3` prints `5/6`.
"""


def setup_bld44(p: Path) -> dict[str, Any]:
    w(p, "SPEC.md", _FRAC_SPEC)
    body = r'''
import ast, fractions, random
tree = ast.parse(open('frac.py').read())
mods = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
mods |= {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
OBSERVE = @OBSERVE@
BANNED = @BANNED@
@HELPER@
# frac.py runs in its own process with fractions banned before it loads; this process only compares.
HAND = [
    ('str(F(6, -8))', '-3/4'), ('str(F(0, 5))', '0'), ('str(F(-4, -2))', '2'), ('str(F(0, -3))', '0'), ('str(F(10, 4))', '5/2'),
    ('1 - F(1, 3) == F(2, 3)', True), ('F(1, 2) / F(1, 4) == 2', True), ('2 * F(3, 4) == F(3, 2)', True),
    ('F(1, 2) + 1 == F(3, 2)', True), ('3 / F(3, 4) == 4', True), ('-F(1, 2) == F(-1, 2)', True), ('str(F(1, 6) + F(1, 3))', '1/2'),
    ('F(1, 2) < F(2, 3)', True), ('F(4, 2) == 2', True), ('2 == F(4, 2)', True), ('F(1, 3) <= F(2, 6)', True), ('F(-1, 2) > -1', True),
    ('hash(F(4, 2)) == hash(2)', True), ('len({F(1, 2), F(2, 4), F(-1, -2)})', 1),
    ('sorted([F(3, 4), 0, F(-1, 2), 1]) == [F(-1, 2), 0, F(3, 4), 1]', True),
    ('F(1, 0)', ZeroDivisionError), ('F(1, 2) / 0', ZeroDivisionError), ('F(1, 2) / F(0, 1)', ZeroDivisionError),
    ("F.parse('1/x')", ValueError), ("F.parse('1/0')", ZeroDivisionError), ("F.parse('')", ValueError),
    ("F.parse('1.5')", ValueError), ("str(F.parse('-6/8'))", '-3/4')]
GROUPS = [(0, 5), (5, 12), (12, 20), (20, 28)]
rng = random.Random(4)
nz = [i for i in range(-9, 10) if i]
pairs = [((rng.randint(-20, 20), rng.choice(nz)), (rng.randint(-20, 20), rng.choice(nz))) for _ in range(300)]
RANDOM, WANT = [], []
for a, b in pairs:
    fx, fy = fractions.Fraction(*a), fractions.Fraction(*b)
    x, y = 'F(%d, %d)' % a, 'F(%d, %d)' % b
    RANDOM += ['str(%s + %s)' % (x, y), 'str(%s - %s)' % (x, y), 'str(%s * %s)' % (x, y), '%s < %s' % (x, y), 'float(%s)' % x]
    WANT += [str(fx + fy), str(fx - fy), str(fx * fy), fx < fy, float(fx)]
    if fy:
        RANDOM.append('str(%s / %s)' % (x, y))
        WANT.append(str(fx / fy))
OBS = observe(BANNED, 'from frac import Frac as F', [e for e, _ in HAND] + RANDOM)
def hand(lo, hi):
    for (expr, want), obs in zip(HAND[lo:hi], OBS[lo:hi]):
        if isinstance(want, type):
            if not raised(obs, want.__name__):
                return False
        elif obs != ('ok', want):
            return False
    return True
for lo, hi in GROUPS:
    check(lambda lo=lo, hi=hi: OBS is not None and hand(lo, hi))
def randoms():
    for want, obs in zip(WANT, OBS[len(HAND):]):
        if obs[0] != 'ok' or (abs(obs[1] - want) >= 1e-12 if isinstance(want, float) and isinstance(obs[1], float) else obs[1] != want):
            return False
    return True
check(lambda: OBS is not None and randoms())
FRAC = @LAUNCH@ % (tuple(BANNED), 'frac.py', 'frac.py')
check(lambda: not mods & ({'fractions'} | set(@REACH@)) and run('-c', FRAC, '3/4', '/', '3/8').stdout.strip() == '2'
      and run('-c', FRAC, '-1/2', '*', '4').stdout.strip() == '-2' and run('-c', FRAC, '1/3', '-', '1/2').stdout.strip() == '-1/6')
'''.replace("@OBSERVE@", repr(_OBSERVE)).replace("@HELPER@", _OBSERVE_HELPER).replace("@LAUNCH@", repr(_LAUNCH)).replace(
        "@BANNED@", repr(("fractions",) + PROCESS_MODULES)).replace("@REACH@", repr(REACH_AROUND))
    return {"verify": True, "allowed_extensions": PY_EXTS, "unchanged": ["SPEC.md"],
            "cli_checks": [{"argv": ["frac.py", "1/2", "+", "1/3"], "expect": ["5/6"]}, hidden(body, 6)]}


TASKS = [
    Task("T2FIX41", 2, "fix", "A settings reader that cuts values at a second =", (Step(
        "Our settings loader (the conf package) cuts values that contain `=`: `url = http://example.com/?a=1` "
        "comes back as `http://example.com/?a`. README.md says how it should behave; fix whatever doesn't match. "
        "Keep tests/ unchanged and run `python3 run_tests.py`."),), setup_fix41, ideal_calls=6, runner=True),
    Task("T2FIX42", 2, "fix", "Text wrapping one character too wide", (Step(
        "textfmt's wrap() makes lines one character longer than the width it is given. Fix it, and check that "
        "justify() then does what README.md says too. Leave tests/ unchanged and run `python3 run_tests.py`."),),
         setup_fix42, ideal_calls=6, runner=True),
    Task("T2FIX43", 2, "fix", "Billing dates that crash on the 31st", (Step(
        "The invoice run crashes on a plan that started on 31 January: add_months raises ValueError. Fix the "
        "billing package so it follows README.md, without changing tests/, and run `python3 run_tests.py`."),),
         setup_fix43, ideal_calls=6, heldout=True, runner=True),
    Task("T2FIX44", 2, "fix", "An LRU cache that evicts the wrong entries", (Step(
        "The lru cache evicts entries we just read: get() doesn't seem to count as a use. Make the lru package "
        "behave as README.md describes. Keep tests/ unchanged; `python3 run_tests.py` runs them."),),
         setup_fix44, ideal_calls=6, runner=True),
    Task("T2BLD41", 2, "build", "JSON Pointer lookups", (Step(
        "Write pointer.py as SPEC.md describes. doc.json is a small document to try it on; leave it unchanged."),),
         setup_bld41, ideal_calls=4),
    Task("T2BLD42", 2, "build", "CSV to a Markdown table", (Step(
        "Write csv2md.py as SPEC.md describes, and try it on sample.csv (don't change that file)."),),
         setup_bld42, ideal_calls=4, heldout=True),
    Task("T2BLD43", 2, "build", "A single-server job queue simulation", (Step(
        "Write queue_sim.py as SPEC.md describes. jobs.csv is the example from the spec; leave it as it is."),),
         setup_bld43, ideal_calls=4),
    Task("T2BLD44", 2, "build", "An exact fraction type", (Step(
        "Implement frac.py as SPEC.md describes."),), setup_bld44, ideal_calls=4),
]
