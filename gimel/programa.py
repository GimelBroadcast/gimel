# -*- coding: utf-8 -*-
"""
Programas pregrabados: los ficheros .gpa (GIMEL Programa de Audio).

Un .gpa es un programa entero en un solo fichero: el audio que ha salido de
renderizar unas horas de GIMEL, lo que suena en cada momento y las locuciones
que se le han grabado encima con GIMEL Locuciones. Por fuera es un ZIP sin
comprimir:

    programa.json       la ficha: nombre, duracion, elementos, momentos y ajustes de mezcla
    audio/base.*        el programa sin voces (MP3, o FLAC si se pidio sin perdida)
    audio/mezcla.*      el programa con las voces puestas (solo si las hay): esto es lo que se emite
    voces/NNN.flac      cada locucion tal como se grabo, para poder rehacer la mezcla

Como va sin comprimir, ffmpeg lee el audio directamente de dentro del fichero
(protocolo subfile): para el resto de GIMEL un .gpa es un audio mas, y vale en
una franja, en un evento, en una lista auxiliar o en la preescucha.

    elementos   [{t, tipo, titulo, artista, dur, ruta}]           lo que suena, en orden
    momentos    [{id, t, dur, titulo, antes, despues, intro, voz}]  donde toca hablar
    voz         {fichero, dur, ofs, db} o None; ofs son los segundos desde t a los que entra
"""

import json
import os
import re
import struct
import subprocess
import tempfile
import time
import zipfile

import numpy as np

from .analisis import Pista, _lufs, _pesos_k
from .idioma import tr
from .rutas import EXT_PROGRAMA, SIN_VENTANA

FS = 48000
FICHA = "programa.json"
VERSION = 1
MEZCLA = {"bajada_db": 10.0, "entrada": 0.35, "salida": 0.8, "voz_lufs": -15.0, "procesar": True}
TECHO = 0.985


class ErrorPrograma(Exception):
    """Algo que contarle al usuario tal cual."""


# ---------------------------------------------------------------- leer

def leer_ficha(ruta: str) -> dict:
    try:
        with zipfile.ZipFile(ruta) as z:
            d = json.loads(z.read(FICHA).decode("utf-8"))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        raise ErrorPrograma(tr("No es un programa de GIMEL o está dañado: %s") % e)
    if not isinstance(d, dict) or int(d.get("version", 0)) > VERSION:
        raise ErrorPrograma(tr("Este programa es de una versión más nueva de GIMEL."))
    return d


def _trozo(ruta: str, nombre: str):
    """(primer byte, ultimo + 1) de una entrada del ZIP, que tiene que ir sin comprimir."""
    with zipfile.ZipFile(ruta) as z:
        e = z.getinfo(nombre)
        if e.compress_type != zipfile.ZIP_STORED:
            raise ErrorPrograma(tr("El audio de este programa va comprimido: no se puede emitir."))
        with open(ruta, "rb") as fh:
            fh.seek(e.header_offset)
            cab = fh.read(30)
        n, m = struct.unpack("<HH", cab[26:30])
    ini = e.header_offset + 30 + n + m
    return ini, ini + e.file_size


def entrada_ffmpeg(ruta: str, que: str = "") -> str:
    """Lo que hay que darle a ffmpeg en -i para que lea el audio de un .gpa. que: "" (lo que se emite) | base."""
    d = leer_ficha(ruta)
    nombre = d["base"] if que == "base" else (d.get("mezcla_audio") or d["base"])
    a, b = _trozo(ruta, nombre)
    return "subfile,,start,%d,end,%d,,:%s" % (a, b, os.path.abspath(ruta))


def pista_de(ruta: str) -> Pista:
    """La Pista de un .gpa: su duracion la dice la ficha, y el volumen ya va igualado de casa (no se toca)."""
    try:
        d = leer_ficha(ruta)
        entrada_ffmpeg(ruta)
        dur = float(d["dur"])
        return Pista(ruta=ruta, dur=dur, cue_in=0.0, cue_out=dur, titulo=str(d.get("nombre") or ""),
                     artista=str(d.get("emisora") or ""))
    except Exception as e:
        return Pista(ruta=ruta, error=str(e)[:300])


