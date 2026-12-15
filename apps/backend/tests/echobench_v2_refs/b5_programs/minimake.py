"""A subset of make: variables, rules, phony targets, timestamps, automatic variables, -n."""
import os
import re
import subprocess
import sys


class MakeError(Exception):
    pass


NAME = r"[A-Za-z_][A-Za-z0-9_]*"


class Makefile:
    def __init__(self, path):
        self.dir = os.path.dirname(os.path.abspath(path))
        self.vars = {}  # name -> (value, recursive)
        self.rules = {}  # target -> {"prereqs": [...], "recipe": [...]}
        self.phony = set()
        self.default = None
        current = None
        with open(path, encoding="utf-8") as handle:
            for raw in handle.read().splitlines():
                if raw.startswith("\t"):
                    if current is None:
                        raise MakeError("recipe line before any rule")
                    for target in current:
                        self.rules[target]["recipe"].append(raw[1:])
                    continue
                line = raw.split("#", 1)[0].rstrip()
                if not line.strip():
                    continue
                m = re.fullmatch(rf"\s*({NAME})\s*(:?=)\s*(.*)", line)
                if m:
                    name, op, value = m.groups()
                    self.vars[name] = (self.expand(value.strip()), False) if op == ":=" else (value.strip(), True)
                    current = None
                    continue
                if ":" not in line:
                    raise MakeError(f"syntax error: {line.strip()}")
                left, right = line.split(":", 1)
                targets, prereqs = self.expand(left).split(), self.expand(right).split()
                if not targets:
                    raise MakeError(f"syntax error: {line.strip()}")
                if targets == [".PHONY"]:
                    self.phony.update(prereqs)
                    current = None
                    continue
                for target in targets:
                    rule = self.rules.setdefault(target, {"prereqs": [], "recipe": []})
                    rule["prereqs"] += prereqs
                    if self.default is None and not target.startswith("."):
                        self.default = target
                current = targets

    def expand(self, text, auto=None, stack=()):
        out, i = [], 0
        while i < len(text):
            ch = text[i]
            if ch != "$" or i + 1 == len(text):
                out.append(ch)
                i += 1
                continue
            nxt = text[i + 1]
            if nxt == "$":
                out.append("$")
                i += 2
            elif nxt in "({":
                close = ")" if nxt == "(" else "}"
                end = text.find(close, i + 2)
                if end < 0:
                    raise MakeError("unterminated variable reference")
                out.append(self.value(text[i + 2:end], auto, stack))
                i = end + 1
            else:
                out.append(auto[nxt] if auto and nxt in auto else self.value(nxt, auto, stack))
                i += 2
        return "".join(out)

    def value(self, name, auto, stack):
        if name in stack:
            raise MakeError(f"recursive variable {name}")
        value, recursive = self.vars.get(name, ("", False))
        return self.expand(value, auto, stack + (name,)) if recursive else value


class Builder:
    def __init__(self, mk, dry):
        self.mk, self.dry, self.done, self.ran = mk, dry, {}, 0

    def mtime(self, name):
        path = os.path.join(self.mk.dir, name)
        return os.stat(path).st_mtime_ns if os.path.exists(path) else None

    def build(self, target, parent=None, chain=()):
        if target in chain:
            raise MakeError(f"circular dependency: {target}")
        if target in self.done:
            return self.done[target]
        rule = self.mk.rules.get(target)
        if rule is None:
            if self.mtime(target) is not None and target not in self.mk.phony:
                self.done[target] = False
                return False
            if parent is None:
                raise MakeError(f"No rule to make target '{target}'.")
            raise MakeError(f"No rule to make target '{target}', needed by '{parent}'.")
        prereqs = list(dict.fromkeys(rule["prereqs"]))
        rebuilt = [self.build(p, target, chain + (target,)) for p in prereqs]
        mine = self.mtime(target)
        stale = (target in self.mk.phony or mine is None or any(rebuilt)
                 or any((self.mtime(p) or 0) > mine for p in prereqs))
        if stale and rule["recipe"]:
            auto = {"@": target, "<": prereqs[0] if prereqs else "", "^": " ".join(prereqs)}
            for line in rule["recipe"]:
                text = self.mk.expand(line, auto)
                silent = ignore = False
                while text[:1] in ("@", "-"):
                    silent |= text[0] == "@"
                    ignore |= text[0] == "-"
                    text = text[1:]
                text = text.strip()
                self.ran += 1
                if self.dry or not silent:
                    print(text, flush=True)
                if self.dry:
                    continue
                code = subprocess.run(["sh", "-c", text], cwd=self.mk.dir).returncode
                if code and not ignore:
                    raise MakeError(f"[{target}] Error {code}")
        self.done[target] = stale
        return stale


def main(argv):
    path, dry, goals = "Makefile", False, []
    args = list(argv)
    while args:
        arg = args.pop(0)
        if arg == "-f" and args:
            path = args.pop(0)
        elif arg == "-n":
            dry = True
        else:
            goals.append(arg)
    try:
        mk = Makefile(path)
        goals = goals or ([mk.default] if mk.default else [])
        if not goals:
            raise MakeError("No targets.")
        builder = Builder(mk, dry)
        for goal in goals:
            before = builder.ran
            builder.build(goal)
            if builder.ran == before:
                print(f"minimake: Nothing to be done for '{goal}'.", flush=True)
    except (MakeError, OSError) as exc:
        print(f"minimake: *** {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
