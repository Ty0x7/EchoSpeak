"""A small Scheme: lexical closures, proper tail calls, deep recursion, exact printing."""
import re
import sys

sys.setrecursionlimit(100000)


class LispError(Exception):
    pass


class Symbol(str):
    pass


class Pair:
    __slots__ = ("car", "cdr")

    def __init__(self, car, cdr):
        self.car, self.cdr = car, cdr


class Nil:
    pass


NIL = Nil()


class Lambda:
    def __init__(self, params, body, env):
        self.params, self.body, self.env = params, body, env


class Builtin:
    def __init__(self, fn, lo, hi=None):
        self.fn, self.lo, self.hi = fn, lo, hi


TOKEN = re.compile(r'\s*(?:;[^\n]*|(\()|(\))|(\')|("(?:\\.|[^"\\])*")|([^\s()\';"]+))')


def tokenize(text):
    tokens, pos = [], 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                break
            raise LispError("syntax error")
        pos = m.end()
        if m.group(0).strip().startswith(";") or not m.group(0).strip():
            continue
        tokens.append(m.group(0).strip())
    return tokens


def atom(token):
    if token.startswith('"'):
        return re.sub(r'\\(.)', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), token[1:-1])
    if token == "#t":
        return True
    if token == "#f":
        return False
    if re.fullmatch(r"[-+]?\d+", token):
        return int(token)
    if re.fullmatch(r"[-+]?(\d+\.\d*|\.\d+)", token):
        return float(token)
    return Symbol(token)


def from_list(items, tail=NIL):
    out = tail
    for item in reversed(items):
        out = Pair(item, out)
    return out


def read_all(text):
    tokens, pos, forms = tokenize(text), 0, []

    def read():
        nonlocal pos
        if pos >= len(tokens):
            raise LispError("syntax error")
        token = tokens[pos]
        pos += 1
        if token == "(":
            items = []
            while True:
                if pos >= len(tokens):
                    raise LispError("syntax error")
                if tokens[pos] == ")":
                    pos += 1
                    return from_list(items)
                if tokens[pos] == "." and items:
                    pos += 1
                    tail = read()
                    if pos >= len(tokens) or tokens[pos] != ")":
                        raise LispError("syntax error")
                    pos += 1
                    return from_list(items, tail)
                items.append(read())
        if token == ")":
            raise LispError("syntax error")
        if token == "'":
            return from_list([Symbol("quote"), read()])
        return atom(token)

    while pos < len(tokens):
        forms.append(read())
    return forms


def to_list(x):
    out = []
    while isinstance(x, Pair):
        out.append(x.car)
        x = x.cdr
    if x is not NIL:
        raise LispError("syntax error")
    return out


class Env:
    def __init__(self, names=(), values=(), outer=None):
        self.vars, self.outer = dict(zip(names, values)), outer

    def find(self, name):
        env = self
        while env is not None:
            if name in env.vars:
                return env
            env = env.outer
        raise LispError(f"unbound symbol: {name}")


def is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def nums(args):
    for a in args:
        if not is_num(a):
            raise LispError("not a number")
    return args


def divide(*args):
    nums(args)
    if len(args) == 1:
        args = (1,) + args
    out = args[0]
    for b in args[1:]:
        if b == 0:
            raise LispError("division by zero")
        if isinstance(out, int) and isinstance(b, int) and out % b == 0:
            out //= b
        else:
            out = out / b
    return out


def minus(*args):
    nums(args)
    return -args[0] if len(args) == 1 else args[0] - sum(args[1:])


def intdiv(kind):
    def fn(a, b):
        if not (isinstance(a, int) and isinstance(b, int)) or isinstance(a, bool) or isinstance(b, bool):
            raise LispError("not a number")
        if b == 0:
            raise LispError("division by zero")
        q = abs(a) // abs(b) * (1 if (a >= 0) == (b >= 0) else -1)
        if kind == "quotient":
            return q
        r = a - q * b
        return r if kind == "remainder" or r == 0 or (r > 0) == (b > 0) else r + b
    return fn


def chain(test):
    def fn(*args):
        nums(args)
        return all(test(a, b) for a, b in zip(args, args[1:]))
    return fn


def car(x):
    if not isinstance(x, Pair):
        raise LispError("not a pair")
    return x.car


def cdr(x):
    if not isinstance(x, Pair):
        raise LispError("not a pair")
    return x.cdr


def equal(a, b):
    if isinstance(a, Pair) and isinstance(b, Pair):
        return equal(a.car, b.car) and equal(a.cdr, b.cdr)
    return eqv(a, b) or (type(a) is str and type(b) is str and a == b)


def eqv(a, b):
    if a is b:
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return False
    return type(a) is type(b) and isinstance(a, (int, float, Symbol)) and a == b


def length(x):
    return len(to_list(x))


def apply_proc(proc, args):
    if isinstance(proc, Builtin):
        if len(args) < proc.lo or (proc.hi is not None and len(args) > proc.hi):
            raise LispError("wrong number of arguments")
        return proc.fn(*args)
    if isinstance(proc, Lambda):
        return evaluate(Pair(Symbol("begin"), proc.body), bind(proc, args))
    raise LispError("not a procedure")


def bind(proc, args):
    if len(args) != len(proc.params):
        raise LispError("wrong number of arguments")
    return Env(proc.params, args, proc.env)