def elementos_de(ruta: str) -> list:
    try:
        return [e for e in leer_ficha(ruta).get("elementos", []) if isinstance(e, dict) and "t" in e]
    except ErrorPrograma:
        return []


# ---------------------------------------------------------------- codificar

def codec(formato: str, bitrate: int = 320) -> list:
    if formato == "wav":
        return ["-c:a", "pcm_s16le", "-rf64", "auto"]     # un WAV de mas de 4 GB no cabe en un RIFF normal
    if formato == "flac":
        return ["-c:a", "flac", "-sample_fmt", "s16"]
    return ["-c:a", "libmp3lame", "-b:a", "%dk" % int(bitrate)]


class Codificador:
    """Un fichero de audio que se va escribiendo con ffmpeg. Espera lo que haga falta: no es para directo."""

    def __init__(self, ffmpeg: str, destino: str, formato: str, bitrate: int = 320, titulo: str = "", canales: int = 2):
        self.destino = destino
        self.parte = destino + ".parte"
        self.frames = 0
        os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
        orden = [ffmpeg, "-y", "-v", "error", "-f", "f32le", "-ar", str(FS), "-ac", str(canales), "-i", "pipe:0"]
        orden += codec(formato, bitrate)
        if titulo:
            orden += ["-metadata", "title=" + titulo]
        orden += ["-f", formato, self.parte]
        self._err = tempfile.TemporaryFile()
        self._p = subprocess.Popen(orden, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._err,
                                   creationflags=SIN_VENTANA)

    def poner(self, datos: np.ndarray) -> None:
        try:
            self._p.stdin.write(np.ascontiguousarray(datos, dtype="<f4").tobytes())
        except OSError:
            self.cancelar()
            raise ErrorPrograma(tr("No se ha podido escribir %s: %s") % (self.destino, self._motivo()))
        self.frames += len(datos)

    def _motivo(self) -> str:
        try:
            self._err.seek(0)
            return self._err.read().decode("utf-8", "replace").strip()[-300:] or tr("ffmpeg ha dejado de grabar")
        except (OSError, ValueError):
            return ""

    def acabar(self) -> None:
        try:
            self._p.stdin.close()
        except OSError:
            pass
        if self._p.wait(timeout=300):
            m = self._motivo()
            self.cancelar()
            raise ErrorPrograma(tr("No se ha podido escribir %s: %s") % (self.destino, m))
        self._err.close()
        os.replace(self.parte, self.destino)

    def cancelar(self) -> None:
        try:
            self._p.kill()
            self._p.wait(timeout=5)
        except Exception:
            pass
        try:
            self._err.close()
            os.remove(self.parte)
        except OSError:
            pass


def decodificar(ffmpeg: str, entrada: str, desde: float = 0.0, dur: float = 0.0, filtro: str = "",
                canales: int = 2) -> np.ndarray:
    """Un trozo de audio, entero en memoria (n x canales, float32, 48 kHz)."""
    orden = [ffmpeg, "-v", "error", "-nostdin"]
    if desde > 0:
        orden += ["-ss", "%.4f" % desde]
    orden += ["-i", entrada, "-map", "0:a:0", "-vn"]
    if dur > 0:
        orden += ["-t", "%.4f" % dur]
    if filtro:
        orden += ["-af", filtro]
    orden += ["-ac", str(canales), "-ar", str(FS), "-f", "f32le", "pipe:1"]
    r = subprocess.run(orden, capture_output=True, stdin=subprocess.DEVNULL, creationflags=SIN_VENTANA)
    if r.returncode and not r.stdout:
        raise ErrorPrograma(r.stderr.decode("utf-8", "replace").strip()[-300:])
    n = len(r.stdout) // (4 * canales)
    return np.frombuffer(r.stdout, dtype="<f4", count=n * canales).reshape(-1, canales).copy()


