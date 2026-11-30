"""Flujo por grabación: transcribir → corregir con Claude → analizar con plantillas.

Cada etapa guarda su resultado en disco antes de avanzar. Si algo falla, el
siguiente intento continúa desde la última etapa completada.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import db
from .claude import ClienteClaude, ErrorClaude
from .config import Config
from .plantillas import Plantilla, cargar as cargar_plantillas
from .transcripcion import Segmento, a_texto, marca, transcribir

log = logging.getLogger("onda")


def escribir(ruta: Path, texto: str) -> None:
    """Escritura atómica: un corte de energía no deja archivos a medias."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(texto, encoding="utf-8")
    os.replace(temporal, ruta)


@contextmanager
def candado(biblioteca: Path):
    """Impide que dos procesos de Onda trabajen a la vez sobre la misma biblioteca."""
    import fcntl

    biblioteca.mkdir(parents=True, exist_ok=True)
    with open(biblioteca / ".onda.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Ya hay otro proceso de Onda trabajando en esta biblioteca.") from None
        yield


def _slug(nombre: str) -> str:
    plano = unicodedata.normalize("NFKD", Path(nombre).stem).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", plano).strip("-").lower()[:40] or "grabacion"


def carpeta_de(cfg: Config, g: sqlite3.Row) -> Path:
    if g["carpeta"]:
        return Path(g["carpeta"])
    fecha = datetime.fromtimestamp(g["mtime"]).strftime("%Y-%m-%d")
    return cfg.carpeta_grabaciones / f"{fecha}_{_slug(g['nombre'])}_{g['id']}"


def leer_segmentos(carpeta: Path) -> list[Segmento]:
    datos = json.loads((carpeta / "transcripcion.json").read_text(encoding="utf-8"))
    return [Segmento(**s) for s in datos["segmentos"]]


def guardar_transcripcion(carpeta: Path, g: sqlite3.Row, segmentos: list[Segmento],
                          duracion: float, refinada: bool, cfg: Config) -> None:
    fecha = datetime.fromtimestamp(g["mtime"]).strftime("%d/%m/%Y %H:%M")
    datos = {
        "esquema": "onda.transcripcion.v2",
        "id": g["id"],
        "archivo": g["nombre"],
        "fecha": fecha,
        "duracion_segundos": round(duracion, 1),
        "idioma": cfg.idioma,
        "whisper": cfg.whisper_modelo,
        "corregida_por": cfg.modelo if refinada else None,
        "segmentos": [s.a_dict() for s in segmentos],
    }
    escribir(carpeta / "transcripcion.json", json.dumps(datos, ensure_ascii=False, indent=1))
    estado = f"corregida con {cfg.modelo}" if refinada else "borrador de Whisper sin corregir"
    escribir(
        carpeta / "transcripcion.md",
        f"# {g['nombre']}\n\n- ID: `{g['id']}`\n- Fecha del archivo: {fecha}\n"
        f"- Duración: {marca(duracion)}\n- Estado: {estado}\n\n{a_texto(segmentos)}\n",
    )


def analizar(cfg: Config, con: sqlite3.Connection, claude: ClienteClaude,
             g: sqlite3.Row, plantilla: Plantilla) -> Path:
    carpeta = carpeta_de(cfg, g)
    segmentos = leer_segmentos(carpeta)
    fecha = datetime.fromtimestamp(g["mtime"]).strftime("%d/%m/%Y")
    texto, uso = claude.analizar(segmentos, plantilla, g["nombre"], fecha, marca(g["duracion"] or 0))
    ruta = carpeta / "analisis" / f"{plantilla.id}.md"
    escribir(ruta, texto)
    db.registrar_uso(con, g["id"], f"analisis:{plantilla.id}", cfg.modelo, uso)
    with con:
        con.execute("INSERT OR REPLACE INTO analisis VALUES (?, ?, ?, ?, ?)",
                    (g["id"], plantilla.id, cfg.modelo, str(ruta), db.ahora()))
    log.info("%s: análisis «%s» listo", g["id"], plantilla.id)
    return ruta


def procesar(cfg: Config, con: sqlite3.Connection, claude: ClienteClaude, id_: str,
             transcriptor=transcribir) -> bool:
    """Lleva una grabación hasta la etapa `lista`. Devuelve True si terminó."""
    g = db.obtener(con, id_)
    carpeta = carpeta_de(cfg, g)
    db.actualizar(con, g["id"], carpeta=str(carpeta), intentos=g["intentos"] + 1, error=None)
    try:
        if g["etapa"] == db.PENDIENTE:
            origen = Path(g["ruta"])
            if not origen.is_file():
                raise FileNotFoundError(f"El audio ya no está en {origen}")
            log.info("%s: transcribiendo %s", g["id"], g["nombre"])
            segmentos, duracion = transcriptor(origen, cfg.idioma, cfg.whisper_modelo)
            if not segmentos:
                raise ValueError("El audio no contiene voz reconocible")
            guardar_transcripcion(carpeta, g, segmentos, duracion, False, cfg)
            db.actualizar(con, g["id"], etapa=db.TRANSCRITA, duracion=duracion)
            g = db.obtener(con, g["id"])

        if g["etapa"] == db.TRANSCRITA:
            if cfg.refinar:
                log.info("%s: corrigiendo la transcripción con Claude", g["id"])
                glosario = cfg.glosario.read_text(encoding="utf-8") if cfg.glosario.is_file() else ""
                segmentos, uso = claude.refinar(leer_segmentos(carpeta), glosario)
                guardar_transcripcion(carpeta, g, segmentos, g["duracion"], True, cfg)
                db.registrar_uso(con, g["id"], "refinado", cfg.modelo, uso)
            db.actualizar(con, g["id"], etapa=db.REFINADA)
            g = db.obtener(con, g["id"])

        if g["etapa"] == db.REFINADA:
            disponibles = cargar_plantillas(cfg.carpeta_plantillas)
            hechas = {f["plantilla"] for f in con.execute(
                "SELECT plantilla FROM analisis WHERE grabacion_id = ?", (g["id"],))}
            for pid in cfg.plantillas_auto:
                if pid not in disponibles:
                    log.warning("La plantilla «%s» no existe; se omite.", pid)
                elif pid not in hechas:
                    analizar(cfg, con, claude, g, disponibles[pid])
            db.actualizar(con, g["id"], etapa=db.LISTA, intentos=0)
        return True
    except ErrorClaude as e:
        # Un fallo definitivo (clave inválida, petición rechazada) agota los intentos.
        campos = {"error": str(e)} if e.reintentable else {"error": str(e), "intentos": cfg.max_intentos}
        db.actualizar(con, g["id"], **campos)
        log.error("%s: %s", g["id"], e)
    except Exception as e:  # una grabación con problemas no detiene las demás
        db.actualizar(con, g["id"], error=f"{type(e).__name__}: {e}")
        log.error("%s: %s: %s", g["id"], type(e).__name__, e)
    return False


def procesar_pendientes(cfg: Config, con: sqlite3.Connection, claude: ClienteClaude,
                        transcriptor=transcribir) -> tuple[int, int]:
    """Procesa en orden cronológico todo lo que no está listo. Devuelve (listas, con error)."""
    pendientes = con.execute(
        "SELECT id FROM grabaciones WHERE etapa != ? AND intentos < ? ORDER BY mtime",
        (db.LISTA, cfg.max_intentos),
    ).fetchall()
    listas = sum(procesar(cfg, con, claude, f["id"], transcriptor) for f in pendientes)
    return listas, len(pendientes) - listas