def global_env():
    env = Env()
    table = {
        "+": Builtin(lambda *a: sum(nums(a)), 0), "*": Builtin(lambda *a: _product(nums(a)), 0),
        "-": Builtin(minus, 1), "/": Builtin(divide, 1),
        "quotient": Builtin(intdiv("quotient"), 2, 2), "remainder": Builtin(intdiv("remainder"), 2, 2),
        "modulo": Builtin(intdiv("modulo"), 2, 2),
        "=": Builtin(chain(lambda a, b: a == b), 1), "<": Builtin(chain(lambda a, b: a < b), 1),
        ">": Builtin(chain(lambda a, b: a > b), 1), "<=": Builtin(chain(lambda a, b: a <= b), 1),
        ">=": Builtin(chain(lambda a, b: a >= b), 1),
        "not": Builtin(lambda x: x is False, 1, 1), "eq?": Builtin(eqv, 2, 2), "equal?": Builtin(equal, 2, 2),
        "cons": Builtin(Pair, 2, 2), "car": Builtin(car, 1, 1), "cdr": Builtin(cdr, 1, 1),
        "list": Builtin(lambda *a: from_list(list(a)), 0), "length": Builtin(length, 1, 1),
        "null?": Builtin(lambda x: x is NIL, 1, 1), "pair?": Builtin(lambda x: isinstance(x, Pair), 1, 1),
        "number?": Builtin(is_num, 1, 1),
        "apply": Builtin(lambda f, xs: apply_proc(f, to_list(xs)), 2, 2),
        "map": Builtin(lambda f, xs: from_list([apply_proc(f, [x]) for x in to_list(xs)]), 2, 2),
    }
    env.vars.update({Symbol(k): v for k, v in table.items()})
    return env


def _product(args):
    out = 1
    for a in args:
        out *= a
    return out


def evaluate(x, env):
    while True:
        if isinstance(x, Symbol):
            return env.find(x).vars[x]
        if not isinstance(x, Pair):
            if x is NIL:
                raise LispError("syntax error")
            return x
        op, args = x.car, to_list(x.cdr)
        if op == "quote":
            if len(args) != 1:
                raise LispError("syntax error")
            return args[0]
        if op == "if":
            if len(args) not in (2, 3):
                raise LispError("syntax error")
            if evaluate(args[0], env) is not False:
                x = args[1]
            elif len(args) == 3:
                x = args[2]
            else:
                return False
            continue
        if op == "define":
            if not args:
                raise LispError("syntax error")
            if isinstance(args[0], Pair):
                name, params = args[0].car, to_list(args[0].cdr)
                if not isinstance(name, Symbol) or not all(isinstance(p, Symbol) for p in params) or len(args) < 2:
                    raise LispError("syntax error")
                env.vars[name] = Lambda(params, from_list(args[1:]), env)
            else:
                if not isinstance(args[0], Symbol) or len(args) != 2:
                    raise LispError("syntax error")
                env.vars[args[0]] = evaluate(args[1], env)
            return None
        if op == "set!":
            if len(args) != 2 or not isinstance(args[0], Symbol):
                raise LispError("syntax error")
            target = env.find(args[0])
            target.vars[args[0]] = evaluate(args[1], env)
            return None
        if op == "lambda":
            if len(args) < 2:
                raise LispError("syntax error")
            params = to_list(args[0])
            if not all(isinstance(p, Symbol) for p in params):
                raise LispError("syntax error")
            return Lambda(params, from_list(args[1:]), env)
        if op == "begin":
            if not args:
                return None
            for form in args[:-1]:
                evaluate(form, env)
            x = args[-1]
            continue
        if op == "let":
            if len(args) < 2:
                raise LispError("syntax error")
            pairs = [to_list(b) for b in to_list(args[0])]
            if any(len(b) != 2 or not isinstance(b[0], Symbol) for b in pairs):
                raise LispError("syntax error")
            env = Env([b[0] for b in pairs], [evaluate(b[1], env) for b in pairs], env)
            for form in args[1:-1]:
                evaluate(form, env)
            x = args[-1]
            continue
        if op == "cond":
            chosen = None
            for clause in args:
                parts = to_list(clause)
                if not parts:
                    raise LispError("syntax error")
                if parts[0] == "else" or evaluate(parts[0], env) is not False:
                    chosen = parts
                    break
            if chosen is None:
                return False
            if len(chosen) == 1:
                return True if chosen[0] == "else" else evaluate(chosen[0], env)
            for form in chosen[1:-1]:
                evaluate(form, env)
            x = chosen[-1]
            continue
        if op in ("and", "or"):
            if not args:
                return op == "and"
            stop = False
            for form in args[:-1]:
                value = evaluate(form, env)
                if (value is False) == (op == "and"):
                    stop = True
                    break
            if stop:
                return value
            x = args[-1]
            continue
        proc = evaluate(op, env)
        values = [evaluate(a, env) for a in args]
        if isinstance(proc, Lambda):
            env = bind(proc, values)
            body = to_list(proc.body)
            for form in body[:-1]:
                evaluate(form, env)
            x = body[-1]
            continue
        return apply_proc(proc, values)


def show(x):
    if x is True:
        return "#t"
    if x is False:
        return "#f"
    if x is NIL:
        return "()"
    if isinstance(x, Symbol):
        return str(x)
    if isinstance(x, str):
        return '"' + x.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(x, (Lambda, Builtin)):
        return "#<procedure>"
    if isinstance(x, Pair):
        parts = []
        while isinstance(x, Pair):
            parts.append(show(x.car))
            x = x.cdr
        return "(" + " ".join(parts) + ("" if x is NIL else " . " + show(x)) + ")"
    return repr(x)


def run(text, out=sys.stdout):
    env = global_env()
    for form in read_all(text):
        is_define = isinstance(form, Pair) and form.car == "define"
        value = evaluate(form, env)
        if not is_define and value is not None:
            print(show(value), file=out, flush=True)


def main(argv):
    with open(argv[0], encoding="utf-8") as handle:
        text = handle.read()
    try:
        run(text)
    except LispError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except RecursionError:
        print("error: recursion too deep", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