def filtrar(ffmpeg: str, x: np.ndarray, filtro: str) -> np.ndarray:
    """Pasa una locucion (mono) por un filtro de ffmpeg y la devuelve igual de larga."""
    p = subprocess.run([ffmpeg, "-v", "error", "-f", "f32le", "-ar", str(FS), "-ac", "1", "-i", "pipe:0",
                        "-af", filtro, "-ac", "1", "-ar", str(FS), "-f", "f32le", "pipe:1"],
                       input=np.ascontiguousarray(x, dtype="<f4").tobytes(), capture_output=True,
                       creationflags=SIN_VENTANA)
    y = np.frombuffer(p.stdout, dtype="<f4").copy()
    if p.returncode or not len(y):
        return x
    return y[:len(x)] if len(y) >= len(x) else np.concatenate([y, np.zeros(len(x) - len(y), np.float32)])


PROCESO_VOZ = "highpass=f=80,acompressor=threshold=-24dB:ratio=3:attack=8:release=180:makeup=1"


def sonoridad(x: np.ndarray) -> float:
    """LUFS de una locucion mono (sonara por los dos canales)."""
    n = FS // 10
    nb = len(x) // n
    if not nb:
        return -70.0
    esp = np.fft.rfft(x[:nb * n].reshape(nb, n), axis=1)
    z = ((esp.real ** 2 + esp.imag ** 2) * _pesos_k(n, FS)[None, :]).sum(axis=1) * 2.0
    return _lufs(z)


# ---------------------------------------------------------------- el programa

