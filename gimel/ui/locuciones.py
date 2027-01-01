# -*- coding: utf-8 -*-
"""
GIMEL Locuciones: el programa aparte para hablar encima de un pregrabado.

Se abre un .gpa (lo hace GIMEL: Archivo > Pregrabar horas) o cualquier audio,
salen los momentos para hablar, y en cada uno se pulsa Grabar: suena el final
de la cancion por los cascos, se habla encima del jingle y la voz queda en su
sitio. Al guardar, el .gpa lleva dentro la mezcla hecha y GIMEL lo emite.

No comparte nada con el GIMEL que emite (ni tarjeta ni hilos): se puede grabar
en el mismo equipo mientras la emisora esta en el aire.
"""

import json
import os
import threading
import time

import numpy as np
from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (QApplication, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QMainWindow, QMessageBox, QProgressDialog, QSplitter, QVBoxLayout,
                             QWidget)

from .. import __version__, rutas
from .. import estudio as modestudio
from .. import motor as modmotor
from ..idioma import tr
from ..programa import FS, ErrorPrograma, Programa, nombre_fichero
from . import estilo
from .formulario import Desplegable
from .paginas import Tarjeta, boton, reestilar
from .widgets import Interruptor, mmss

TITULO = "GIMEL Locuciones"
ANTES = 8.0                   # s de programa que se oyen antes del momento
DESPUES = 25.0                # y que se ven despues


def reloj(t: float) -> str:
    t = max(0.0, t)
    return "%d:%02d:%04.1f" % (t // 3600, t // 60 % 60, t % 60) if t >= 3600 else "%02d:%04.1f" % (t // 60, t % 60)


class Onda(QWidget):
    """El trozo de programa alrededor de un momento, con la locucion encima (se arrastra)."""
    movida = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(200)
        self.ini, self.dur = 0.0, 1.0
        self.base = self.voz = None
        self.mom = None
        self.ofs = 0.0
        self.cabezal = None
        self._agarre = None

    def poner(self, ini, dur, base, mom, voz) -> None:
        self.ini, self.dur, self.mom = ini, max(1.0, dur), mom
        self.base = None if base is None else np.abs(base).max(axis=1)
        self.voz = None if voz is None else np.abs(voz)
        self.ofs = mom["voz"]["ofs"] if mom and mom.get("voz") else 0.0
        self.update()

    def _x(self, t: float) -> float:
        return (t - self.ini) / self.dur * self.width()

    @staticmethod
    def _picos(x, n):
        if x is None or not len(x) or n < 1:
            return np.zeros(0)
        p = np.linspace(0, len(x), n + 1).astype(int)
        return np.maximum.reduceat(x, np.minimum(p[:-1], len(x) - 1))

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0d1014"))
        m = self.mom
        if m is None:
            p.setPen(QColor(estilo.TENUE))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), tr("Abre un programa .gpa o un audio para empezar."))
            return
        a, b = self._x(m["t"]), self._x(m["t"] + m["dur"])
        p.fillRect(QRectF(a, 0, b - a, h), QColor(168, 85, 247, 46))
        p.setPen(QColor("#c9a2f7"))
        p.drawText(QRectF(a + 6, 4, max(60.0, b - a - 8), 18), 0, tr("HABLAR") + "  " + mmss(m["dur"]))
        if m.get("intro"):
            c = self._x(m["t"] + m["dur"] + m["intro"])
            p.fillRect(QRectF(b, 0, c - b, h), QColor(34, 197, 94, 34))
            p.setPen(QColor("#7ee2a3"))
            p.drawText(QRectF(b + 6, 4, 90, 18), 0, tr("INTRO"))
        medio = h * 0.42
        p.setPen(QPen(QColor("#3b6fb6"), 1))
        for i, v in enumerate(self._picos(self.base, w)):
            y = float(v) * h * 0.34
            p.drawLine(i, int(medio - y), i, int(medio + y))
        if self.voz is not None and len(self.voz):
            x0 = self._x(m["t"] + self.ofs)
            an = max(2, int(len(self.voz) / FS / self.dur * w))
            y0 = h * 0.86
            p.fillRect(QRectF(x0, h * 0.73, an, h * 0.25), QColor(255, 176, 0, 42))
            p.setPen(QPen(QColor(estilo.ACENTO), 1))
            tope = max(0.05, float(self.voz.max()))
            for i, v in enumerate(self._picos(self.voz, an)):
                y = float(v) / tope * h * 0.11
                p.drawLine(int(x0) + i, int(y0 - y), int(x0) + i, int(y0 + y))
        if self.cabezal is not None:
            x = self._x(self.cabezal)
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawLine(int(x), 0, int(x), h)

    def _en_voz(self, x: float) -> bool:
        if self.voz is None or self.mom is None:
            return False
        a = self._x(self.mom["t"] + self.ofs)
        return a <= x <= a + len(self.voz) / FS / self.dur * self.width()

    def mousePressEvent(self, e):
        if self._en_voz(e.position().x()):
            self._agarre = (e.position().x(), self.ofs)
            self.setCursor(Qt.CursorShape.SizeHorCursor)

    def mouseMoveEvent(self, e):
        if self._agarre:
            self.ofs = self._agarre[1] + (e.position().x() - self._agarre[0]) / self.width() * self.dur
            self.update()

    def mouseReleaseEvent(self, _):
        if self._agarre:
            movido = self.ofs != self._agarre[1]
            self._agarre = None
            self.unsetCursor()
            if movido:
                self.movida.emit(self.ofs)


