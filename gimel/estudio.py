# -*- coding: utf-8 -*-
"""
El audio de GIMEL Locuciones: oir un trozo del programa y grabar el microfono
mientras suena, sabiendo a que punto del programa corresponde cada muestra.

Son dos flujos aparte (los cascos y el micro suelen ser tarjetas distintas).
PortAudio dice de cada bloque a que hora sale por los cascos y a que hora entro
por el micro, con el mismo reloj: de la diferencia sale el desfase exacto, sin
que haya que medir ni teclear ninguna latencia. Los primeros bloques no valen
(llegan con el bufer de la tarjeta vacio y declaran una latencia que no es), asi
que se mide en todos y se toma la mediana de los demas.
"""

from collections import deque

import numpy as np

from .idioma import tr
from .motor import buscar_dispositivo, buscar_entrada
from .programa import FS

try:
    import sounddevice as sd
except Exception:                                         # sin tarjeta o sin el paquete
    sd = None

MAXIMO = 600.0                # s de una locucion, como mucho


def _extra(api: str):
    return sd.WasapiSettings(auto_convert=True) if "WASAPI" in api else None


class Estudio:
    def __init__(self):
        self.entrada = ("", "")           # (api, nombre); vacio = la predeterminada
        self.salida = ("", "")
        self.error = ""
        self._x = np.zeros((0, 2), np.float32)
        self._i = 0
        self._out = self._in = None
        self._trozos = []
        self._dacs, self._adcs = deque(maxlen=4000), deque(maxlen=4000)   # hora de la muestra 0, segun cada bloque
        self._n_in = 0
        self._max = 0
        self.pico = 0.0                   # del micro, desde la ultima consulta

    # ------------------------------------------------------------ callbacks

    def _sale(self, datos, n, tinfo, estado) -> None:
        lat = tinfo.outputBufferDacTime - tinfo.currentTime
        if not 0.0005 < lat < 4.0:                        # DirectSound no lo informa
            lat = float(self._out.latency) if self._out is not None else 0.1
        self._dacs.append(tinfo.currentTime + lat - self._i / FS)
        x = self._x[self._i:self._i + n]
        datos.fill(0.0)
        k = datos.shape[1]
        if k >= 2:
            datos[:len(x), :2] = x
        else:
            datos[:len(x), 0] = x.mean(axis=1)
        self._i += n

    def _entra(self, datos, n, tinfo, estado) -> None:
        lat = tinfo.currentTime - tinfo.inputBufferAdcTime
        if not 0.0005 < lat < 4.0:
            lat = float(self._in.latency) if self._in is not None else 0.05
        self._adcs.append(tinfo.currentTime - lat - self._n_in / FS)
        self._n_in += n
        m = np.array(datos, dtype=np.float32).mean(axis=1)
        self.pico = max(self.pico, float(np.abs(m).max()) if n else 0.0)
        if self._max:
            self._trozos.append(m)
            self._max = max(0, self._max - n)

    # ------------------------------------------------------------ mandos

    def _abrir_salida(self) -> None:
        d = buscar_dispositivo(*self.salida)
        if d is None:
            raise RuntimeError(tr("no hay ninguna salida de audio"))
        self._dacs.clear()
        self._out = sd.OutputStream(samplerate=FS, device=d["indice"], channels=min(2, d["canales"]), dtype="float32",
                                    latency="low", callback=self._sale, extra_settings=_extra(d["api"]))

    def _abrir_entrada(self) -> None:
        d = buscar_entrada(*self.entrada)
        if d is None:
            raise RuntimeError(tr("no hay ningún micrófono ni entrada de audio"))
        self._adcs.clear()
        self._n_in = 0
        self._in = sd.InputStream(samplerate=FS, device=d["indice"], channels=min(2, d["canales"]), dtype="float32",
                                  latency="low", callback=self._entra, extra_settings=_extra(d["api"]))

    def sonar(self, x: np.ndarray) -> None:
        self.parar()
        self._hay()
        self._x, self._i = np.asarray(x, np.float32), 0
        self._abrir_salida()
        self._out.start()

    def grabar(self, x: np.ndarray) -> None:
        """Suena x por los cascos y se graba el micro."""
        self.parar()
        self._hay()
        self._x, self._i = np.asarray(x, np.float32), 0
        self._trozos, self._max = [], int(MAXIMO * FS)
        try:
            self._abrir_entrada()
            self._abrir_salida()
            self._in.start()
            self._out.start()
        except Exception:
            self.parar()
            raise

    def escuchar_micro(self) -> None:
        """Solo para el vumetro: se oye el micro sin grabar."""
        if self._in is None and sd is not None:
            self._max = 0
            try:
                self._abrir_entrada()
                self._in.start()
            except Exception as e:
                self.error = str(e)
                self._in = None

    @staticmethod
    def _hay() -> None:
        if sd is None:
            raise RuntimeError(tr("falta el paquete sounddevice (pip install sounddevice)"))

    @staticmethod
    def _cero(medidas):
        m = list(medidas)
        if not m:
            return None
        return float(np.median(m[min(len(m) // 2, 20):]))

    def posicion(self) -> float:
        """Segundos de lo que suena que ya han salido por los cascos."""
        t0 = self._cero(self._dacs)
        if self._out is None or t0 is None:
            return 0.0
        try:
            return max(0.0, min(len(self._x) / FS, float(self._out.time) - t0))
        except Exception:
            return self._i / FS

    def sonando(self) -> bool:
        return self._out is not None and self._i < len(self._x) + FS // 2

    def nivel(self) -> float:
        p, self.pico = self.pico, 0.0
        return p

    def parar(self):
        """
        Para todo. Devuelve (voz, segundo) si se estaba grabando: la voz en mono
        y el segundo de lo que sonaba al que corresponde su primera muestra.
        """
        grababa = self._max > 0 or bool(self._trozos)
        for f in (self._in, self._out):
            if f is not None:
                try:
                    f.stop()
                    f.close()
                except Exception:
                    pass
        self._in = self._out = None
        trozos, self._trozos, self._max = self._trozos, [], 0
        sale, entra = self._cero(self._dacs), self._cero(self._adcs)
        if not grababa or not trozos or sale is None or entra is None:
            return None
        return np.concatenate(trozos), entra - sale


def recortar(x: np.ndarray, margen: float = 0.15):
    """
    Quita el silencio de antes y de despues de hablar, dejando un margen.
    Devuelve (voz, segundos quitados por delante), o (None, 0) si no se ha dicho nada.
    """
    n = FS // 50                                          # ventanas de 20 ms
    nb = len(x) // n
    if nb < 5:
        return None, 0.0
    r = np.sqrt((x[:nb * n].reshape(nb, n).astype(np.float64) ** 2).mean(axis=1))
    alto = float(np.percentile(r, 97))
    suelo = float(np.percentile(r, 10))
    if alto < 10 ** (-60 / 20.0):
        return None, 0.0
    corte = max(alto * 10 ** (-32 / 20.0), min(suelo * 2.5, alto * 0.3))
    hay = r > corte
    hay = hay & (np.convolve(hay, np.ones(5), "same") >= 3)   # un chasquido suelto no es voz
    vivos = np.flatnonzero(hay)
    if not len(vivos):
        return None, 0.0
    m = int(margen * FS)
    a = max(0, int(vivos[0]) * n - m)
    b = min(len(x), (int(vivos[-1]) + 1) * n + 2 * m)
    return x[a:b].copy(), a / FS
