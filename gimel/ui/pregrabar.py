# -*- coding: utf-8 -*-
"""Archivo > Pregrabar horas: que horas, como y adonde, y la barra mientras se hace (gimel/render.py)."""

import os
import subprocess
import sys

from PyQt6.QtCore import QDate, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QComboBox, QDateEdit, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QProgressBar, QSpinBox, QVBoxLayout, QWidget)

from .. import NOMBRE, rutas
from ..idioma import tr
from ..programa import nombre_fichero
from .paginas import boton
from .widgets import Interruptor

FASES = {"empezar": "Preparando…", "analizar": "Analizando la biblioteca…", "render": "Pregrabando…",
         "guardar": "Guardando el programa…"}


def abrir_locuciones(ruta: str = "") -> None:
    """Lanza GIMEL Locuciones, que es otro programa."""
    if getattr(sys, "frozen", False):
        orden = [os.path.join(rutas.raiz(), "GIMEL Locuciones.exe")]
    else:
        orden = [sys.executable, os.path.join(rutas.raiz(), "locuciones.py")]
    subprocess.Popen(orden + ([ruta] if ruta else []), cwd=rutas.raiz())


class DialogoPregrabar(QDialog):
    def __init__(self, nucleo, padre=None):
        super().__init__(padre)
        self.nucleo = nucleo
        self.setWindowTitle(tr("Pregrabar horas a un fichero"))
        self.setMinimumWidth(660)
        col = QVBoxLayout(self)
        col.setContentsMargins(22, 18, 22, 18)
        col.setSpacing(12)
        nota = QLabel(tr("Hace en unos minutos lo que saldría al aire en esas horas, con la programación guardada: "
                         "canciones, jingles y eventos. No se oye, no afecta a la emisión ni gasta su rotación."))
        nota.setObjectName("ayuda")
        nota.setWordWrap(True)
        col.addWidget(nota)
        self.campos = QWidget()
        f = QFormLayout(self.campos)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(10)
        self.modo = QComboBox()
        for v, t in (("programa", tr("Un programa .gpa, para grabarle locuciones y emitirlo")),
                     ("uno", tr("Un solo fichero de audio")), ("horas", tr("Un fichero de audio por hora"))):
            self.modo.addItem(t, v)
        self.formato = QComboBox()
        self.nombre = QLineEdit(nucleo.cfg.emisora)
        self.fecha = QDateEdit(QDate.currentDate())
        self.fecha.setCalendarPopup(True)
        self.fecha.setDisplayFormat("dd/MM/yyyy")
        self.hora = QComboBox()
        for h in range(24):
            self.hora.addItem("%02d:00" % h, h)
        self.hora.setCurrentIndex(20)
        self.horas = QSpinBox()
        self.horas.setRange(1, 24)
        self.horas.setSuffix(" h")
        fila = QWidget()
        x = QHBoxLayout(fila)
        x.setContentsMargins(0, 0, 0, 0)
        for w in (self.fecha, QLabel(tr("desde las")), self.hora, QLabel(tr("durante")), self.horas):
            x.addWidget(w)
        x.addStretch(1)
        f.addRow(tr("Qué se hace"), self.modo)
        f.addRow(tr("Nombre"), self.nombre)
        f.addRow(tr("Programación de"), fila)
        f.addRow(tr("Formato"), self.formato)
        self.senales, self.publicidad, self.eventos = Interruptor(), Interruptor(), Interruptor()
        self.eventos.setChecked(True)
        fila = QWidget()
        x = QHBoxLayout(fila)
        x.setContentsMargins(0, 0, 0, 0)
        for w, t in ((self.eventos, tr("Eventos")), (self.senales, tr("Señales horarias")), (self.publicidad, tr("Publicidad"))):
            x.addWidget(w)
            x.addWidget(QLabel(t))
            x.addSpacing(12)
        x.addStretch(1)
        f.addRow(tr("Incluir"), fila)
        ay = QLabel(tr("Si lo vas a emitir con GIMEL, deja fuera las señales y la publicidad: las pone él en directo, a su hora."))
        ay.setObjectName("ayuda")
        ay.setWordWrap(True)
        f.addRow("", ay)
        col.addWidget(self.campos)
        self.fase = QLabel("")
        self.fase.setWordWrap(True)
        col.addWidget(self.fase)
        self.barra = QProgressBar()
        self.barra.setRange(0, 1000)
        self.barra.setTextVisible(False)
        self.barra.setFixedHeight(10)
        self.barra.setVisible(False)
        col.addWidget(self.barra)
        pie = QHBoxLayout()
        self.b_abrir = boton(tr("Grabar las locuciones"), "verde", lambda: abrir_locuciones(self.hechos[0]))
        self.b_carpeta = boton(tr("Abrir la carpeta"), "", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(os.path.dirname(self.hechos[0]))))
        for b in (self.b_abrir, self.b_carpeta):
            b.setVisible(False)
            pie.addWidget(b)
        pie.addStretch(1)
        self.b_hacer = boton(tr("Pregrabar…"), "acento", self._hacer)
        self.b_cerrar = boton(tr("Cerrar"), "", self._cerrar)
        pie.addWidget(self.b_hacer)
        pie.addWidget(self.b_cerrar)
        col.addLayout(pie)
        self.hechos = [""]
        self.modo.currentIndexChanged.connect(self._formatos)
        self._formatos()
        self._reloj = QTimer(self)
        self._reloj.timeout.connect(self._mirar)
        if nucleo.render is not None and nucleo.render.vivo():
            self._en_marcha(True)                         # lo habia empezado antes, o desde el panel web

    def _formatos(self) -> None:
        self.formato.clear()
        ops = [("mp3", 320, "MP3 320 kbps"), ("mp3", 192, "MP3 192 kbps"), ("mp3", 128, "MP3 128 kbps")]
        sin = [("flac", 0, tr("FLAC, sin pérdida"))]
        if self.modo.currentData() != "programa":
            sin = [("wav", 0, tr("WAV, sin comprimir"))] + sin
        for f, b, t in ops + sin:
            self.formato.addItem(t, (f, b))

    def _hacer(self) -> None:
        modo = self.modo.currentData()
        formato, bitrate = self.formato.currentData()
        nombre = self.nombre.text().strip() or NOMBRE
        d = self.fecha.date().toString("yyyy-MM-dd")
        h = self.hora.currentData()
        musica = os.path.join(os.path.expanduser("~"), "Music")
        if modo == "horas":
            salida = QFileDialog.getExistingDirectory(self, tr("Carpeta donde dejar los ficheros"), musica)
        else:
            ext = "gpa" if modo == "programa" else formato
            # la fecha va en el nombre: asi GIMEL sabe de que dia es si hay varios en la carpeta
            salida, _ = QFileDialog.getSaveFileName(
                self, tr("Guardar"), os.path.join(musica, "%s %s %02dh.%s" % (nombre_fichero(nombre), d, h, ext)),
                "%s (*.%s)" % (ext.upper(), ext))
        if not salida:
            return
        bien, mensaje = self.nucleo.pregrabar({
            "fecha": d, "hora": h, "horas": self.horas.value(), "modo": modo, "formato": formato,
            "bitrate": bitrate or 320, "salida": salida, "nombre": nombre, "senales": self.senales.isChecked(),
            "publicidad": self.publicidad.isChecked(), "eventos": self.eventos.isChecked()})
        if not bien:
            QMessageBox.warning(self, NOMBRE, mensaje)
            return
        self._en_marcha(True)

    def _en_marcha(self, si: bool) -> None:
        self.campos.setEnabled(not si)
        self.b_hacer.setEnabled(not si)
        self.b_cerrar.setText(tr("Cancelar") if si else tr("Cerrar"))
        if si:
            self.barra.setVisible(True)
            self.b_abrir.setVisible(False)
            self.b_carpeta.setVisible(False)
            self._reloj.start(250)
        else:
            self._reloj.stop()

    def _mirar(self) -> None:
        e = self.nucleo.estado_pregrabar()
        fase = e.get("fase")
        if fase in FASES:
            self.fase.setText("%s   %s" % (tr(FASES[fase]), e.get("texto", "") if fase == "render" else ""))
            self.barra.setValue(int(1000 * e.get("parte", 0.0)))
            return
        self._en_marcha(False)
        self.barra.setValue(1000 if fase == "bien" else 0)
        if fase == "bien":
            self.hechos = e.get("ficheros") or [""]
            self.fase.setText("\n".join([tr("Hecho:")] + [os.path.normpath(x) for x in self.hechos] + e.get("avisos", [])))
            self.b_carpeta.setVisible(True)
            self.b_abrir.setVisible(self.hechos[0].lower().endswith(".gpa"))
        else:
            self.fase.setText(tr("No se ha podido pregrabar: %s") % e.get("texto", ""))

    def _cerrar(self) -> None:
        if self._reloj.isActive():
            self.nucleo.cancelar_pregrabar()
        else:
            self.accept()
