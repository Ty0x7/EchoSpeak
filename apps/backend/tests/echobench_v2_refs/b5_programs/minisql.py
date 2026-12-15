"""A SELECT-only SQL subset over CSV files in the current folder."""
import csv
import os
import re
import sys


class SQLError(Exception):
    pass


KEYWORDS = {"SELECT", "FROM", "WHERE", "GROUP", "BY", "ORDER", "LIMIT", "AND", "OR", "NOT", "LIKE", "AS", "ASC",
            "DESC"}
AGGREGATES = {"COUNT", "SUM", "AVG", "MIN", "MAX"}
TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|('(?:[^']|'')*')|([A-Za-z_][A-Za-z0-9_]*)|(<=|>=|<>|!=|[=<>(),*]))")
NUMBER = re.compile(r"-?\d+(\.\d+)?")


def tokenize(text):
    out, pos = [], 0
    text = text.rstrip().rstrip(";")
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip():
                raise SQLError("syntax error")
            break
        pos = m.end()
        num, string, word, sym = m.groups()
        if num is not None:
            out.append(("num", float(num) if "." in num else int(num)))
        elif string is not None:
            out.append(("str", string[1:-1].replace("''", "'")))
        elif word is not None:
            out.append(("kw", word.upper()) if word.upper() in KEYWORDS | AGGREGATES else ("id", word))
        else:
            out.append(("sym", sym))
    return out


class Parser:
    def __init__(self, tokens):
        self.t, self.i = tokens, 0

    def peek(self, kind=None, value=None):
        if self.i >= len(self.t):
            return False
        k, v = self.t[self.i]
        return (kind is None or k == kind) and (value is None or v == value)

    def take(self, kind=None, value=None):
        if not self.peek(kind, value):
            raise SQLError("syntax error")
        self.i += 1
        return self.t[self.i - 1][1]

    def accept(self, kind, value=None):
        if self.peek(kind, value):
            self.i += 1
            return True
        return False

    def term(self):
        """A column name or an aggregate: ('col', name) or ('agg', FUNC, arg)."""
        if self.peek("kw") and self.t[self.i][1] in AGGREGATES:
            func = self.take("kw")
            self.take("sym", "(")
            arg = "*" if func == "COUNT" and self.accept("sym", "*") else self.take("id")
            self.take("sym", ")")
            return ("agg", func, arg)
        return ("col", self.take("id"))

    def query(self):
        self.take("kw", "SELECT")
        items = []
        if self.accept("sym", "*"):
            items = None
        else:
            while True:
                term = self.term()
                alias = self.take("id") if self.accept("kw", "AS") else None
                items.append((term, alias))
                if not self.accept("sym", ","):
                    break
        self.take("kw", "FROM")
        table = self.take("id")
        where = group = None
        order, limit = [], None
        if self.accept("kw", "WHERE"):
            where = self.disjunction()
        if self.accept("kw", "GROUP"):
            self.take("kw", "BY")
            group = [self.take("id")]
            while self.accept("sym", ","):
                group.append(self.take("id"))
        if self.accept("kw", "ORDER"):
            self.take("kw", "BY")
            while True:
                term = self.term()
                desc = self.accept("kw", "DESC")
                if not desc:
                    self.accept("kw", "ASC")
                order.append((term, desc))
                if not self.accept("sym", ","):
                    break
        if self.accept("kw", "LIMIT"):
            limit = self.take("num")
            if not isinstance(limit, int):
                raise SQLError("syntax error")
        if self.i != len(self.t):
            raise SQLError("syntax error")
        return items, table, where, group, order, limit

    def disjunction(self):
        node = self.conjunction()
        while self.accept("kw", "OR"):
            node = ("or", node, self.conjunction())
        return node

    def conjunction(self):
        node = self.negation()
        while self.accept("kw", "AND"):
            node = ("and", node, self.negation())
        return node

    def negation(self):
        if self.accept("kw", "NOT"):
            return ("not", self.negation())
        if self.accept("sym", "("):
            node = self.disjunction()
            self.take("sym", ")")
            return node
        left = self.operand()
        if self.accept("kw", "LIKE"):
            return ("like", left, self.take("str"))
        op = self.take("sym")
        if op not in ("=", "!=", "<>", "<", "<=", ">", ">="):
            raise SQLError("syntax error")
        return ("cmp", "!=" if op == "<>" else op, left, self.operand())

    def operand(self):
        if self.peek("num"):
            return ("lit", self.take())
        if self.peek("str"):
            return ("lit", self.take())
        return ("col", self.take("id"))


