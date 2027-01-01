# -*- coding: utf-8 -*-
"""
Prueba de lo de la version 1.3: los fallos corregidos (pautas importadas,
registro, certificado, listas con repetidos), los eventos con margen, los
pregrabados a fichero, los programas .gpa con locuciones y su emision.

Sin tarjeta y sin oir nada: motor simulado y audios sinteticos.

    python herramientas/prueba_v13.py
"""

import builtins
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gimel import config as C                                # noqa: E402
from gimel import pautas, programa, render, rutas            # noqa: E402
from gimel.analisis import Pista                             # noqa: E402
from gimel.biblioteca import Biblioteca                      # noqa: E402
from gimel.certificado import filas, html_certificado        # noqa: E402
from gimel.emisor import Emisor                              # noqa: E402
from gimel.motor import Motor                                # noqa: E402
from gimel.planificador import AnclaBloque, Pase, Planificador, Tramo    # noqa: E402
from gimel.registro import Registro                          # noqa: E402
from gimel.rotacion import Rotacion                          # noqa: E402

FFMPEG = rutas.buscar_ffmpeg()
FS = 48000
fallos = []
DIA = date(2027, 1, 5)
H = datetime(2027, 1, 5, 14).timestamp()


def comprobar(bien, texto) -> None:
    print("  %s %s" % ("ok   " if bien else "FALLA", texto))
    if not bien:
        fallos.append(texto)


class Sur:
    """Una biblioteca de mentira, con la rotacion de verdad."""

    def __init__(self, carpetas: dict):
        self.c = carpetas
        self.p = {p.ruta: p for ps in carpetas.values() for p in ps}
        self.rot = Rotacion("")
        self.hechos = set()

    def _rutas(self, o):
        if o in self.c:
            return [p.ruta for p in self.c[o]]
        from gimel.biblioteca import leer_lista
        return leer_lista(o) if os.path.isfile(o) else []

    def cola(self, o, orden="aleatorio", a=0, b=0):
        r = self.rot.cola(o, orden, self._rutas(o), artista=lambda x: self.p[x].artista) if o else []
        return [self.p[x] for x in r[:140]]

    def lista(self, o):
        return [self.p[x] for x in self._rutas(o)]

    def resto_lista(self, o):
        return [self.p[x] for x in self.rot.resto(o, self._rutas(o))]

    def vuelta(self, o, orden):
        return self.rot.vuelta(o, orden)

    def pista(self, r):
        return self.p.get(r)

    def pendiente(self, o):
        return False

    def flotante_hecho(self, c):
        return c in self.hechos


def audio(nombre, dur, artista=""):
    r = os.path.abspath(os.path.join(os.sep, "m", nombre + ".mp3"))
    return Pista(ruta=r, dur=dur, cue_in=0, cue_out=dur, titulo=nombre, artista=artista)


def tono(ruta, dur, hz, vol=0.25):
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=%d:duration=%s:sample_rate=48000"
                    % (hz, dur), "-af", "volume=%f" % (vol * 8), "-ac", "2", ruta], check=True)


def nivel(x, hz) -> float:
    """Amplitud de un tono dentro de un trozo mono."""
    t = np.arange(len(x)) / FS
    return float(abs(np.dot(x, np.exp(-2j * np.pi * hz * t))) * 2 / len(x))


def piezas(plan):
    return [(i.pista.titulo, round(i.dur, 2)) for b in plan.bloques if isinstance(b, AnclaBloque) for i in b.contenido]


def canciones(plan):
    return [c for t in plan.tramos() for c in t.canciones]