class Tira(QWidget):
    """El programa entero de un vistazo, con sus momentos. Se pulsa para ir a un sitio."""
    pulsada = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(62)
        self.picos = None
        self.prog = None
        self.t = None
        self.sel = None
        self.setToolTip(tr("Pulsa en un punto para oír desde ahí o para añadir un momento."))

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0d1014"))
        if self.prog is None:
            return
        d = self.prog.dur
        if self.picos is not None and len(self.picos):
            p.setPen(QColor("#2f4d75"))
            for i, v in enumerate(Onda._picos(self.picos, w)):
                y = float(v) * h * 0.42
                p.drawLine(i, int(h / 2 - y), i, int(h / 2 + y))
        for m in self.prog.momentos:
            x = m["t"] / d * w
            color = QColor(estilo.ACENTO if m["id"] == self.sel else estilo.VERDE if m.get("voz") else "#a855f7")
            p.fillRect(QRectF(x - 1, 0, max(3.0, m["dur"] / d * w), h), color)
        if self.t is not None:
            p.setPen(QPen(QColor("#ffffff"), 1))
            x = int(self.t / d * w)
            p.drawLine(x, 0, x, h)

    def mousePressEvent(self, e):
        if self.prog is not None:
            self.pulsada.emit(max(0.0, min(self.prog.dur, e.position().x() / self.width() * self.prog.dur)))


