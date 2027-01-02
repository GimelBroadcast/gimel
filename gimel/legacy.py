# -*- coding: utf-8 -*-
"""
What comes from GIMEL 1.3 and earlier, which had its names in Spanish: files and command line options.

Since 1.4 everything is in English, the keys of the JSON files included. The first time 1.4 opens a
data folder that only has the old files, upgrade() makes the new ones from them:

    config.json (Spanish keys)   -> config.json, keeping the old one as config-1.3.json
    rotacion.json                -> rotation.json
    marcas.json                  -> marks.json
    auxiliares.json              -> aux_lists.json
    locuciones.json              -> producer.json
    analisis.db                  -> analysis.db (so the library is not analyzed again)

The old files are left where they are: going back to 1.3 only means giving config-1.3.json its name
back. The .gpa files of 1.3 are never rewritten: program.py reads them through program_sheet().

This is the only place, with the broadcast log, where the old names are still written.
"""

import json
import os
import shutil
import sqlite3

from .locales.es import TEXTS

KEYS = {
    "activa": "active", "activas": "active", "activo": "active", "adelanto_ms": "lead_ms",
    "antes": "before", "archivo": "file", "archivos": "files", "arranque_automatico":
    "auto_start", "artista": "artist", "atenuacion_jingle": "jingle_ducking_db", "bajada_db":
    "duck_db", "botonera": "cartwall", "botones": "buttons", "bucle": "loop", "canciones":
    "songs", "carpeta": "folder", "cascos": "headphones", "ciclos": "cycles", "clave": "key",
    "colocacion": "placement", "conocidas": "known", "contenido": "content", "copiar": "copy",
    "creado": "created", "cue_retorno_tras": "cue_rejoin_after", "cue_tras": "cue_after",
    "descripcion": "description", "desde": "begin", "despues": "after", "destino": "target",
    "destinos": "targets", "devolver": "give_back", "dias": "days", "dispositivo": "device",
    "dur_max": "max_dur", "dur_min": "min_dur", "duracion": "duration", "elementos": "elements",
    "emisora": "station", "enlace": "network", "entrada": "input", "espera": "wait", "estereo":
    "stereo", "etiqueta": "label", "eventos": "events", "fecha": "date", "fichero": "file",
    "ficheros": "files", "fin": "end", "formato": "format", "franja": "slot", "franjas":
    "slots", "frecuencia": "frequency", "fuente": "decoder", "fundido": "fade", "fundido_salto":
    "skip_fade", "gan_canciones": "songs_gain", "gan_cunas": "spots_gain", "gan_jingles":
    "jingles_gain", "gan_senales": "signals_gain", "ganancia_db": "gain_db", "generica":
    "generic", "genero": "genre", "grabaciones": "recordings", "hablar": "talk", "hablar_cada":
    "talk_every", "hablar_emision": "talk_on_air", "hablar_orden": "talk_order",
    "hablar_origen": "talk_source", "hasta": "until", "hechos": "completed", "hora": "hour",
    "horas": "hours", "idioma": "language", "ini": "start", "inicio": "beginning",
    "jingle_origen": "jingle_source", "jingle_salida": "outro_jingle", "jingle_salida_origen":
    "outro_jingle_source", "jingle_tras_senal": "jingle_after_signal", "jingles_cada":
    "jingles_every", "jingles_modo": "jingles_mode", "jingles_orden": "jingles_order",
    "jingles_origen": "jingles_source", "lado": "side", "latencia_ms": "latency_ms",
    "limitador": "limiter", "lista": "entries", "listas": "lists", "margen": "margin",
    "metadatos": "metadata", "mezcla": "mix", "mezcla_audio": "mix_audio", "micro": "mic",
    "min_suena": "min_play", "minuto": "minute", "modo": "mode", "momento": "moment",
    "momentos": "moments", "nombre": "name", "normalizar": "normalize", "nota": "remark",
    "objetivo_lufs": "target_lufs", "orden": "order", "origen": "source", "parar": "stop",
    "perfil": "profile", "pico": "peak", "plantilla": "template", "preescucha": "preview",
    "principal": "main_air", "procesar": "process_voice", "publicidad": "ads", "publico":
    "public", "puerto": "port", "punto": "point", "recorte_max": "max_trim", "referencia":
    "reference", "reintentos": "retries", "relleno_origen": "filler_source", "reserva":
    "backup", "retardo_ms": "delay_ms", "retorno": "rejoin", "ruta": "path", "rutas": "paths",
    "salida": "output", "secos": "dry", "segundo": "second", "segundos": "seconds", "senal":
    "time_signal", "senales": "signals", "separar_artista": "artist_separation", "servidor":
    "server", "siguiente": "next_item", "silencio": "silence", "silencio_antes":
    "silence_before", "silencio_despues": "silence_after", "sincronia": "sync", "sobrante":
    "leftover", "solape_jingle": "jingle_overlap", "solape_max": "max_overlap",
    "solo_canciones": "songs_only", "t_ini": "t_start", "texto_resto": "rest_text", "tipo":
    "kind", "titulo": "title", "ult": "last", "umbral": "threshold", "umbral_db":
    "threshold_db", "usuario": "user", "volumen_db": "volume_db", "voz": "voice", "voz_lufs":
    "voice_lufs", "vuelta": "cycle"}

