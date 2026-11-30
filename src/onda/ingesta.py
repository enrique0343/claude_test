"""Detección de grabaciones nuevas en la carpeta de Plaude Archiver."""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
from pathlib import Path

from . import db

log = logging.getLogger("onda")

EXTENSIONES = {".ogg", ".opus", ".mp3", ".wav", ".m4a", ".flac", ".webm", ".mp4", ".aac"}


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def registrar(con: sqlite3.Connection, ruta: Path) -> str | None:
    """Registra un audio. Devuelve su ID si es nuevo, None si ya se conocía."""
    info = ruta.stat()
    huella = sha256(ruta)
    existente = con.execute("SELECT id, ruta FROM grabaciones WHERE sha256 = ?", (huella,)).fetchone()
    if existente:
        # Mismo contenido en otra ubicación o con otro nombre: se actualiza la ruta.
        if existente["ruta"] != str(ruta):
            db.actualizar(con, existente["id"], ruta=str(ruta), tamano=info.st_size, mtime=info.st_mtime)
        return None
    id_ = huella[:12]
    with con:
        con.execute(
            "INSERT INTO grabaciones (id, sha256, ruta, nombre, tamano, mtime, detectada_en, actualizada_en)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (id_, huella, str(ruta), ruta.name, info.st_size, info.st_mtime, db.ahora(), db.ahora()),
        )
    return id_


def escanear(con: sqlite3.Connection, carpeta: Path, espera_estable: int = 20) -> list[str]:
    """Recorre la carpeta (con subcarpetas) y registra los audios completos y nuevos.

    Un archivo ilegible o a medio descargar no detiene la revisión de los demás.
    """
    if not carpeta.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de audio: {carpeta}")
    conocidos = {
        (f["ruta"], f["tamano"], f["mtime"])
        for f in con.execute("SELECT ruta, tamano, mtime FROM grabaciones")
    }
    nuevos: list[str] = []
    for ruta in sorted(carpeta.rglob("*")):
        if ruta.name.startswith(".") or ruta.suffix.lower() not in EXTENSIONES:
            continue  # incluye las descargas en curso (.part, .crdownload, .tmp)
        try:
            info = ruta.stat()
            if not ruta.is_file() or info.st_size == 0:
                continue
            if (str(ruta), info.st_size, info.st_mtime) in conocidos:
                continue
            if time.time() - info.st_mtime < espera_estable:
                log.info("En espera (aún se está escribiendo): %s", ruta.name)
                continue
            id_ = registrar(con, ruta)
            if id_:
                log.info("Nueva grabación %s: %s", id_, ruta.name)
                nuevos.append(id_)
        except OSError as e:
            log.warning("No se pudo leer %s: %s", ruta, e)
    return nuevos
