# -*- coding: utf-8 -*-
"""
Registro de emision: una linea por cada audio que sale al aire, con su hora
real. Un fichero CSV por dia en datos/registro (sirve de certificado de las
cunas emitidas). Las ultimas lineas se guardan tambien en memoria para la
interfaz.
"""

import csv
import io
import os
import threading
from collections import deque
from datetime import datetime

from .idioma import N_

CABECERA = ("fecha", "hora", "tipo", "titulo", "artista", "segundos", "nota", "fichero")

# El fichero se escribe siempre en español, este el programa en el idioma que
# este: un registro con los tipos en dos idiomas no habria quien lo filtrara.
# Las interfaces traducen el tipo al ensenarlo.
NOMBRES = {"cancion": N_("Canción"), "jingle": N_("Jingle"), "senal": N_("Señal horaria"),
           "evento": N_("Evento"), "cuna": N_("Cuña"), "relleno": N_("Relleno"),
           "jingle_publi": N_("Jingle de bloque"), "cue": N_("CUE"), "silencio": N_("Silencio"),
           "sistema": N_("Sistema"), "auxiliar": N_("Auxiliar"), "botonera": N_("Botonera"),
           "enlace": N_("Enlace con la cadena"), "emergencia": N_("Emergencia"),
           "programa": N_("Programa"), "cuna_no": N_("Cuña no emitida"), "cuna_corta": N_("Cuña interrumpida")}

CORTADA = "cortada"           # nota de una cuna a la que se le ha cortado el final
PENDIENTE = ".pendiente"      # AAAA-MM-DD.pendiente: lo que no se pudo escribir en el .csv de ese dia


class Registro:
    def __init__(self, carpeta: str = ""):
        self.carpeta = carpeta
        self.ultimas = deque(maxlen=500)
        self._lock = threading.Lock()
        self._pend = {}               # fichero -> lineas que aun no se han podido escribir
        if carpeta:
            os.makedirs(carpeta, exist_ok=True)

    def escribir(self, cuando: float, tipo: str, titulo: str = "", artista: str = "",
                 segundos: float = 0.0, nota: str = "", fichero: str = "") -> None:
        d = datetime.fromtimestamp(cuando)
        fila = (d.strftime("%Y-%m-%d"), d.strftime("%H:%M:%S.") + "%03d" % (d.microsecond // 1000),
                NOMBRES.get(tipo, tipo), titulo, artista, "%.1f" % segundos, nota, fichero)
        self.ultimas.append({"t": cuando, "tipo": tipo, "titulo": titulo, "artista": artista,
                             "dur": segundos, "nota": nota})
        if not self.carpeta:
            return
        ruta = os.path.join(self.carpeta, d.strftime("%Y-%m-%d") + ".csv")
        with self._lock:
            # si el .csv esta abierto en Excel no deja escribir: la linea espera en memoria y
            # en un fichero al lado, y entra en su sitio en cuanto se pueda. No se pierde ninguna
            self._pend.setdefault(ruta, self._leer_pendiente(ruta)).append(fila)
            if not self._volcar(ruta):
                self._anotar_pendiente(ruta, fila)

    @staticmethod
    def _al_lado(ruta: str) -> str:
        return ruta[:-4] + PENDIENTE

    def _leer_pendiente(self, ruta: str) -> list:
        try:
            with open(self._al_lado(ruta), "r", encoding="utf-8", newline="") as fh:
                return [tuple(f) for f in csv.reader(fh, delimiter=";") if len(f) == len(CABECERA)]
        except OSError:
            return []

    def _anotar_pendiente(self, ruta: str, fila) -> None:
        try:
            with open(self._al_lado(ruta), "a", encoding="utf-8", newline="") as fh:
                csv.writer(fh, delimiter=";").writerow(fila)
        except OSError:
            pass                                          # disco lleno: queda la memoria, y se sigue emitiendo

    def _volcar(self, ruta: str) -> bool:
        """Lo pendiente de un dia, a su .csv. False si no se deja."""
        filas = self._pend.get(ruta) or []
        try:
            nuevo = not os.path.exists(ruta) or not os.path.getsize(ruta)
            sal = io.StringIO()
            w = csv.writer(sal, delimiter=";")
            if nuevo:
                w.writerow(CABECERA)
            w.writerows(filas)
            with open(ruta, "a", encoding="utf-8-sig" if nuevo else "utf-8", newline="") as fh:
                fh.write(sal.getvalue())                  # de una vez: o entra todo o no entra nada
        except OSError:
            return False
        self._pend.pop(ruta, None)
        try:
            os.remove(self._al_lado(ruta))
        except OSError:
            pass
        return True

    def vaciar(self) -> None:
        """Vuelve a intentar lo que no se pudo escribir. Lo llama el emisor cada pocos segundos."""
        if not self.carpeta:
            return
        with self._lock:
            try:
                for f in os.listdir(self.carpeta):        # tambien lo de una sesion anterior
                    if f.endswith(PENDIENTE):
                        ruta = os.path.join(self.carpeta, f[:-len(PENDIENTE)] + ".csv")
                        if ruta not in self._pend:
                            self._pend[ruta] = self._leer_pendiente(ruta)
            except OSError:
                pass
            for ruta in list(self._pend):
                self._volcar(ruta)

    def dias(self) -> list:
        """Fechas (AAAA-MM-DD) de las que hay registro, de la mas reciente a la mas antigua."""
        if not self.carpeta:
            return []
        try:
            return sorted((f[:-4] for f in os.listdir(self.carpeta) if f.endswith(".csv")),
                          reverse=True)
        except OSError:
            return []

    def leer(self, fecha: str, limite: int = 5000) -> list:
        """Las lineas de un dia, como dicts con las claves de CABECERA."""
        if not self.carpeta or not fecha.replace("-", "").isdigit():
            return []
        ruta = os.path.join(self.carpeta, fecha + ".csv")
        try:
            with open(ruta, "r", encoding="utf-8-sig", newline="") as fh:
                filas = list(csv.DictReader(fh, delimiter=";"))
        except OSError:
            filas = []
        with self._lock:
            espera = self._pend.get(ruta) or self._leer_pendiente(ruta)
            filas += [dict(zip(CABECERA, f)) for f in espera]
        return filas[-limite:]
