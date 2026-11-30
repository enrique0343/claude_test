"""Registro en SQLite: qué grabaciones existen, en qué etapa están y qué costó cada una."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

# Etapas en orden. Una grabación con error conserva la última etapa completada
# en `etapa`, de modo que el reintento continúa donde quedó.
PENDIENTE, TRANSCRITA, REFINADA, LISTA = "pendiente", "transcrita", "refinada", "lista"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS grabaciones (
    id            TEXT PRIMARY KEY,
    sha256        TEXT NOT NULL UNIQUE,
    ruta          TEXT NOT NULL,
    nombre        TEXT NOT NULL,
    tamano        INTEGER NOT NULL,
    mtime         REAL NOT NULL,
    duracion      REAL,
    etapa         TEXT NOT NULL DEFAULT 'pendiente',
    error         TEXT,
    intentos      INTEGER NOT NULL DEFAULT 0,
    carpeta       TEXT,
    detectada_en  TEXT NOT NULL,
    actualizada_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS analisis (
    grabacion_id TEXT NOT NULL REFERENCES grabaciones(id),
    plantilla    TEXT NOT NULL,
    modelo       TEXT NOT NULL,
    ruta         TEXT NOT NULL,
    generado_en  TEXT NOT NULL,
    PRIMARY KEY (grabacion_id, plantilla)
);
CREATE TABLE IF NOT EXISTS uso (
    grabacion_id   TEXT NOT NULL,
    etapa          TEXT NOT NULL,
    modelo         TEXT NOT NULL,
    entrada        INTEGER NOT NULL,
    salida         INTEGER NOT NULL,
    cache_lectura  INTEGER NOT NULL,
    cache_escritura INTEGER NOT NULL,
    fecha          TEXT NOT NULL
);
"""


def ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def conectar(ruta: Path) -> sqlite3.Connection:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ruta, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(ESQUEMA)
    return con


def actualizar(con: sqlite3.Connection, id_: str, **campos) -> None:
    campos["actualizada_en"] = ahora()
    asignaciones = ", ".join(f"{c} = ?" for c in campos)
    with con:
        con.execute(f"UPDATE grabaciones SET {asignaciones} WHERE id = ?", (*campos.values(), id_))


def obtener(con: sqlite3.Connection, id_: str) -> sqlite3.Row | None:
    """Acepta el ID completo o un prefijo inequívoco."""
    filas = con.execute("SELECT * FROM grabaciones WHERE id LIKE ?", (id_ + "%",)).fetchall()
    return filas[0] if len(filas) == 1 else None


def registrar_uso(con: sqlite3.Connection, id_: str, etapa: str, modelo: str, uso: dict) -> None:
    with con:
        con.execute(
            "INSERT INTO uso VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (id_, etapa, modelo, uso.get("entrada", 0), uso.get("salida", 0),
             uso.get("cache_lectura", 0), uso.get("cache_escritura", 0), ahora()),
        )