class Nivel(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(12)
        self.v = 0.0

    def poner(self, pico: float) -> None:
        self.v = max(pico, self.v * 0.82)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0d1014"))
        db = 20 * np.log10(max(self.v, 1e-5))
        x = max(0.0, min(1.0, (db + 54) / 54)) * self.width()
        p.fillRect(QRectF(0, 0, x, self.height()), QColor(estilo.ROJO if db > -2 else "#fbbf24" if db > -9 else estilo.VERDE))


class Locuciones(QMainWindow):
    def __init__(self, ffmpeg: str, datos: str):
        super().__init__()
        self.ffmpeg = ffmpeg
        self.f_ajustes = os.path.join(datos, "locuciones.json")
        self.prog = None
        self.est = modestudio.Estudio()
        self.modo = ""                    # "" | grabar | oir
        self._t0 = 0.0                    # segundo del programa en que empieza lo que suena
        self._sel = None
        self._ocupado = False
        self._libre = 0.0                 # donde se ha pulsado en la tira
        try:
            with open(self.f_ajustes, "r", encoding="utf-8") as fh:
                self.aj = json.load(fh)
        except (OSError, ValueError):
            self.aj = {}
        self.setWindowTitle(TITULO)
        self.resize(1180, 780)
        self.setMinimumSize(960, 640)
        self._montar()
        self._reloj = QTimer(self)
        self._reloj.timeout.connect(self._tic)
        self._reloj.start(40)
        self._cargar()

    # ------------------------------------------------------------ armazon

    def _montar(self) -> None:
        centro = QWidget()
        centro.setObjectName("fondo")
        col = QVBoxLayout(centro)
        col.setContentsMargins(16, 14, 16, 14)
        col.setSpacing(12)
        fila = QHBoxLayout()
        marca = QLabel(TITULO.upper())
        marca.setFont(estilo.texto(13, True, 2.0))
        marca.setStyleSheet("color: %s;" % estilo.ACENTO)
        fila.addWidget(marca)
        self.l_nombre = QLabel("")
        self.l_nombre.setObjectName("tenue")
        fila.addSpacing(12)
        fila.addWidget(self.l_nombre, 1)
        fila.addWidget(boton(tr("Abrir…"), "", self.abrir))
        self.b_guardar = boton(tr("Guardar"), "acento", self.guardar)
        self.b_como = boton(tr("Guardar como…"), "", self.guardar_como)
        self.b_exportar = boton(tr("Exportar a MP3 / WAV…"), "", self.exportar)
        for b in (self.b_guardar, self.b_como, self.b_exportar):
            fila.addWidget(b)
        col.addLayout(fila)
        self.tira = Tira()
        self.tira.pulsada.connect(self._pulsada)
        col.addWidget(self.tira)
        fila = QHBoxLayout()
        self.l_libre = QLabel("")
        self.l_libre.setObjectName("ayuda")
        fila.addWidget(self.l_libre, 1)
        self.b_desde = boton(tr("Oír desde aquí"), "pequeno", lambda: self._oir_desde(self._libre))
        self.b_nuevo = boton(tr("Añadir un momento aquí"), "pequeno", self._anadir)
        fila.addWidget(self.b_desde)
        fila.addWidget(self.b_nuevo)
        col.addLayout(fila)

        part = QSplitter(Qt.Orientation.Horizontal)
        part.setHandleWidth(12)
        izq = Tarjeta(tr("Momentos para hablar"))
        self.lista = QListWidget()
        self.lista.currentRowChanged.connect(self._elegir)
        self.lista.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lista.setTextElideMode(Qt.TextElideMode.ElideRight)
        izq.caja.addWidget(self.lista, 1)
        self.b_quitar = boton(tr("Quitar este momento"), "pequeno", self._quitar_momento)
        izq.caja.addWidget(self.b_quitar)
        part.addWidget(izq)

        der = QWidget()
        d = QVBoxLayout(der)
        d.setContentsMargins(0, 0, 0, 0)
        d.setSpacing(12)
        t = Tarjeta("")
        self.l_entre = QLabel("")
        self.l_entre.setFont(estilo.texto(11, True))
        self.l_entre.setWordWrap(True)
        t.caja.addWidget(self.l_entre)
        self.l_cuenta = QLabel("")
        self.l_cuenta.setFont(estilo.mono(26, True))
        self.l_cuenta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.l_cuenta.setFixedHeight(54)
        t.caja.addWidget(self.l_cuenta)
        self.onda = Onda()
        self.onda.movida.connect(self._movida)
        t.caja.addWidget(self.onda, 1)
        f = QHBoxLayout()
        self.b_grabar = boton(tr("●  Grabar"), "rojo", self.grabar)
        self.b_oir = boton(tr("▶  Escuchar"), "verde", self.oir)
        self.b_borrar = boton(tr("Borrar locución"), "", self._borrar)
        self.b_ant = boton("◀", "", lambda: self._ir(-1))
        self.b_sig = boton(tr("Siguiente  ▶"), "", lambda: self._ir(1))
        for b in (self.b_grabar, self.b_oir):
            b.setMinimumHeight(44)
            b.setMinimumWidth(140)
        for b in (self.b_grabar, self.b_oir, self.b_borrar):
            f.addWidget(b)
        f.addStretch(1)
        f.addWidget(self.b_ant)
        f.addWidget(self.b_sig)
        t.caja.addLayout(f)
        ay = QLabel(tr("Espacio: grabar y parar   ·   P: escuchar   ·   ↑ ↓: cambiar de momento   ·   "
                       "Arrastra la voz (en amarillo) para moverla"))
        ay.setObjectName("ayuda")
        t.caja.addWidget(ay)
        d.addWidget(t, 1)

        t = Tarjeta(tr("Micrófono y mezcla"))
        f = QHBoxLayout()
        f.setSpacing(10)
        self.c_in, self.c_out = Desplegable(), Desplegable()
        for c, rot in ((self.c_in, tr("Micrófono")), (self.c_out, tr("Cascos"))):
            v = QVBoxLayout()
            e = QLabel(rot)
            e.setObjectName("tenue")
            c.setMinimumWidth(200)
            v.addWidget(e)
            v.addWidget(c)
            f.addLayout(v, 1)
        t.caja.addLayout(f)
        self.nivel = Nivel()
        t.caja.addWidget(self.nivel)
        f = QHBoxLayout()
        f.setSpacing(8)
        self.s_db = self._numero(f, tr("Esta voz"), -20, 20, 1.0, "dB", self._cambia_db)
        self.s_baja = self._numero(f, tr("Bajar la música"), 0, 40, 1.0, "dB", lambda v: self._mezcla("bajada_db", v))
        self.s_lufs = self._numero(f, tr("Nivel de la voz"), -30, -8, 0.5, "LUFS", lambda v: self._mezcla("voz_lufs", v))
        self.i_proc = Interruptor()
        self.i_proc.setToolTip(tr("Quita los graves de sala y comprime un poco"))
        self.i_proc.toggled.connect(lambda v: self._mezcla("procesar", bool(v)))
        f.addWidget(QLabel(tr("Limpiar la voz")))
        f.addWidget(self.i_proc)
        f.addStretch(1)
        t.caja.addLayout(f)
        d.addWidget(t)
        part.addWidget(der)
        part.setStretchFactor(1, 1)
        part.setSizes([330, 820])
        col.addWidget(part, 1)
        self.setCentralWidget(centro)
        self._tarjetas()
        for tecla, que in (("Space", self.grabar), ("P", self.oir), ("Up", lambda: self._ir(-1)),
                           ("Down", lambda: self._ir(1)), (QKeySequence.StandardKey.Save, self.guardar),
                           (QKeySequence.StandardKey.Open, self.abrir)):
            QShortcut(QKeySequence(tecla), self, activated=que)
        for b in self.findChildren(type(self.b_grabar)):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)      # que el espacio grabe, no pulse el ultimo boton
        self.lista.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    @staticmethod
    def _numero(fila, rotulo, a, b, paso, sufijo, al_cambiar) -> QDoubleSpinBox:
        fila.addWidget(QLabel(rotulo))
        w = QDoubleSpinBox()
        w.setRange(a, b)
        w.setSingleStep(paso)
        w.setDecimals(1)
        w.setSuffix(" " + sufijo)
        w.setFixedWidth(112)
        w.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        w.valueChanged.connect(lambda v: al_cambiar(float(v)))
        fila.addWidget(w)
        fila.addSpacing(8)
        return w

    def _tarjetas(self) -> None:
        for c, lista, clave in ((self.c_in, modmotor.entradas(), "micro"), (self.c_out, modmotor.dispositivos(), "cascos")):
            ops = [("", tr("Predeterminada del sistema"))]
            ops += [("%s|%s" % (x["api"], x["nombre"]), "%s  ·  %s" % (x["api"].replace("Windows ", ""), x["nombre"]))
                    for x in lista]
            c.poner_opciones(ops, self.aj.get(clave, ""))
            c.currentIndexChanged.connect(self._cambia_tarjeta)
            c.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._cambia_tarjeta()

    def _cambia_tarjeta(self, *_) -> None:
        self._parar()
        self.aj["micro"], self.aj["cascos"] = self.c_in.currentData() or "", self.c_out.currentData() or ""
        self.est.entrada = tuple((self.aj["micro"] + "|").split("|")[:2])
        self.est.salida = tuple((self.aj["cascos"] + "|").split("|")[:2])
        self.est.error = ""
        self._guardar_ajustes()

    def _guardar_ajustes(self) -> None:
        try:
            with open(self.f_ajustes, "w", encoding="utf-8") as fh:
                json.dump(self.aj, fh, ensure_ascii=False)
        except OSError:
            pass

    # ------------------------------------------------------------ lo lento, en otro hilo

    def _en_hilo(self, rotulo: str, funcion):
        """funcion(progreso, cancelada) en otro hilo, con su barra si tarda. None si falla (y se dice)."""
        if self._ocupado:
            return None
        self._ocupado = True
        caja, avance, fuera = {}, [0.0], threading.Event()

        def trabajo():
            try:
                caja["bien"] = funcion(lambda v: avance.__setitem__(0, v), fuera.is_set)
            except Exception as e:
                caja["mal"] = e
        h = threading.Thread(target=trabajo, daemon=True)
        h.start()
        barra = None
        t0 = time.monotonic()
        try:
            while h.is_alive():
                if barra is None and time.monotonic() - t0 > 0.6:
                    barra = QProgressDialog(rotulo, tr("Cancelar"), 0, 1000, self)
                    barra.setWindowTitle(TITULO)
                    barra.setWindowModality(Qt.WindowModality.WindowModal)
                    barra.setAutoClose(False)
                    barra.setAutoReset(False)
                    barra.setMinimumDuration(0)
                if barra is not None:
                    barra.setValue(int(avance[0] * 1000))
                    if barra.wasCanceled():
                        fuera.set()
                QApplication.processEvents()
                time.sleep(0.01)
        finally:
            self._ocupado = False
            if barra is not None:
                barra.close()
        if "mal" in caja:
            if not fuera.is_set():
                QMessageBox.warning(self, TITULO, str(caja["mal"]))
            return None
        return caja.get("bien")

    # ------------------------------------------------------------ ficheros

    def _seguir(self) -> bool:
        """Si hay cambios sin guardar, se pregunta. False: que no se siga."""
        if self.prog is None or not self.prog.sucio:
            return True
        B = QMessageBox.StandardButton
        r = QMessageBox.question(self, TITULO, tr("Hay locuciones sin guardar. ¿Guardarlas?"), B.Save | B.Discard | B.Cancel)
        if r == B.Save:
            return self.guardar()
        return r == B.Discard

    def abrir(self) -> None:
        if self._ocupado or not self._seguir():
            return
        f, _ = QFileDialog.getOpenFileName(
            self, tr("Abrir un programa o un audio"), self.aj.get("carpeta", ""),
            tr("Programas de GIMEL y audios (%s)") % " ".join("*" + e for e in (".gpa",) + rutas.EXT_AUDIO[:-1]))
        if f:
            self.abrir_ruta(f)

    def abrir_ruta(self, f: str) -> None:
        self._parar()
        if rutas.es_programa(f):
            p = self._en_hilo(tr("Abriendo…"), lambda pr, c: Programa.abrir(self.ffmpeg, f))
        else:
            p = self._en_hilo(tr("Abriendo…"), lambda pr, c: Programa.de_audio(self.ffmpeg, f))
        if p is None:
            return
        self.aj["carpeta"] = os.path.dirname(os.path.abspath(f))
        self._guardar_ajustes()
        self.prog = p
        self._libre = 0.0
        self.tira.prog, self.tira.picos, self.tira.t = p, None, None
        audio = p._audio

        def mirar():                                      # el dibujo del programa entero, sin esperar a el
            try:
                x = decodificar_grueso(self.ffmpeg, audio)
            except Exception:
                return
            if self.prog is p:
                self.tira.picos = x
        threading.Thread(target=mirar, daemon=True).start()
        self._cargar()

    def guardar(self) -> bool:
        if self.prog is None or self._ocupado:
            return False
        self._parar()
        if not self.prog.ruta:
            return self.guardar_como()
        return self._guardar_en(self.prog.ruta)

    def guardar_como(self) -> bool:
        if self.prog is None or self._ocupado:
            return False
        self._parar()
        donde = self.prog.ruta or os.path.join(self.aj.get("carpeta", ""), nombre_fichero(self.prog.d["nombre"]) + ".gpa")
        f, _ = QFileDialog.getSaveFileName(self, tr("Guardar el programa"), donde, tr("Programa de GIMEL (*.gpa)"))
        return bool(f) and self._guardar_en(f)

    def _guardar_en(self, ruta: str) -> bool:
        p = self.prog
        r = self._en_hilo(tr("Mezclando las locuciones y guardando…"),
                          lambda pr, c: (p.guardar(ruta, progreso=pr, cancelar=c), True)[1])
        self._titulo()
        return bool(r)

    def exportar(self) -> None:
        if self.prog is None or self._ocupado:
            return
        self._parar()
        f, filtro = QFileDialog.getSaveFileName(
            self, tr("Exportar el programa con sus locuciones"),
            os.path.join(self.aj.get("carpeta", ""), nombre_fichero(self.prog.d["nombre"])), "MP3 (*.mp3);;WAV (*.wav);;FLAC (*.flac)")
        if not f:
            return
        ext = os.path.splitext(f)[1].lower()
        if ext not in (".mp3", ".wav", ".flac"):
            ext = ".wav" if "wav" in filtro else ".flac" if "flac" in filtro else ".mp3"
            f += ext
        p = self.prog
        if self._en_hilo(tr("Exportando…"), lambda pr, c: (p.exportar(f, ext[1:], 320, pr, c), True)[1]):
            QMessageBox.information(self, TITULO, tr("Exportado a %s") % os.path.normpath(f))

    def closeEvent(self, e):
        if self._ocupado or not self._seguir():
            e.ignore()
            return
        self.est.parar()
        e.accept()

    # ------------------------------------------------------------ momentos

    def _titulo(self) -> None:
        p = self.prog
        self.setWindowTitle(TITULO + " " + __version__ + (("  —  %s%s" % (p.d["nombre"], " *" if p.sucio else "")) if p else ""))
        if p:
            self.l_nombre.setText("%s   ·   %s   ·   %s" % (p.d["nombre"], mmss(p.dur), tr("%d de %d grabadas") % (
                p.grabadas(), len(p.momentos))))
        for b in (self.b_guardar, self.b_como, self.b_exportar, self.b_desde, self.b_nuevo):
            b.setEnabled(p is not None)
        self.l_libre.setText(tr("En %s") % reloj(self._libre) if p else "")

    def _cargar(self, sel: str = "") -> None:
        """La lista de momentos, y elegido el que se diga (o el primero sin grabar)."""
        p = self.prog
        self.lista.blockSignals(True)
        self.lista.clear()
        fila = 0
        if p is not None:
            pend = next((m["id"] for m in p.momentos if not m.get("voz")), p.momentos[0]["id"] if p.momentos else "")
            for i, m in enumerate(p.momentos):
                it = QListWidgetItem("%s  %s   (%s)\n%s → %s" % ("✔" if m.get("voz") else "○", reloj(m["t"]), mmss(m["dur"]),
                                                              m["antes"] or "…", m["despues"] or "…"))
                if m.get("voz"):
                    it.setForeground(QColor("#7ee2a3"))
                self.lista.addItem(it)
                if m["id"] == (sel or pend):
                    fila = i
            for w, k in ((self.s_baja, "bajada_db"), (self.s_lufs, "voz_lufs")):
                w.blockSignals(True)
                w.setValue(p.d["mezcla"][k])
                w.blockSignals(False)
            self.i_proc.blockSignals(True)
            self.i_proc.setChecked(bool(p.d["mezcla"]["procesar"]))
            self.i_proc.blockSignals(False)
        self.lista.blockSignals(False)
        if self.lista.count():
            self.lista.setCurrentRow(fila)
        self._elegir(fila if self.lista.count() else -1)

    def _mom(self):
        return next((m for m in self.prog.momentos if m["id"] == self._sel), None) if self.prog else None

    def _elegir(self, fila: int) -> None:
        self._parar()
        p = self.prog
        m = p.momentos[fila] if p is not None and 0 <= fila < len(p.momentos) else None
        self._sel = m["id"] if m else None
        self.tira.sel = self._sel
        self.tira.update()
        self._pintar()
        if m:
            self._libre = m["t"]
        self._titulo()

    def _ventana(self, m):
        ini = max(0.0, m["t"] - ANTES)
        v = m.get("voz")
        fin = m["t"] + m["dur"] + max(m.get("intro") or 0.0, 0.0) + DESPUES / 2
        if v:
            ini = min(ini, max(0.0, m["t"] + v["ofs"] - 2))
            fin = max(fin, m["t"] + v["ofs"] + v["dur"] + 4)
        return ini, min(self.prog.dur, fin) - ini

    def _pintar(self) -> None:
        m = self._mom()
        for b in (self.b_grabar, self.b_oir, self.b_quitar, self.b_ant, self.b_sig):
            b.setEnabled(m is not None)
        self.b_borrar.setEnabled(bool(m and m.get("voz")))
        self.s_db.setEnabled(bool(m and m.get("voz")))
        self.l_cuenta.setText("")
        if m is None:
            self.l_entre.setText(tr("Este audio no tiene momentos para hablar. Pulsa en la tira de arriba y añade uno.")
                                 if self.prog else "")
            self.onda.poner(0, 1, None, None, None)
            return
        self.l_entre.setText("%s   →   %s   →   %s" % (m["antes"] or "…", m["titulo"], m["despues"] or "…"))
        self.s_db.blockSignals(True)
        self.s_db.setValue(m["voz"]["db"] if m.get("voz") else 0.0)
        self.s_db.blockSignals(False)
        ini, dur = self._ventana(m)
        try:
            base = self.prog.base_de(ini, dur)
        except ErrorPrograma:
            base = None
        self.onda.cabezal = None
        self.onda.poner(ini, dur, base, m, self.prog.voces.get(m["id"]))

    def _ir(self, d: int) -> None:
        n = self.lista.currentRow() + d
        if 0 <= n < self.lista.count() and self.modo != "grabar":
            self.lista.setCurrentRow(n)

    def _pulsada(self, t: float) -> None:
        cerca = next((i for i, m in enumerate(self.prog.momentos)
                      if abs(m["t"] - t) < max(m["dur"], self.prog.dur / 250.0)), None)
        if cerca is not None and self.modo != "grabar":
            self.lista.setCurrentRow(cerca)
        self._libre = t
        self.tira.t = t
        self.tira.update()
        self._titulo()

    def _anadir(self) -> None:
        if self.prog is not None and self.modo != "grabar":
            self._cargar(self.prog.poner_momento(self._libre)["id"])

    def _quitar_momento(self) -> None:
        m = self._mom()
        if m is None or self.modo == "grabar":
            return
        if m.get("voz") and QMessageBox.question(self, TITULO, tr("¿Quitar este momento y su locución?")) \
                != QMessageBox.StandardButton.Yes:
            return
        self._parar()
        self.prog.quitar_momento(m["id"])
        self._cargar()

    # ------------------------------------------------------------ grabar y escuchar

    def grabar(self) -> None:
        if self.modo == "grabar":
            self._parar()
            return
        m = self._mom()
        if m is None or self._ocupado:
            return
        self._parar()
        p = self.prog
        t0 = max(0.0, m["t"] - ANTES)
        x = self._en_hilo(tr("Preparando…"), lambda pr, c: p.base_de(t0, min(p.dur - t0, ANTES + m["dur"] + 180.0)))
        if x is None:
            return
        # por los cascos, la musica ya baja en el momento de hablar, como va a sonar
        k = int((m["t"] - t0) * FS)
        r = int(0.35 * FS)
        g = 10.0 ** (-abs(p.d["mezcla"]["bajada_db"]) / 20.0)
        env = np.interp(np.arange(len(x)), (k - r, k), (1.0, g)).astype(np.float32)
        try:
            self.est.grabar(x * env[:, None])
        except Exception as e:
            QMessageBox.warning(self, TITULO, tr("No se puede grabar: %s") % e)
            return
        self._t0, self.modo = t0, "grabar"
        self._botones()

    def oir(self) -> None:
        if self.modo == "oir":
            self._parar()
            return
        m = self._mom()
        if m is None or self._ocupado or self.modo:
            return
        ini, dur = self._ventana(m)
        self._sonar(ini, dur)

    def _oir_desde(self, t: float) -> None:
        if self.prog is not None and not self.modo and not self._ocupado:
            self._sonar(t, min(300.0, self.prog.dur - t))

    def _sonar(self, ini: float, dur: float) -> None:
        p = self.prog
        x = self._en_hilo(tr("Preparando…"), lambda pr, c: p.mezcla_de(ini, dur))
        if x is None:
            return
        try:
            self.est.sonar(x)
        except Exception as e:
            QMessageBox.warning(self, TITULO, tr("No se puede escuchar: %s") % e)
            return
        self._t0, self.modo = ini, "oir"
        self._botones()

    def _parar(self) -> None:
        modo, self.modo = self.modo, ""
        r = self.est.parar()
        if modo == "grabar":
            m = self._mom()
            voz, quitado = modestudio.recortar(r[0]) if r is not None else (None, 0.0)
            if voz is None:
                QMessageBox.information(self, TITULO, tr("No se ha oído nada por el micrófono. Comprueba que es el que está elegido."))
            elif m is not None:
                self.prog.poner_voz(m["id"], voz, self._t0 + r[1] + quitado - m["t"])
                self._cargar(m["id"])
        if modo:
            self.onda.cabezal = None
            self.onda.update()
            self.tira.t = None
            self.tira.update()
            self.l_cuenta.setText("")
            self._botones()

    def _botones(self) -> None:
        graba, oye = self.modo == "grabar", self.modo == "oir"
        self.b_grabar.setText(tr("■  Parar") if graba else tr("●  Grabar"))
        self.b_oir.setText(tr("■  Parar") if oye else tr("▶  Escuchar"))
        self.b_oir.setEnabled(not graba and self._mom() is not None)
        self.b_grabar.setEnabled(not oye and self._mom() is not None)
        self.lista.setEnabled(not graba)
        reestilar(self.b_grabar)

    def _borrar(self) -> None:
        m = self._mom()
        if m is not None and m.get("voz") and not self.modo:
            self.prog.quitar_voz(m["id"])
            self._cargar(m["id"])

    def _movida(self, ofs: float) -> None:
        m = self._mom()
        if m is not None and m.get("voz"):
            m["voz"]["ofs"] = float(ofs)
            self.prog.sucio = True
            self._titulo()

    def _cambia_db(self, v: float) -> None:
        m = self._mom()
        if m is not None and m.get("voz"):
            m["voz"]["db"] = v
            self.prog.sucio = True
            self._titulo()

    def _mezcla(self, clave: str, v) -> None:
        if self.prog is not None:
            self.prog.d["mezcla"][clave] = v
            self.prog.sucio = True
            self._titulo()

    def _tic(self) -> None:
        self.nivel.poner(self.est.nivel())
        if not self.modo:
            if self.prog is not None and not self._ocupado and not self.est.error:
                self.est.escuchar_micro()                 # el vumetro se mueve antes de grabar
            if self.tira.picos is not None:
                self.tira.update()
            return
        t = self._t0 + self.est.posicion()
        self.tira.t = t
        self.tira.update()
        self.onda.cabezal = t
        self.onda.update()
        m = self._mom()
        if self.modo == "grabar" and m is not None:
            fin = m["t"] + m["dur"]
            intro = m.get("intro") or 0.0
            if t < m["t"]:
                texto, color = tr("Hablas en %s") % ("%.0f" % np.ceil(m["t"] - t)), "#fbbf24"
            elif t < fin:
                texto, color = tr("HABLA   %s") % mmss(fin - t), estilo.ROJO
            elif t < fin + intro:
                texto, color = tr("Entra la voz en %s") % mmss(fin + intro - t), "#7ee2a3"
            else:
                texto, color = tr("Pisando la canción: +%s") % mmss(t - fin - intro), "#f87171"
            self.l_cuenta.setText(texto)
            self.l_cuenta.setStyleSheet("color: %s;" % color)
        if not self.est.sonando():
            self._parar()


