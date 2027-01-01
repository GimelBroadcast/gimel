# -*- coding: utf-8 -*-
"""
Pregrabar: lo que saldria al aire en unas horas, a un fichero.

Se emite de mentira: el mismo planificador, el mismo emisor y el mismo motor
que en antena, pero con el motor simulado (sin tarjeta y a toda velocidad) y
con copias de la configuracion y de la rotacion, asi que ni se oye ni gasta
canciones de la emisora. Sale a:

    uno         un solo fichero MP3, WAV o FLAC
    horas       un fichero por hora
    programa    un .gpa: el audio, lo que suena y los sitios para hablar, listo
                para grabarle locuciones y emitirlo (gimel/programa.py)

Mientras se emite de verdad no puede estorbar: el hilo de audio es Python y
otro hilo calculando a tope le quitaria tiempo. Por eso desde la ventana y el
panel web esto corre en OTRO PROCESO con prioridad baja (`Trabajo`), que va
contando por donde va en un pequeno JSON.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, fields
from datetime import datetime


from . import config as modconfig
from . import rutas
from .biblioteca import Biblioteca
from .emisor import Emisor
from .idioma import tr
from .marcas import Marcas
from .motor import Motor
from .planificador import AnclaCruce, Tramo
from .programa import Codificador, ErrorPrograma, Programa, nombre_de, nombre_fichero
from .rotacion import Rotacion

FORMATOS = ("mp3", "wav", "flac")
FUNDIDO_FINAL = 3.0


@dataclass
class Opciones:
    fecha: str = ""                  # AAAA-MM-DD ("" = hoy)
    hora: int = 0                    # la hora a la que empieza
    horas: int = 1
    modo: str = "uno"                # uno | horas | programa
    formato: str = "mp3"             # mp3 | wav | flac (programa: mp3 o flac)
    bitrate: int = 320
    salida: str = ""                 # fichero (uno, programa) o carpeta (horas)
    nombre: str = ""
    senales: bool = False
    publicidad: bool = False
    eventos: bool = True
    hablar: bool = True              # meter los jingles de hablar
    lista: bool = True               # dejar al lado un .txt con lo que suena

    @classmethod
    def de(cls, d: dict) -> "Opciones":
        o = cls()
        for f in fields(cls):
            if d.get(f.name) is not None:
                v = d[f.name]
                setattr(o, f.name, bool(v) if f.type in (bool, "bool") else int(v) if f.type in (int, "int") else str(v))
        o.revisar()
        return o

    def revisar(self) -> None:
        self.inicio()
        if not self.salida.strip():
            raise ErrorPrograma(tr("Falta decir dónde se guarda."))
        if not 1 <= self.horas <= 24:
            raise ErrorPrograma(tr("Se pueden pregrabar de 1 a 24 horas de una vez."))
        if self.modo not in ("uno", "horas", "programa") or self.formato not in FORMATOS:
            raise ErrorPrograma(tr("orden ilegible"))
        self.bitrate = min(320, max(64, self.bitrate))
        self.salida = os.path.abspath(self.salida.strip())
        if self.modo == "programa" and self.formato == "wav":
            self.formato = "flac"
        ext = ".gpa" if self.modo == "programa" else "." + self.formato
        if self.modo != "horas" and not self.salida.lower().endswith(ext):
            base, e = os.path.splitext(self.salida)
            self.salida = (base if e.lower() in (".mp3", ".wav", ".flac", ".gpa") else self.salida) + ext

    def inicio(self) -> float:
        """La hora de reloj (epoch) de la primera en punto."""
        try:
            d = datetime.strptime(self.fecha, "%Y-%m-%d") if self.fecha else datetime.now()
            if not 0 <= self.hora <= 23:
                raise ValueError
        except ValueError:
            raise ErrorPrograma(tr("Fechas ilegibles."))
        return d.replace(hour=self.hora, minute=0, second=0, microsecond=0).timestamp()


class _EmisorRender(Emisor):
    """El emisor de siempre, entre dos horas en punto y sin nada que avise a nadie."""

    def __init__(self, cfg, bib, rot, motor, ffmpeg, soxr, h0: float, h1: float):
        super().__init__(cfg, bib, rot, motor, ffmpeg, soxr)
        self.h0, self.h1 = h0, h1
        self.historial = deque()
        self.plan.pregrabando = True
        self.cortes = []                  # a que hora de reloj empieza cada hora

    def _mirar_biblioteca(self) -> None:
        pass

    def _vigilar_flotantes(self) -> None:
        pass

    def _seguir_programa(self) -> None:
        pass

    def _rematar(self, plan) -> None:
        """En la ultima hora no hay una siguiente con la que cruzar: la musica se va apagando y acaba en punto."""
        b = plan.bloques[-1] if plan.bloques else None
        if plan.h1 >= self.h1 - 1.0 and isinstance(b, Tramo):
            b.fin, b.fin_tipo = plan.h1, "fundido"

    def _asegurar_planes(self) -> None:
        if not self.planes:
            p = self.plan.planificar_hora(self.h0, pase=self._pase(), llenar=False)
            self.planes, self.ib = [p], 0
            self._rematar(p)
            self._replantear()
            self._avisos_plan(p)
            self.cortes.append(p.bloques[0].t if p.bloques else self.h0)
        elif len(self.planes) < 2 and self.planes[0].h1 < self.h1 - 1.0 \
                and self.motor.ahora() >= self.planes[0].h1 - 300.0:
            self._planificar_siguiente()
            self._rematar(self.planes[1])
            self._replantear()
            self.cortes.append(self.planes[1].bloques[0].t if self.planes[1].bloques else self.planes[1].h0)


class Render:
    def __init__(self, ffmpeg: str, datos: str, cfg=None):
        self.ffmpeg = ffmpeg
        self.datos = datos
        self.cfg = (cfg or modconfig.cargar(os.path.join(datos, "config.json"))).copia()
        self.avisos = []
        self.ficheros = []

    def hacer(self, o: Opciones, progreso=None, cancelar=None, bib=None) -> list:
        """Renderiza y devuelve los ficheros hechos. progreso(fase, fraccion, texto)."""
        dice = progreso or (lambda *a: None)
        cfg = self.cfg
        cfg.senales.activas = cfg.senales.activas and o.senales
        if not o.publicidad:
            cfg.publicidad = []
        if not o.eventos:
            cfg.eventos = []
        for f in cfg.franjas + [cfg.general]:
            if not o.hablar:
                f.hablar_origen = ""
            if f.orden == "programa":                     # de un pregrabado no se saca otro: su hora, con musica
                f.canciones, f.orden = "", "aleatorio"
        h0 = o.inicio()
        h1 = h0 + 3600.0 * o.horas

        propia = bib is None
        if propia:
            bib = Biblioteca(self.datos, self.ffmpeg)
        codificadores = []
        tmp = ""
        try:
            self._analizar(bib, cfg, dice, cancelar)
            rot = Rotacion(os.path.join(self.datos, "rotacion.json"))
            rot.e = copy.deepcopy(rot.e)
            rot.e.pop("#eventos", None)
            rot.e.pop("#programa", None)
            rot.guardar = lambda: None                    # la de la emisora no se toca
            motor = Motor(48000, simulado=True, t0=h0 - 4096 * Motor.B / 48000.0)
            motor.volumen = 1.0
            e = _EmisorRender(cfg, bib, rot, motor, self.ffmpeg, rutas.ffmpeg_tiene_soxr(self.ffmpeg), h0, h1)
            e._iniciar()
            e._asegurar_planes()
            if not any(b.canciones if isinstance(b, Tramo) else b.piezas
                       for b in e.planes[0].bloques if not isinstance(b, AnclaCruce)):
                raise ErrorPrograma(tr("No hay nada que pregrabar: esa hora no tiene canciones."))

            fs, B = motor.fs, motor.B
            f_ini = [motor.frame_de(e.cortes[0])]         # donde empieza cada fichero
            f_fin = motor.frame_de(h1)
            dia = datetime.fromtimestamp(h0)
            nombre = o.nombre.strip() or cfg.emisora
            if o.modo == "programa":
                tmp = tempfile.mkdtemp(prefix="gimel-render-")
                destino = [os.path.join(tmp, "base." + o.formato)]
            elif o.modo == "uno":
                destino = [o.salida]
            else:
                destino = [os.path.join(o.salida, "%s %s %02dh.%s" % (
                    nombre_fichero(nombre), datetime.fromtimestamp(h0 + 3600 * k + 1).strftime("%Y-%m-%d"),
                    datetime.fromtimestamp(h0 + 3600 * k + 1).hour, o.formato)) for k in range(o.horas)]

            cod = Codificador(self.ffmpeg, destino[0], o.formato, o.bitrate, nombre)
            codificadores.append(cod)
            hecho = []

            def toma(sal):
                # lo que sale ahora es la mezcla de hace un bloque (el limitador mira por delante)
                nonlocal cod
                a = motor.m - 2 * B
                x = sal
                if a + B <= f_ini[0] or a >= f_fin:
                    return
                if a < f_ini[0]:
                    x = x[f_ini[0] - a:]
                    a = f_ini[0]
                if a + len(x) > f_fin:
                    x = x[:f_fin - a]
                while o.modo == "horas" and len(hecho) + 1 < len(destino) and len(e.cortes) > len(hecho) + 1:
                    c = motor.frame_de(e.cortes[len(hecho) + 1])
                    if c >= a + len(x):
                        break
                    k = max(0, c - a)
                    cod.poner(x[:k])
                    hecho.append(cod)
                    cod = Codificador(self.ffmpeg, destino[len(hecho)], o.formato, o.bitrate, nombre)
                    codificadores.append(cod)
                    x, a = x[k:], a + k
                cod.poner(x)

            motor.toma = toma
            # el relleno de antes de la hora no suena: se pasa de largo hasta poco antes de lo primero
            motor.m = max(0, (f_ini[0] - 5 * fs) // B * B)
            callado = False
            t_dicho = 0.0
            total = float(f_fin - f_ini[0])
            while motor.m < f_fin + 2 * B:
                if cancelar is not None and cancelar():
                    raise ErrorPrograma(tr("Cancelado."))
                e.paso()
                if not callado and f_fin - motor.m < int((FUNDIDO_FINAL + 1.0) * fs):
                    callado = True
                    cfg_f = e.cfg.senales.fundido
                    e.cfg.senales.fundido = FUNDIDO_FINAL
                    e._callar(f_fin)
                    e.cfg.senales.fundido = cfg_f
                motor.avanzar(4)
                if time.monotonic() - t_dicho > 0.3:
                    t_dicho = time.monotonic()
                    pos = max(0.0, (motor.m - f_ini[0]) / total)
                    dice("render", min(1.0, pos), datetime.fromtimestamp(motor.ahora()).strftime("%H:%M:%S"))
            for it in list(e.items.values()):             # lo que quede abierto
                if it.fuente is not None:
                    it.fuente.cerrar()
            for p in e.planes:
                e._soltar_plan(p)
            for c in codificadores:
                c.acabar()
            self.avisos = [x for _, x in e.avisos]
            elementos = self._elementos(e, motor.wall_de(f_ini[0]))
            if o.modo == "programa":
                dice("guardar", 1.0, "")
                momentos = self._momentos(elementos)
                for el in elementos:
                    el.pop("hablar", None)
                p = Programa.de_audio(self.ffmpeg, destino[0], "%s %s" % (nombre, dia.strftime("%d/%m/%Y %H:%M")),
                                      cfg.emisora, elementos, momentos, total / fs)
                p.guardar(o.salida, o.formato, o.bitrate)
                self.ficheros = [p.ruta]
            else:
                self.ficheros = destino
                if o.lista:
                    self._escribir_lista(elementos, e.cortes, h0, destino, o.modo)
            return self.ficheros
        except BaseException:
            for c in codificadores:
                c.cancelar()
            raise
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
            if propia:
                bib.cerrar()

    def _analizar(self, bib, cfg, dice, cancelar) -> None:
        """Con la biblioteca a medio analizar saldria otra hora: se espera a que este entera."""
        origenes = modconfig.origenes(cfg)
        for x in origenes:
            bib.listar(x, esperar=60.0)
        for x in origenes:
            for r in bib.listar(x) or []:
                bib.pista(r, urgente=True)
        total = max(1, bib.pendientes())
        while bib.pendientes():
            if cancelar is not None and cancelar():
                raise ErrorPrograma(tr("Cancelado."))
            quedan = bib.pendientes()
            total = max(total, quedan)
            dice("analizar", 1.0 - quedan / total, str(quedan))
            time.sleep(0.2)

    @staticmethod
    def _elementos(e, t0: float) -> list:
        res = []
        for it in e.historial:
            if not hasattr(it, "pista"):
                continue                                  # un bloque de publicidad: sus piezas ya estan
            dur = it.pista.largo if it.tipo == "jingle" else it.dur
            res.append({"t": round(max(0.0, it.t_ini - t0), 3), "tipo": it.tipo,
                        "titulo": it.pista.titulo or os.path.splitext(os.path.basename(it.pista.ruta))[0],
                        "artista": it.pista.artista, "dur": round(dur, 3), "ruta": it.pista.ruta,
                        "hablar": it.hablar})
        return sorted(res, key=lambda x: x["t"])

    def _momentos(self, elementos: list) -> list:
        """
        Los sitios para hablar: los jingles de hablar o, si la programacion no
        tiene, todos los jingles que van entre canciones.
        """
        marcas = Marcas(os.path.join(self.datos, "marcas.json"))
        sitios = [x for x in elementos if x["hablar"]] or [x for x in elementos if x["tipo"] == "jingle"]
        canciones = [x for x in elementos if x["tipo"] == "cancion"]
        res = []
        for i, x in enumerate(sitios):
            antes = next((c for c in reversed(canciones) if c["t"] <= x["t"]), None)
            despues = next((c for c in canciones if c["t"] > x["t"]), None)
            res.append({"id": "%03d" % (i + 1), "t": x["t"], "dur": x["dur"], "titulo": x["titulo"],
                        "antes": nombre_de(antes), "despues": nombre_de(despues),
                        "intro": marcas.intro(despues["ruta"]) if despues else 0.0, "voz": None})
        return res

    @staticmethod
    def _escribir_lista(elementos: list, cortes: list, h0: float, destino: list, modo: str) -> None:
        """Lo que suena, con su minuto, en un .txt junto a cada fichero."""
        base = cortes[0]
        for k, f in enumerate(destino):
            a = cortes[k] - base if modo == "horas" else 0.0
            b = cortes[k + 1] - base if modo == "horas" and k + 1 < len(cortes) else float("inf")
            with open(os.path.splitext(f)[0] + ".txt", "w", encoding="utf-8-sig") as fh:
                for x in elementos:
                    if a <= x["t"] < b:
                        s = int(x["t"] - a)
                        fh.write("%d:%02d:%02d\t%s\n" % (s // 3600, s // 60 % 60, s % 60, nombre_de(x)))


# ---------------------------------------------------------------- en otro proceso

def _escribir(ruta: str, d: dict) -> None:
    tmp = ruta + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False)
        os.replace(tmp, ruta)
    except OSError:
        pass                                              # lo esta leyendo la ventana: la proxima vez


class Trabajo:
    """Un pregrabado en marcha, visto desde la ventana o el panel web."""

    def __init__(self, nucleo, o: Opciones):
        self.o = o
        self.carpeta = tempfile.mkdtemp(prefix="gimel-trabajo-")
        self.f_estado = os.path.join(self.carpeta, "estado.json")
        self.f_parar = os.path.join(self.carpeta, "parar")
        orden = os.path.join(self.carpeta, "orden.json")
        modconfig.guardar(nucleo.cfg, os.path.join(self.carpeta, "config.json"))
        _escribir(orden, {"opciones": o.__dict__, "datos": nucleo.datos, "config": os.path.join(self.carpeta, "config.json"),
                          "estado": self.f_estado, "parar": self.f_parar})
        programa = [sys.executable] if getattr(sys, "frozen", False) else \
            [sys.executable, os.path.join(rutas.raiz(), "main.py")]
        self.p = subprocess.Popen(programa + ["--trabajo", orden], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=rutas.SIN_VENTANA | rutas.PRIORIDAD_BAJA)
        self._d = {"fase": "empezar", "parte": 0.0, "texto": ""}

    def vivo(self) -> bool:
        return self.p.poll() is None

    def cancelar(self) -> None:
        if self.vivo():
            try:
                open(self.f_parar, "w").close()
            except OSError:
                self.p.kill()

    def estado(self) -> dict:
        """{fase: empezar|analizar|render|guardar|bien|mal, parte: 0..1, texto, ficheros, avisos}"""
        vivo = self.vivo()
        if self.carpeta:
            try:
                with open(self.f_estado, "r", encoding="utf-8") as fh:
                    self._d = json.load(fh)
            except (OSError, ValueError):
                pass
            if not vivo:
                if self._d.get("fase") not in ("bien", "mal"):
                    self._d = {"fase": "mal", "parte": 0.0, "texto": tr("El pregrabado se ha cerrado sin acabar.")}
                shutil.rmtree(self.carpeta, ignore_errors=True)
                self.carpeta = ""
        return dict(self._d)


def desde_ordenes(a) -> int:
    """main.py --pregrabar ... y main.py --trabajo (lo que lanza Trabajo). 0 bien, 1 error."""
    from . import idioma
    ffmpeg = rutas.buscar_ffmpeg()
    estado = parar = ""
    try:
        if a.trabajo:
            with open(a.trabajo, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            estado, parar = d["estado"], d["parar"]
            datos, cfg = d["datos"], modconfig.cargar(d["config"])
            idioma.poner(cfg.idioma)
            o = Opciones.de(d["opciones"])
        else:
            datos = a.datos or rutas.carpeta_datos()
            cfg = modconfig.cargar(os.path.join(datos, "config.json"))
            ext = os.path.splitext(a.pregrabar)[1].lower().lstrip(".")
            o = Opciones.de({"fecha": a.fecha, "hora": a.desde_las, "horas": a.horas, "salida": a.pregrabar,
                             "modo": "programa" if ext == "gpa" else "horas" if a.por_horas else "uno",
                             "formato": ext if ext in FORMATOS else "mp3", "senales": a.con_senales,
                             "publicidad": a.con_publicidad, "eventos": not a.sin_eventos})
        if not ffmpeg:
            raise ErrorPrograma(tr("No se encuentra ffmpeg."))

        def progreso(fase, parte, texto):
            if estado:
                _escribir(estado, {"fase": fase, "parte": parte, "texto": texto})
            elif sys.stdout is not None:
                print("\r%-9s %5.1f %%  %s      " % (fase, parte * 100, texto), end="", flush=True)

        r = Render(ffmpeg, datos, cfg)
        ficheros = r.hacer(o, progreso, (lambda: os.path.exists(parar)) if parar else None)
        if estado:
            _escribir(estado, {"fase": "bien", "parte": 1.0, "texto": "", "ficheros": ficheros, "avisos": r.avisos})
        elif sys.stdout is not None:
            print("\n" + "\n".join(ficheros + r.avisos))
        return 0
    except Exception as e:
        if estado:
            _escribir(estado, {"fase": "mal", "parte": 0.0, "texto": str(e) or e.__class__.__name__})
        elif sys.stdout is not None:
            print("\nERROR: %s" % e)
        return 1