def planificacion(base) -> None:
    random.seed(7)
    general = [audio("gen%03d" % i, random.uniform(150, 290), "art%d" % (i % 60)) for i in range(200)]
    ferre, pana = audio("ferreteria", 20), audio("panaderia", 20)
    log = [audio("log%d" % i, 200) for i in range(5)]
    jing = [audio("jin%d" % i, 8) for i in range(6)]
    esp = [audio("especial%d" % i, 25) for i in range(3)]
    relleno = [audio("relleno", 300)]
    carpetas = {"GEN": general, "CUNAS": [ferre, pana], "LOG": log, "JIN": jing, "ESP": esp, "REL": relleno}

    def escribir(nombre, ps):
        with open(os.path.join(base, nombre), "w", encoding="utf-8") as fh:
            fh.write("\n".join(p.ruta for p in ps))

    print("\n1. Pauta de publicidad importada: cada cuña, entera y una sola vez")
    escribir(pautas.nombre_corte(DIA, 14, 30), [ferre, pana])
    for sobrante in ("cortar", "silencio", "relleno"):
        cfg = C.Config()
        cfg.general.canciones = "GEN"
        cfg.publicidad = [C.BloquePubli(origen=base, orden="pauta", sobrante=sobrante, duracion=60, jingle=False,
                                        relleno_origen="REL" if sobrante == "relleno" else "")]
        plan = Planificador(cfg, Sur(carpetas)).planificar_hora(H)
        ps = piezas(plan)
        comprobar([x for x in ps if x[0] != "relleno"] == [("ferreteria", 20), ("panaderia", 20)],
                  "2 x 20 s en 60 s (%s): %s" % (sobrante, ps))
        cfg.publicidad[0].duracion = 30
        plan = Planificador(cfg, Sur(carpetas)).planificar_hora(H)
        b = next(b for b in plan.bloques if isinstance(b, AnclaBloque))
        comprobar(piezas(plan)[0] == ("ferreteria", 20) and [p.titulo for p in b.fuera] == ["panaderia"]
                  and any("panaderia" in a for a in plan.avisos), "en 30 s no cabe la segunda: no se corta, y avisa")
    cfg.publicidad[0] = C.BloquePubli(origen="CUNAS", orden="secuencial", sobrante="silencio", duracion=60, jingle=False)
    comprobar(len(piezas(Planificador(cfg, Sur(carpetas)).planificar_hora(H))) == 2,
              "una carpeta en secuencial con «silencio» tampoco repite dentro del bloque")

    print("\n2. Pauta de música más corta que la hora: se completa con la general")
    escribir(pautas.nombre_hora(DIA, 14), log)
    cfg = C.Config()
    cfg.general.canciones = "GEN"
    cfg.franjas = [C.Franja(canciones=base, orden="pauta")]
    sur = Sur(carpetas)
    plan = Planificador(cfg, sur).planificar_hora(H)
    n = [c.pista.titulo for c in canciones(plan)]
    comprobar(n[:5] == ["log%d" % i for i in range(5)] and all(x.startswith("gen") for x in n[5:]) and len(n) > 10,
              "las 5 de la pauta y luego la general: %s…" % ", ".join(n[:7]))
    comprobar(abs(plan.tramos()[0].desajuste) < 40 and plan.tramos()[0].desajuste > -0.5, "y la hora cuadra (sobran %.1f s a repartir)"
              % plan.tramos()[0].desajuste)
    for p in log[:3]:
        sur.rot.consumir(pautas.archivo_hora(base, H), "secuencial", p.ruta)
    n = [c.pista.titulo for c in canciones(Planificador(cfg, sur).planificar_hora(H, desde=H + 620))]
    comprobar(n[:2] == ["log3", "log4"] and "log0" not in n, "a media hora sigue por donde iba: %s…" % ", ".join(n[:4]))
    cfg.general.canciones = ""
    comprobar(len(canciones(Planificador(cfg, Sur(carpetas)).planificar_hora(H))) > 10, "sin general, antes repetir que callar")

    print("\n3. Una lista secuencial con un audio repetido no se atasca")
    f = os.path.join(base, "x.m3u8")
    escribir("x.m3u8", [log[0], log[1], log[0], log[2], log[3]])
    s, sale = Sur(carpetas), []
    for _ in range(11):
        p = s.cola(f, "secuencial")[0]
        sale.append(p.titulo[-1])
        s.rot.consumir(f, "secuencial", p.ruta)
    comprobar("".join(sale) == "01023010230"[:11], "sale 0 1 0 2 3 y vuelta: %s" % " ".join(sale))

    print("\n4. Eventos con margen: en el cambio de canción más cercano")
    comprobar(C.horas_de("9, 13, 17-20") == {9, 13, 17, 18, 19, 20} and C.horas_de("22-2") == {22, 23, 0, 1, 2},
              "las horas sueltas se entienden")
    peor, pierde, desajustes = 0.0, 0, []
    for semilla in range(40):
        random.seed(semilla)
        cfg = C.Config()
        cfg.general.canciones = "GEN"
        cfg.general.jingles, cfg.general.jingles_origen, cfg.general.jingles_modo = True, "JIN", ("entre", "encima")[semilla % 2]
        cfg.eventos = [C.EventoFijo(nombre="Esp", origen="ESP", minuto=20, momento="cambio", margen=5,
                                    colocacion=("entre", "encima")[semilla // 2 % 2])]
        pase = Pase()
        plan = Planificador(cfg, Sur(carpetas)).planificar_hora(H, pase=pase)
        ev = [(c, c.jingle) for c in canciones(plan) if c.jingle is not None and c.jingle.flot]
        if len(ev) != 1:
            pierde += 1
            continue
        peor = max(peor, abs(ev[0][1].t_ini - (H + 1200)))
        t = plan.tramos()[0]
        fin = t.canciones[-1].t_ini + t.canciones[-1].dur
        desajustes.append(abs(fin - t.fin))
        huecos = [b.t_ini - (a.t_ini + a.dur + a.extra) for a, b in zip(t.canciones, t.canciones[1:])]
        desajustes.append(max(abs(x) for x in huecos))
    comprobar(pierde == 0, "en 40 horas distintas sale siempre, y una sola vez")
    comprobar(peor <= 300, "nunca a más de 5 min de su hora (lo peor, %.0f s)" % peor)
    comprobar(max(desajustes) < 1.0, "y la hora sigue cuadrando (lo peor, %.2f s)" % max(desajustes))
    cfg.eventos[0].lado = "despues"
    tarde = []
    for semilla in range(20):
        random.seed(100 + semilla)
        plan = Planificador(cfg, Sur(carpetas)).planificar_hora(H)
        tarde += [c.jingle.t_ini - H - 1200 for c in canciones(plan) if c.jingle is not None and c.jingle.flot]
    comprobar(len(tarde) == 20 and min(tarde) > -25, "«solo después»: nunca antes de su hora (%.0f a %.0f s)" % (min(tarde), max(tarde)))
    cfg.eventos[0].horas = "13"
    comprobar(not [c for c in canciones(Planificador(cfg, Sur(carpetas)).planificar_hora(H)) if c.jingle and c.jingle.flot],
              "fuera de sus horas no sale")


def registro(base) -> None:
    print("\n5. Registro con el fichero bloqueado (Excel) y certificado")
    r = Registro(os.path.join(base, "reg"))
    r.escribir(H, "cuna", "antes", segundos=20, fichero="a")
    abrir = builtins.open

    def bloqueado(f, *a, **k):
        if str(f).endswith(".csv") and a and a[0] == "a":
            raise PermissionError(13, "en uso")
        return abrir(f, *a, **k)
    builtins.open = bloqueado
    try:
        r.escribir(H + 60, "cuna", "con-excel-1", segundos=20, fichero="b")
        r.escribir(H + 90, "cuna", "con-excel-2", segundos=20, fichero="c")
        comprobar(len(r.leer("2027-01-05")) == 3, "con el fichero bloqueado, lo pendiente ya se ve")
    finally:
        builtins.open = abrir
    r2 = Registro(os.path.join(base, "reg"))              # el programa se cerro sin poder escribirlo
    r2.vaciar()
    r2.escribir(H + 120, "cuna", "cortada", segundos=9, nota="cortada", fichero="d")
    r2.escribir(H + 180, "cuna", "parada", segundos=20, fichero="e")
    r2.escribir(H + 190, "cuna_corta", "parada", segundos=7, nota="interrumpida", fichero="e")
    r2.escribir(H + 200, "cuna_no", "no-cabe", nota="no cabe", fichero="f")
    titulos = [f["titulo"] for f in Registro(os.path.join(base, "reg")).leer("2027-01-05")]
    comprobar(titulos[:4] == ["antes", "con-excel-1", "con-excel-2", "cortada"], "no se pierde ninguna línea, y en su orden")
    comprobar(not [f for f in os.listdir(os.path.join(base, "reg")) if not f.endswith(".csv")], "y no quedan restos")
    est = {f["titulo"]: (f["estado"], f["segundos"]) for f in filas(r2, DIA, DIA)}
    comprobar(est["cortada"][0] == "cortada" and est["parada"] == ("interrumpida", "7.0") and est["antes"][0] == "",
              "el certificado distingue completas, cortadas e interrumpidas")
    h = html_certificado(r2, DIA, DIA)
    comprobar("Pases completos: 3" in h and "incompletos: 2" in h and "no-cabe" in h, "y cuenta 3 completas, 2 incompletas y 1 no emitida")


def esperar(cond, s=120.0) -> bool:
    limite = time.monotonic() + s
    while not cond() and time.monotonic() < limite:
        time.sleep(0.05)
    return cond()


def pregrabado(base) -> None:
    print("\n6. Pregrabar horas a fichero")
    for d in ("mus", "jin", "hab", "esp", "datos", "sal", "progs"):
        os.makedirs(os.path.join(base, d))
    random.seed(3)
    for i in range(45):
        tono(os.path.join(base, "mus", "Art%d - Tema %02d.mp3" % (i % 20, i)), round(random.uniform(150, 260), 1), 300 + 10 * i)
    for i in range(3):
        tono(os.path.join(base, "jin", "jingle %d.wav" % i), 5, 2000 + 100 * i)
        tono(os.path.join(base, "hab", "hablar %d.wav" % i), 20, 3000 + 100 * i)
    tono(os.path.join(base, "esp", "especial.wav"), 12, 5000)
    datos = os.path.join(base, "datos")
    cfg = C.Config()
    cfg.emisora = "Prueba FM"
    g = cfg.general
    g.canciones, g.jingles, g.jingles_origen = os.path.join(base, "mus"), True, os.path.join(base, "jin")
    g.hablar_origen, g.hablar_cada = os.path.join(base, "hab"), 3
    cfg.eventos = [C.EventoFijo(nombre="Especial", origen=os.path.join(base, "esp"), minuto=20, momento="cambio")]
    C.guardar(cfg, os.path.join(datos, "config.json"))

    def hacer(**k):
        t = time.monotonic()
        r = render.Render(FFMPEG, datos)
        f = r.hacer(render.Opciones.de(dict({"fecha": "2027-01-05", "hora": 20, "horas": 1}, **k)))
        print("        (%.0f s) %s" % (time.monotonic() - t, r.avisos or ""))
        return f

    f, = hacer(salida=os.path.join(base, "sal", "programa.wav"), formato="wav")
    x = programa.decodificar(FFMPEG, f, canales=1)[:, 0]
    comprobar(len(x) == 3600 * FS, "una hora en WAV: dura 3600 s exactos (%d muestras)" % len(x))
    m = np.abs(x[:len(x) // 480 * 480].reshape(-1, 480)).max(axis=1)
    mudo = np.flatnonzero(m[:-320] < 0.004)
    comprobar(len(mudo) == 0, "sin un solo hueco hasta el fundido final (%d ventanas mudas)" % len(mudo))
    comprobar(m[0] > 0.05 and m[:200].min() > 0.05, "empieza sonando en la primera muestra")
    txt = open(os.path.join(base, "sal", "programa.txt"), encoding="utf-8-sig").read()
    comprobar("especial" in txt and txt.count("hablar") >= 3, "y deja al lado la lista de lo que suena, con el evento")
    comprobar(not os.path.exists(os.path.join(datos, "rotacion.json")), "sin gastar la rotación de la emisora")

    fs_ = hacer(salida=os.path.join(base, "sal"), modo="horas", horas=2, formato="mp3", bitrate=128, nombre="Noche")
    ds = [programa.duracion(FFMPEG, f) for f in fs_]
    comprobar([os.path.basename(f) for f in fs_] == ["Noche 2027-01-05 20h.mp3", "Noche 2027-01-05 21h.mp3"]
              and abs(sum(ds) - 7200) < 0.2 and abs(ds[0] - 3600) < 0.2, "dos horas en dos MP3: %.2f y %.2f s" % tuple(ds))

    print("\n7. Programa .gpa y locuciones encima")
    gpa = os.path.join(base, "progs", "Noche 2027-01-05.gpa")
    f, = hacer(salida=gpa, modo="programa", nombre="Noche")
    p = programa.Programa.abrir(FFMPEG, f)
    comprobar(abs(p.dur - 3600) < 0.01 and len(p.momentos) >= 3 and all("hablar" in m["titulo"] for m in p.momentos),
              "%d momentos para hablar, en los jingles de hablar" % len(p.momentos))
    m = p.momentos[1]
    comprobar(bool(m["antes"] and m["despues"]), "cada uno sabe entre qué va: %s → %s" % (m["antes"], m["despues"]))
    voz = (0.1 * np.sin(2 * np.pi * 800 * np.arange(6 * FS) / FS)).astype(np.float32)
    p.poner_voz(m["id"], voz, ofs=2.0)
    hz = 3000 + 100 * int(m["titulo"][-1])
    antes = p.base_de(m["t"] + 4, 2)[:, 0]
    dentro = p.mezcla_de(m["t"] + 4, 2)[:, 0]
    comprobar(nivel(dentro, 800) > 0.1, "la voz suena (%.2f)" % nivel(dentro, 800))
    baja = 20 * np.log10(nivel(antes, hz) / max(1e-9, nivel(dentro, hz)))
    comprobar(abs(baja - 10) < 0.7, "y el colchón baja %.1f dB (pedidos 10)" % baja)
    p.guardar()
    q = programa.Programa.abrir(FFMPEG, f)
    comprobar(q.grabadas() == 1 and len(q.voces[m["id"]]) == len(voz), "se guarda y se vuelve a abrir con su locución")
    pi = programa.pista_de(f)
    comprobar(not pi.error and abs(pi.largo - 3600) < 0.01, "GIMEL lo ve como un audio de %.0f s" % pi.largo)
    from gimel.fuentes import FuenteFFmpeg
    a = m["t"] + 4
    fu = FuenteFFmpeg(FFMPEG, f, a, a + 2)
    y = np.concatenate([fu.leer(FS, True).copy() for _ in range(2)])[:, 0]
    comprobar(nivel(y, 800) > 0.1, "y al emitirlo desde el minuto %.0f la voz está en su sitio" % (a / 60))
    z = programa.decodificar(FFMPEG, programa.entrada_ffmpeg(f), canales=1)[:, 0][int(a * FS):int(a * FS) + 2 * FS]
    k = np.fft.irfft(np.fft.rfft(y[:FS], 2 * FS) * np.conj(np.fft.rfft(z[:FS], 2 * FS)))
    d = int(np.argmax(k))
    d = d - 2 * FS if d > FS else d
    comprobar(abs(d) <= 2, "a la muestra (desplazamiento: %d)" % d)
    q.exportar(os.path.join(base, "sal", "con voz.mp3"), "mp3", 128)
    comprobar(abs(programa.duracion(FFMPEG, os.path.join(base, "sal", "con voz.mp3")) - 3600) < 0.1, "y se exporta a MP3")

    print("\n8. Emitir el programa en su franja, con señales y publicidad en medio")
    tono(os.path.join(base, "sal", "pitos.wav"), 3, 6000)
    os.makedirs(os.path.join(base, "cun"))
    tono(os.path.join(base, "cun", "spot.wav"), 20, 7000)
    cfg.eventos = []
    cfg.senales.generica = os.path.join(base, "sal", "pitos.wav")
    cfg.publicidad = [C.BloquePubli(origen=os.path.join(base, "cun"), duracion=20, jingle=False, silencio_antes=1, silencio_despues=1)]
    cfg.franjas = [C.Franja(nombre="Noche", desde=20, hasta=22, canciones=os.path.join(base, "progs"), orden="programa")]
    bib = Biblioteca(datos, FFMPEG)
    for o in C.origenes(cfg):
        bib.listar(o, esperar=20)
    esperar(lambda: bib.pendientes() == 0)
    h20 = datetime(2027, 1, 5, 20).timestamp()
    motor = Motor(FS, simulado=True, t0=h20 - 60)
    reg = Registro(os.path.join(base, "reg2"))
    rot = Rotacion(os.path.join(datos, "rotacion.json"))
    e = Emisor(cfg, bib, rot, motor, FFMPEG, registro=reg)
    caza = []
    zona = {"n": None}

    def sonda(f, mix):
        t = motor.wall_de(f) - h20
        if zona["n"] is not None and zona["n"][0] <= t < zona["n"][1]:
            caza.append(mix[:, 0].copy())
    motor.sonda = sonda
    e._iniciar()

    def correr(hasta):
        while motor.ahora() < hasta:
            e.paso()
            motor.avanzar(3)
    correr(h20 + 60)
    comprobar(e.actual is not None and e.actual.tipo == "programa", "a las 20:00, tras los pitos, entra el programa")
    # reabrir a mitad: tiene que seguir por donde va
    correr(h20 + 900)
    pos = e.actual.pista.cue_in + motor.ahora() - e.actual.t_ini
    rot.guardar()
    e2 = Emisor(cfg, bib, Rotacion(os.path.join(datos, "rotacion.json")), Motor(FS, simulado=True, t0=motor.ahora() + 5), FFMPEG)
    e2._iniciar()
    e2._asegurar_planes()
    it = next(i for b in e2.planes[0].bloques if not isinstance(b, Tramo) for i in b.piezas)
    comprobar(abs(it.pista.cue_in - pos - 5) < 0.5, "si GIMEL se reabre a mitad, sigue por su minuto (%.1f s)" % it.pista.cue_in)
    correr(h20 + 1700)
    e._replanificar()                                     # como al guardar la configuracion
    correr(h20 + 1860)
    filas_ = [(f["hora"], f["tipo"], f["titulo"], f["nota"]) for f in reg.leer("2027-01-05")]
    comprobar(sum(1 for f in filas_ if f[1] == "Cuña" and f[2] == "spot") == 1, "a y media, la publicidad")
    comprobar(e.actual.tipo == "programa" and abs(e.actual.pista.cue_in - (1799 - 3.0)) < 5,
              "y el programa vuelve por donde iba (%.1f s), sin perder nada" % e.actual.pista.cue_in)
    comprobar(sum(1 for f in filas_ if f[1] == "Canción" and "en Noche" in f[3]) >= 7,
              "las canciones de dentro salen en el registro")
    correr(h20 + 3700)
    n = [f["titulo"] for f in reg.leer("2027-01-05") if f["tipo"] == "Programa"]
    comprobar(e.actual.tipo in ("programa", "cancion") and len(n) >= 3, "cruza la hora y sigue (%d piezas)" % len(n))
    correr(h20 + 3900)
    comprobar(e.actual.tipo == "cancion" and e.actual.estado == "aire", "y al acabarse, música de la general")
    e._detener()
    bib.cerrar()


def main() -> int:
    base = tempfile.mkdtemp(prefix="gimel-v13-")
    try:
        os.makedirs(os.path.join(base, "p"))
        planificacion(os.path.join(base, "p"))
        registro(base)
        pregrabado(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("\n" + ("TODO BIEN" if not fallos else "FALLAN %d:\n  %s" % (len(fallos), "\n  ".join(fallos))))
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