class Programa:
    """Un .gpa abierto para trabajar con el: se cambia en memoria y se guarda de una vez."""

    def __init__(self, ffmpeg: str):
        self.ffmpeg = ffmpeg
        self.ruta = ""                    # el .gpa en disco ("" si aun no se ha guardado)
        self.d = {"version": VERSION, "nombre": "", "emisora": "", "dur": 0.0, "elementos": [], "momentos": [],
                  "mezcla": dict(MEZCLA)}
        self.voces = {}                   # id de momento -> np.ndarray mono, tal como se grabo
        self._hechas = {}                 # id -> (clave, voz ya procesada y con su nivel)
        self._audio = ""                  # lo que se le da a ffmpeg para oir la base
        self._suelto = ""                 # base que aun no esta dentro de un .gpa
        self.sucio = False

    # ------------------------------------------------------------ abrir y crear

    @classmethod
    def abrir(cls, ffmpeg: str, ruta: str) -> "Programa":
        p = cls(ffmpeg)
        p.d = leer_ficha(ruta)
        p.d["mezcla"] = dict(MEZCLA, **(p.d.get("mezcla") or {}))
        p.ruta = os.path.abspath(ruta)
        p._audio = entrada_ffmpeg(ruta, "base")
        with zipfile.ZipFile(ruta) as z:
            for m in p.momentos:
                v = m.get("voz")
                if v:
                    fd, tmp = tempfile.mkstemp(suffix=".flac")
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(z.read(v["fichero"]))
                        p.voces[m["id"]] = decodificar(ffmpeg, tmp, canales=1)[:, 0]
                    except KeyError:
                        m["voz"] = None
                    finally:
                        os.remove(tmp)
        return p

    @classmethod
    def de_audio(cls, ffmpeg: str, audio: str, nombre: str = "", emisora: str = "", elementos=(), momentos=(),
                 dur: float = 0.0) -> "Programa":
        """Un programa nuevo sobre un audio cualquiera (un MP3, un WAV...)."""
        p = cls(ffmpeg)
        if not dur:
            dur = duracion(ffmpeg, audio)
        if dur < 1.0:
            raise ErrorPrograma(tr("Ese audio no se puede leer."))
        p.d.update(nombre=nombre or os.path.splitext(os.path.basename(audio))[0], emisora=emisora, dur=dur,
                   elementos=list(elementos), momentos=[dict(m) for m in momentos],
                   creado=time.strftime("%Y-%m-%d %H:%M:%S"))
        p._audio = p._suelto = os.path.abspath(audio)
        p.sucio = True
        return p

    @property
    def momentos(self) -> list:
        return self.d["momentos"]

    @property
    def dur(self) -> float:
        return float(self.d["dur"])

    def momento(self, id_: str) -> dict:
        return next(m for m in self.momentos if m["id"] == id_)

    # ------------------------------------------------------------ momentos y voces

    def poner_momento(self, t: float, dur: float = 15.0) -> dict:
        """Un sitio para hablar puesto a mano."""
        n = 1 + max([int(m["id"]) for m in self.momentos if str(m["id"]).isdigit()] or [0])
        canciones = [e for e in self.d["elementos"] if e["tipo"] == "cancion"]
        antes = next((e for e in reversed(canciones) if e["t"] <= t), None)
        despues = next((e for e in canciones if e["t"] > t), None)
        m = {"id": "%03d" % n, "t": round(float(t), 3), "dur": float(dur), "titulo": tr("Puesto a mano"),
             "antes": nombre_de(antes), "despues": nombre_de(despues), "intro": 0.0, "voz": None, "manual": True}
        self.momentos.append(m)
        self.momentos.sort(key=lambda x: x["t"])
        self.sucio = True
        return m

    def quitar_momento(self, id_: str) -> None:
        self.d["momentos"] = [m for m in self.momentos if m["id"] != id_]
        self.voces.pop(id_, None)
        self.sucio = True

    def poner_voz(self, id_: str, x: np.ndarray, ofs: float = 0.0, db: float = 0.0) -> None:
        """La locucion de un momento (mono, 48 kHz). Sustituye a la que hubiera."""
        x = np.asarray(x, dtype=np.float32)
        if x.ndim == 2:
            x = x.mean(axis=1)
        m = self.momento(id_)
        m["voz"] = {"fichero": "voces/%s.flac" % id_, "dur": len(x) / FS, "ofs": float(ofs), "db": float(db)}
        self.voces[id_] = x
        self._hechas.pop(id_, None)
        self.sucio = True

    def quitar_voz(self, id_: str) -> None:
        self.momento(id_)["voz"] = None
        self.voces.pop(id_, None)
        self.sucio = True

    def grabadas(self) -> int:
        return sum(1 for m in self.momentos if m.get("voz"))

    def voz_lista(self, id_: str) -> np.ndarray:
        """La locucion como va a sonar: procesada, a su nivel y con los bordes suavizados."""
        mz, v = self.d["mezcla"], self.momento(id_)["voz"]
        clave = (mz["procesar"], mz["voz_lufs"], v["db"])
        h = self._hechas.get(id_)
        if h is None or h[0] != clave:
            x = self.voces[id_]
            if mz["procesar"]:
                x = filtrar(self.ffmpeg, x, PROCESO_VOZ)
            l = sonoridad(x)
            g = min(30.0, mz["voz_lufs"] - l) if l > -60.0 else 0.0
            x = x * np.float32(10.0 ** ((g + v["db"]) / 20.0))
            n = min(len(x) // 2, FS // 100)
            if n:
                r = np.linspace(0.0, 1.0, n, dtype=np.float32)
                x = x.copy()
                x[:n] *= r
                x[-n:] *= r[::-1]
            self._hechas[id_] = h = (clave, x)
        return h[1]

    # ------------------------------------------------------------ mezcla

    def _voces(self) -> list:
        """[(frame en que entra, audio)] de todas las locuciones."""
        res = []
        for m in self.momentos:
            if m.get("voz") and m["id"] in self.voces:
                f = int(round((m["t"] + m["voz"]["ofs"]) * FS))
                x = self.voz_lista(m["id"])
                if f < 0:
                    x, f = x[-f:], 0
                res.append((f, x))
        return res

    def mezclar(self, f0: int, base: np.ndarray, voces: list) -> np.ndarray:
        """Un trozo de la base (que empieza en el frame f0) con las locuciones encima, sin limitar."""
        mz = self.d["mezcla"]
        n = len(base)
        sal = np.array(base, dtype=np.float32)
        g = np.ones(n, dtype=np.float32)
        nivel = 10.0 ** (-abs(mz["bajada_db"]) / 20.0)
        ent, sld = max(1, int(mz["entrada"] * FS)), max(1, int(mz["salida"] * FS))
        for f, x in voces:
            a, b = f - ent, f + len(x) + sld
            if b <= f0 or a >= f0 + n:
                continue
            t = np.arange(f0, f0 + n)
            g = np.minimum(g, np.interp(t, (a, f, f + len(x), b), (1.0, nivel, nivel, 1.0)).astype(np.float32))
        sal *= g[:, None]
        for f, x in voces:
            i, j = max(f, f0), min(f + len(x), f0 + n)
            if j > i:
                sal[i - f0:j - f0] += x[i - f:j - f][:, None]
        return sal

    def mezcla_de(self, desde: float, dur: float) -> np.ndarray:
        """Un trozo del programa como va a sonar, para la preescucha."""
        desde = max(0.0, desde)
        x = self.base_de(desde, dur)
        return np.clip(self.mezclar(int(round(desde * FS)), x, self._voces()), -TECHO, TECHO)

    def base_de(self, desde: float, dur: float) -> np.ndarray:
        return decodificar(self.ffmpeg, self._audio, max(0.0, desde), dur)

    def exportar(self, destino: str, formato: str = "mp3", bitrate: int = 320, progreso=None, cancelar=None) -> None:
        """El programa entero, con sus locuciones, a un fichero de audio."""
        voces = self._voces()
        total = int(round(self.dur * FS))
        cod = Codificador(self.ffmpeg, destino, formato, bitrate, self.d["nombre"])
        orden = [self.ffmpeg, "-v", "error", "-nostdin", "-i", self._audio, "-map", "0:a:0", "-vn",
                 "-ac", "2", "-ar", str(FS), "-f", "f32le", "pipe:1"]
        p = subprocess.Popen(orden, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             creationflags=SIN_VENTANA)
        lim = Limitador()
        f = 0
        try:
            while f < total:
                if cancelar is not None and cancelar():
                    raise ErrorPrograma(tr("Cancelado."))
                n = min(FS, total - f)
                b = p.stdout.read(n * 8)
                x = np.frombuffer(b, dtype="<f4", count=(len(b) // 8) * 2).reshape(-1, 2)
                if len(x) < n:                            # la base acaba un pelo antes: silencio hasta el final
                    x = np.concatenate([x, np.zeros((n - len(x), 2), np.float32)])
                y = lim.pasar(self.mezclar(f, x, voces))
                if len(y):
                    cod.poner(y)
                f += n
                if progreso is not None:
                    progreso(f / total)
            y = lim.resto()
            if len(y):
                cod.poner(y)
        except BaseException:
            cod.cancelar()
            raise
        finally:
            p.kill()
            p.stdout.close()
            p.wait()
        cod.acabar()

    # ------------------------------------------------------------ guardar

    def guardar(self, ruta: str = "", formato: str = "", bitrate: int = 320, progreso=None, cancelar=None) -> None:
        """
        Escribe el .gpa (con la mezcla hecha, si hay locuciones) al lado y lo
        cambia por el que hubiera solo cuando esta entero.
        """
        ruta = os.path.abspath(ruta or self.ruta)
        if not ruta.lower().endswith(EXT_PROGRAMA):
            ruta += EXT_PROGRAMA
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        d = json.loads(json.dumps(self.d))
        base = self.d.get("base", "") if not self._suelto else "audio/base" + _ext_base(self._suelto)
        formato = formato or ("flac" if base.endswith((".flac", ".wav")) else "mp3")
        tmpdir = tempfile.mkdtemp(prefix="gimel-gpa-", dir=os.path.dirname(ruta))
        tmp = os.path.join(tmpdir, "nuevo.zip")
        try:
            mezcla = ""
            if self.grabadas():
                mezcla = os.path.join(tmpdir, "mezcla." + formato)
                self.exportar(mezcla, formato, bitrate, progreso, cancelar)
            d["base"] = base
            d["mezcla_audio"] = "audio/mezcla." + formato if mezcla else ""
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
                z.writestr(FICHA, json.dumps(d, ensure_ascii=False, indent=1))
                if self._suelto:
                    z.write(self._suelto, base)
                else:
                    with zipfile.ZipFile(self.ruta) as viejo, viejo.open(base) as a, \
                            z.open(zipfile.ZipInfo(base), "w", force_zip64=True) as b:
                        while True:
                            x = a.read(1 << 20)
                            if not x:
                                break
                            b.write(x)
                if mezcla:
                    z.write(mezcla, d["mezcla_audio"])
                for m in d["momentos"]:
                    if m.get("voz"):
                        f = os.path.join(tmpdir, m["id"] + ".flac")
                        c = Codificador(self.ffmpeg, f, "flac", canales=1)
                        c.poner(np.clip(self.voces[m["id"]], -1.0, 1.0)[:, None])
                        c.acabar()
                        z.write(f, m["voz"]["fichero"])
            try:
                os.replace(tmp, ruta)
            except PermissionError:
                raise ErrorPrograma(tr("No se puede cambiar %s: está en uso (¿se está emitiendo?). "
                                       "Guárdalo con otro nombre.") % os.path.basename(ruta))
        finally:
            for f in os.listdir(tmpdir):
                try:
                    os.remove(os.path.join(tmpdir, f))
                except OSError:
                    pass
            try:
                os.rmdir(tmpdir)
            except OSError:
                pass
        self.d = d
        self.ruta = ruta
        self._suelto = ""
        self._audio = entrada_ffmpeg(ruta, "base")
        self.sucio = False


class Limitador:
    """Mira un bloque por delante y baja antes de que llegue el pico, como el del motor."""
    B = 1024

    def __init__(self):
        self._pend = np.zeros((0, 2), dtype=np.float32)
        self._viejo = None
        self._g = 1.0
        self._suelta = (self.B / FS) / 0.8

    def _nec(self, x) -> float:
        p = float(np.abs(x).max()) if len(x) else 0.0
        return 1.0 if p <= TECHO else TECHO / p

    def _uno(self, x, sig) -> np.ndarray:
        obj = min(self._nec(x), self._nec(sig))
        g1 = obj if obj < self._g else min(obj, self._g + self._suelta)
        y = x * np.linspace(self._g, g1, len(x), dtype=np.float32)[:, None] if min(self._g, g1) < 1.0 else x
        self._g = g1
        return np.clip(y, -TECHO, TECHO)

    def pasar(self, x: np.ndarray) -> np.ndarray:
        x = np.concatenate([self._pend, x])
        sal = []
        k = 0
        while k + self.B <= len(x):
            b = x[k:k + self.B]
            if self._viejo is not None:
                sal.append(self._uno(self._viejo, b))
            self._viejo = b
            k += self.B
        self._pend = x[k:].copy()
        return np.concatenate(sal) if sal else np.zeros((0, 2), dtype=np.float32)

    def resto(self) -> np.ndarray:
        sal = []
        if self._viejo is not None:
            sal.append(self._uno(self._viejo, self._pend))
        if len(self._pend):
            sal.append(self._uno(self._pend, self._pend))
        return np.concatenate(sal) if sal else np.zeros((0, 2), dtype=np.float32)


def _ext_base(ruta: str) -> str:
    return os.path.splitext(ruta)[1].lower() or ".mp3"


def nombre_de(e) -> str:
    if not e:
        return ""
    return "%s - %s" % (e["artista"], e["titulo"]) if e.get("artista") else e.get("titulo", "")


def duracion(ffmpeg: str, ruta: str) -> float:
    """Lo que dura un audio de verdad, decodificandolo."""
    p = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", ruta, "-map", "0:a:0", "-vn", "-ac", "1",
                          "-ar", str(FS), "-f", "s16le", "pipe:1"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=SIN_VENTANA)
    n = 0
    while True:
        b = p.stdout.read(1 << 20)
        if not b:
            break
        n += len(b)
    p.stdout.close()
    p.wait()
    return n / 2.0 / FS


def nombre_fichero(nombre: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", nombre).strip(" .") or "programa"