def load(table):
    path = f"{table}.csv"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table) or not os.path.exists(path):
        raise SQLError(f"no such table: {table}")
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    header, data = rows[0], [r for r in rows[1:] if r]
    for i, name in enumerate(header):
        values = [r[i] for r in data]
        if values and all(NUMBER.fullmatch(v) for v in values):
            kind = int if all("." not in v for v in values) else float
            for r in data:
                r[i] = kind(r[i])
    return header, [dict(zip(header, r)) for r in data]


def order_key(value):
    # numbers sort before text, as in SQLite
    return (0, value, "") if isinstance(value, (int, float)) else (1, 0, value)


def compare(op, a, b):
    ka, kb = order_key(a), order_key(b)
    return {"=": ka == kb, "!=": ka != kb, "<": ka < kb, "<=": ka <= kb, ">": ka > kb, ">=": ka >= kb}[op]


def like(value, pattern):
    regex = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern)
    return re.fullmatch(regex, fmt(value), re.S | re.I) is not None


def test(node, row, columns):
    kind = node[0]
    if kind == "or":
        return test(node[1], row, columns) or test(node[2], row, columns)
    if kind == "and":
        return test(node[1], row, columns) and test(node[2], row, columns)
    if kind == "not":
        return not test(node[1], row, columns)
    if kind == "like":
        return like(value_of(node[1], row, columns), node[2])
    return compare(node[1], value_of(node[2], row, columns), value_of(node[3], row, columns))


def value_of(operand, row, columns):
    if operand[0] == "lit":
        return operand[1]
    if operand[1] not in columns:
        raise SQLError(f"no such column: {operand[1]}")
    return row[operand[1]]


def aggregate(func, arg, rows, columns):
    if arg != "*" and arg not in columns:
        raise SQLError(f"no such column: {arg}")
    if func == "COUNT":
        return len(rows)
    values = [r[arg] for r in rows]
    if not values:
        return None
    if func == "MIN":
        return min(values, key=order_key)
    if func == "MAX":
        return max(values, key=order_key)
    if any(not isinstance(v, (int, float)) for v in values):
        raise SQLError(f"not a number column: {arg}")
    return sum(values) if func == "SUM" else sum(values) / len(values)


def fmt(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(round(value, 6))
    return str(value)


def label(term, alias):
    if alias:
        return alias
    return term[1] if term[0] == "col" else f"{term[1]}({term[2]})"


def execute(query):
    items, table, where, group, order, limit = Parser(tokenize(query)).query()
    columns, rows = load(table)
    rows = [r for r in rows if where is None or test(where, r, columns)]
    if items is None:
        items = [(("col", c), None) for c in columns]
    for term, _ in items:
        if term[0] == "col" and term[1] not in columns:
            raise SQLError(f"no such column: {term[1]}")
    grouped = group is not None or any(term[0] == "agg" for term, _ in items)
    aliases = {alias: term for term, alias in items if alias}
    if grouped:
        for name in group or []:
            if name not in columns:
                raise SQLError(f"no such column: {name}")
        for term, _ in items:
            if term[0] == "col" and term[1] not in (group or []):
                raise SQLError(f"not grouped: {term[1]}")
        buckets = {}
        for r in rows:
            buckets.setdefault(tuple(r[g] for g in group or []), []).append(r)
        if not group and not buckets:
            buckets[()] = []

        def term_value(term, key, members):
            if term[0] == "col" and term[1] in aliases:
                term = aliases[term[1]]
            if term[0] == "agg":
                return aggregate(term[1], term[2], members, columns)
            if term[1] not in (group or []):
                raise SQLError(f"not grouped: {term[1]}")
            return key[group.index(term[1])]
        records = [([term_value(t, k, m) for t, _ in items], [term_value(t, k, m) for t, _ in order])
                   for k, m in buckets.items()]
    else:
        def term_value(term, r):
            if term[0] == "col" and term[1] in aliases:
                term = aliases[term[1]]
            if term[0] == "agg" or term[1] not in columns:
                raise SQLError(f"no such column: {term[1]}")
            return r[term[1]]
        records = [([term_value(t, r) for t, _ in items], [term_value(t, r) for t, _ in order]) for r in rows]
    for n in range(len(order) - 1, -1, -1):
        records.sort(key=lambda rec: (rec[1][n] is None, order_key(rec[1][n]) if rec[1][n] is not None else 0),
                     reverse=order[n][1])
    if limit is not None:
        records = records[:limit]
    return [label(t, a) for t, a in items], [values for values, _ in records]


def main(argv):
    try:
        if len(argv) != 1:
            raise SQLError("usage: minisql.py QUERY")
        header, rows = execute(argv[0])
    except SQLError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(header)
    for values in rows:
        out.writerow([fmt(v) for v in values])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
