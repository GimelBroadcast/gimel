# -*- coding: utf-8 -*-
"""
Dice que textos le faltan a cada idioma, cuales le sobran y en cuales no
coinciden los %s o %d con el original. Sale con 1 si falta algo.

    python herramientas/comprobar_idiomas.py
"""

import ast
import os
import re
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from gimel import idioma                                     # noqa: E402

FUERA = ("idiomas", "__pycache__")
_JS = re.compile(r"""\b(?:T|F|N_)\(\s*'((?:[^'\\]|\\.)*)'""")
_ETQ = re.compile(r"<[^>]*\bdata-t\b[^>]*>([^<]+)<")
_PCT = re.compile(r"%(?:\(\w+\))?[-0-9.]*[sdgf]")


def _texto(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    return None


def del_programa() -> set:
    res = set()
    for base, dirs, fs in os.walk(os.path.join(RAIZ, "gimel")):
        dirs[:] = [d for d in dirs if d not in FUERA]
        for f in fs:
            ruta = os.path.join(base, f)
            if f.endswith(".py"):
                with open(ruta, encoding="utf-8") as fh:
                    arbol = ast.parse(fh.read())
                for n in ast.walk(arbol):
                    if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("tr", "N_") and n.args:
                        # tr(a if x else b) tambien cuenta
                        for m in [n.args[0]] + ([n.args[0].body, n.args[0].orelse] if isinstance(n.args[0], ast.IfExp) else []):
                            if _texto(m):
                                res.add(_texto(m))
            elif f.endswith((".js", ".html")):
                with open(ruta, encoding="utf-8") as fh:
                    s = fh.read()
                res.update(re.sub(r"\\(.)", r"\1", x) for x in _JS.findall(s))
                res.update(x.strip() for x in _ETQ.findall(s))
    res |= del_esquema()
    return {x for x in res if x}


def del_esquema() -> set:
    from gimel import esquema
    res = set()
    for v in vars(esquema).values():
        if isinstance(v, list):
            for c in v:
                if isinstance(c, dict):
                    res.update(c.get(k) for k in ("etiqueta", "ayuda", "sufijo") if c.get(k))
                    res.update(o[1] for o in c.get("opciones", ()))
    return res


def main() -> int:
    textos = del_programa()
    mal = 0
    for codigo, nombre in idioma.IDIOMAS:
        if codigo == "es":
            continue
        modulo = __import__("gimel.idiomas." + codigo, fromlist=["TEXTOS"])
        tabla, igual = modulo.TEXTOS, set(getattr(modulo, "IGUAL", ()))
        faltan = sorted(textos - set(tabla) - igual)
        sobran = sorted(set(tabla) - textos)
        raros = [k for k, v in tabla.items() if sorted(_PCT.findall(k)) != sorted(_PCT.findall(v))]
        print("%s: faltan %d, sobran %d, con los %% distintos %d" % (nombre, len(faltan), len(sobran), len(raros)))
        for rotulo, lista in (("FALTA", faltan), ("SOBRA", sobran), ("% DISTINTOS", raros)):
            for x in lista:
                print("  %s  %r" % (rotulo, x))
        mal += len(faltan) + len(raros)
    return 1 if mal else 0


if __name__ == "__main__":
    sys.exit(main())
