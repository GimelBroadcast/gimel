#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GIMEL Locuciones: grabar la voz encima de un programa pregrabado.

    python locuciones.py                     # abre la ventana
    python locuciones.py "programa.gpa"      # con ese programa ya abierto

Es un programa aparte: no emite, y se puede usar con GIMEL en antena. El
trabajo esta en gimel/programa.py (los .gpa), gimel/estudio.py (el audio) y
gimel/ui/locuciones.py (la ventana).
"""

import argparse
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PUERTO = 48953                # se coge mientras esta abierto: asi lo sabe el instalador


def main() -> int:
    ap = argparse.ArgumentParser(description="GIMEL Locuciones: la voz encima de un pregrabado")
    ap.add_argument("programa", nargs="?", default="", help="un .gpa o un audio")
    ap.add_argument("--datos", default="", help="carpeta de datos (la de GIMEL, por defecto)")
    a = ap.parse_args()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PUERTO))
    except OSError:
        pass                                              # ya hay otro abierto: no importa, se pueden abrir varios
    from gimel.ui.locuciones import lanzar
    return lanzar(a.programa, a.datos)


if __name__ == "__main__":
    sys.exit(main())
