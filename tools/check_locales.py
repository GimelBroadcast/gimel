# -*- coding: utf-8 -*-
"""
Tells which texts each language is missing, which ones it has in excess, and where the %s or %d do not match the
original. Exits with 1 if anything is missing.

    python tools/check_locales.py
"""

import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gimel import language                                     # noqa: E402

OUTSIDE = ("locales", "__pycache__")
SCRIPTS = ("main.py",)                  # outside the package, and with texts of their own
_JS = re.compile(r"""\b(?:T|F|N_)\(\s*'((?:[^'\\]|\\.)*)'""")
_LBL = re.compile(r"<[^>]*\bdata-t\b[^>]*>([^<]+)<")
_PCT = re.compile(r"%(?:\(\w+\))?[-0-9.]*[sdgf]")


def _text(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    return None


def from_program() -> set:
    res = set()
    for base, dirs, fs in os.walk(os.path.join(ROOT, "gimel")):
        dirs[:] = [d for d in dirs if d not in OUTSIDE]
        for f in fs:
            path = os.path.join(base, f)
            if f.endswith(".py"):
                with open(path, encoding="utf-8") as fh:
                    tree = ast.parse(fh.read())
                for n in ast.walk(tree):
                    if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("tr", "N_") and n.args:
                        # tr(a if x else b) counts too
                        for m in [n.args[0]] + ([n.args[0].body, n.args[0].orelse] if isinstance(n.args[0], ast.IfExp) else []):
                            if _text(m):
                                res.add(_text(m))
            elif f.endswith((".js", ".html")):
                with open(path, encoding="utf-8") as fh:
                    s = fh.read()
                res.update(re.sub(r"\\(.)", r"\1", x) for x in _JS.findall(s))
                res.update(x.strip() for x in _LBL.findall(s))
    for f in SCRIPTS:
        with open(os.path.join(ROOT, f), encoding="utf-8") as fh:
            for n in ast.walk(ast.parse(fh.read())):
                if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and _text(n.args[0]):
                    res.add(_text(n.args[0]))
    res |= from_schema()
    return {x for x in res if x}


def from_schema() -> set:
    from gimel import schema, schema_suite
    res = set()
    for v in list(vars(schema).values()) + list(vars(schema_suite).values()):
        if isinstance(v, list):
            for c in v:
                if isinstance(c, dict):
                    res.update(c.get(k) for k in ("label", "help", "suffix") if c.get(k))
                    res.update(o[1] for o in c.get("options", ()))
    return res


def main() -> int:
    texts = from_program()
    bad = 0
    for code, name in language.LANGUAGES:
        if code == "en":
            continue
        module = __import__("gimel.locales." + code, fromlist=["TEXTS"])
        table, equal = module.TEXTS, set(getattr(module, "SAME", ()))
        missing = sorted(texts - set(table) - equal)
        surplus = sorted(set(table) - texts)
        odd = [k for k, v in table.items() if sorted(_PCT.findall(k)) != sorted(_PCT.findall(v))]
        print("%s: %d missing, %d in excess, %d with different %%s" % (name, len(missing), len(surplus), len(odd)))
        for caption, entries in (("MISSING", missing), ("EXCESS", surplus), ("DIFFERENT %", odd)):
            for x in entries:
                print("  %s  %r" % (caption, x))
        bad += len(missing) + len(odd)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