def decodificar_grueso(ffmpeg: str, entrada: str) -> np.ndarray:
    """Los picos de un audio entero, a 50 por segundo, para dibujarlo."""
    import subprocess
    p = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", entrada, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "pipe:1"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=rutas.SIN_VENTANA | rutas.PRIORIDAD_BAJA)
    res = []
    while True:
        b = p.stdout.read(160 * 2 * 500)
        if len(b) < 320:
            break
        x = np.abs(np.frombuffer(b, dtype="<i2", count=len(b) // 320 * 160).astype(np.float32)) / 32768.0
        res.append(x.reshape(-1, 160).max(axis=1))
    p.stdout.close()
    p.wait()
    return np.concatenate(res) if res else np.zeros(0)


def lanzar(ruta: str = "", datos: str = "") -> int:
    from .. import config as modconfig
    from .. import idioma
    from .ventana import crear_app
    datos = datos or rutas.carpeta_datos()
    idioma.poner(modconfig.cargar(os.path.join(datos, "config.json")).idioma)
    app = crear_app(os.path.join(datos, "locuciones"), "gimel.locuciones")
    ffmpeg = rutas.buscar_ffmpeg()
    if not ffmpeg:
        QMessageBox.critical(None, TITULO, tr("No se encuentra ffmpeg."))
        return 1
    v = Locuciones(ffmpeg, datos)
    v.show()
    if ruta:
        QTimer.singleShot(200, lambda: v.abrir_ruta(ruta))
    return app.exec()