_ORDERS = {"aleatorio": "shuffle", "secuencial": "sequential", "pauta": "rundown", "programa": "program"}
_POINTS = {"cunas": "spots", "relleno": "filler", "silencio": "silence", "contenido": "content", "cortar": "cut"}
# what a value was called, by the (new) name of its key
VALUES = {
    "reference": _POINTS, "content": _POINTS, "leftover": _POINTS,
    "order": _ORDERS, "jingles_order": _ORDERS, "talk_order": _ORDERS,
    "jingles_mode": {"encima": "over", "entre": "between"},
    "placement": {"encima": "over", "entre": "between"},
    "sync": {"inicio": "beginning", "segundo": "second"},
    "moment": {"exacto": "exact", "cambio": "change"},
    "side": {"ambos": "both", "antes": "before", "despues": "after"},
    "decoder": {"entrada": "input", "antena": "antenna"},
    "api": {"Sin tarjeta": "No sound card"},
    "mode": {"asistido": "assist", "automatico": "auto"},
    "main_air": {"encima": "over", "bajar": "duck", "silenciar": "mute"},
    "kind": {"archivo": "file", "enlace": "network", "cancion": "song", "senal": "time_signal", "evento": "event",
             "cuna": "spot", "relleno": "filler", "jingle_publi": "ad_jingle", "silencio": "silence",
             "programa": "program", "emergencia": "emergency"},
}
# texts that were kept as they came from the factory, and are translated when drawn
_FACTORY = {es: en for en, es in TEXTS.items() if es in (
    "Programación general", "Publicidad", "Servidor", "Evento", "Franja nueva", "Grabación")}


# the options of the command line: whoever has them in a shortcut or a scheduled task does not have to touch it
OPTIONS = {"--sin-web": "--no-web", "--emitir": "--on-air", "--puerto": "--port", "--datos": "--data",
           "--actualizacion": "--update", "--pregrabar": "--prerecord", "--fecha": "--date",
           "--desde-las": "--from-hour", "--horas": "--hours", "--por-horas": "--per-hour",
           "--con-senales": "--with-signals", "--con-publicidad": "--with-ads", "--sin-eventos": "--no-events"}
RESUME = "reanudar_emision"          # 1.3 leaves it in the data folder when it updates itself while on air


def options(args: list) -> list:
    """The command line with the options of 1.3 under their current names."""
    new = []
    for a in args:
        name, equals, value = a.partition("=")
        new.append(OPTIONS.get(name, name) + equals + value)
    return new


def convert(d, key: str = ""):
    """The same structure with the English keys and values. What is already in English does not change."""
    if isinstance(d, dict):
        return {KEYS.get(k, k): convert(v, KEYS.get(k, k)) for k, v in d.items()}
    if isinstance(d, list):
        return [convert(x, key) for x in d]
    if isinstance(d, str):
        if key == "name":
            return _FACTORY.get(d, d)
        return VALUES.get(key, {}).get(d, d)
    return d


def is_old_config(d) -> bool:
    return isinstance(d, dict) and "emisora" in d and "station" not in d


def config(d: dict) -> dict:
    """A configuration of any version, with the names of this one."""
    return convert(d) if is_old_config(d) else d


def program_sheet(d: dict) -> dict:
    """programa.json, the sheet of a .gpa made with 1.3."""
    return convert(d)


def rotation(d: dict) -> dict:
    res = {}
    for k, v in d.items():
        if k == "#eventos":
            res["#events"] = {"completed": (v or {}).get("hechos", {})}
        elif k == "#programa":
            res["#program"] = convert(v)
        else:
            source, _, order = k.rpartition("|")
            res[source + "|" + _ORDERS.get(order, order)] = convert(v)
    return res


def _read(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write(path: str, d) -> None:
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def _analysis(old: str, new: str) -> None:
    tmp = new + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    a, b = sqlite3.connect(old), sqlite3.connect(tmp)
    try:
        b.execute("CREATE TABLE tracks (path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, "
                  "version INTEGER, data TEXT)")
        for path, size, mtime, version, data in a.execute("SELECT ruta, tam, fecha, version, datos FROM pistas"):
            try:
                data = json.dumps(convert(json.loads(data)), ensure_ascii=False)
            except ValueError:
                continue
            b.execute("INSERT INTO tracks VALUES (?,?,?,?,?)", (path, size, mtime, version, data))
        b.commit()
    finally:
        a.close()
        b.close()
    os.replace(tmp, new)


def upgrade(data: str) -> list:
    """Make the files of this version out of those of 1.3, if there are any. Returns what was made."""
    done = []
    path = os.path.join(data, "config.json")
    d = _read(path)
    if is_old_config(d):
        shutil.copy2(path, os.path.join(data, "config-1.3.json"))
        _write(path, config(d))
        done.append("config.json")
    for old, new, how in (("rotacion.json", "rotation.json", rotation), ("marcas.json", "marks.json", dict),
                          ("auxiliares.json", "aux_lists.json", convert),
                          ("locuciones.json", "producer.json", convert)):
        target = os.path.join(data, new)
        if os.path.exists(target):
            continue
        d = _read(os.path.join(data, old))
        if isinstance(d, dict):
            _write(target, how(d))
            done.append(new)
    old, new = os.path.join(data, "analisis.db"), os.path.join(data, "analysis.db")
    if os.path.isfile(old) and not os.path.exists(new):
        try:
            _analysis(old, new)
            done.append("analysis.db")
        except (sqlite3.Error, OSError):
            pass                                          # the library is analyzed again, and that is all
    return done
