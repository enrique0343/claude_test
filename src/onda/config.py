"""Configuración leída de variables de entorno y de un archivo .env opcional."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def cargar_env(ruta: Path = Path(".env")) -> None:
    """Carga pares CLAVE=valor sin pisar variables que ya existen en el entorno."""
    if not ruta.is_file():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        os.environ.setdefault(clave.strip(), valor.strip().strip("\"'"))


@dataclass(frozen=True)
class Config:
    carpeta_audio: Path
    biblioteca: Path
    idioma: str | None
    whisper_modelo: str
    modelo: str
    refinar: bool
    plantillas_auto: tuple[str, ...]
    espera_estable: int
    max_intentos: int
    fallbacks: bool

    @property
    def db(self) -> Path:
        return self.biblioteca / "onda.db"

    @property
    def carpeta_grabaciones(self) -> Path:
        return self.biblioteca / "grabaciones"

    @property
    def carpeta_plantillas(self) -> Path:
        return self.biblioteca / "plantillas"

    @property
    def glosario(self) -> Path:
        return self.biblioteca / "glosario.txt"


def _ruta(nombre: str, defecto: str) -> Path:
    return Path(os.environ.get(nombre) or defecto).expanduser()


def _si(nombre: str, defecto: str) -> bool:
    return (os.environ.get(nombre) or defecto).strip().lower() in {"1", "true", "si", "sí"}


def cargar() -> Config:
    cargar_env()
    plantillas = os.environ.get("ONDA_PLANTILLAS", "resumen-ejecutivo,puntos-de-mejora")
    return Config(
        carpeta_audio=_ruta("ONDA_CARPETA_AUDIO", "~/Downloads/Plaude Recordings"),
        biblioteca=_ruta("ONDA_BIBLIOTECA", "~/Documents/Onda Biblioteca"),
        idioma=(os.environ.get("ONDA_IDIOMA", "es").strip() or None),
        whisper_modelo=os.environ.get("ONDA_WHISPER_MODELO") or "large-v3-turbo",
        modelo=os.environ.get("ONDA_MODELO") or "claude-opus-5-5",
        refinar=_si("ONDA_REFINAR", "1"),
        plantillas_auto=tuple(p.strip() for p in plantillas.split(",") if p.strip()),
        espera_estable=int(os.environ.get("ONDA_ESPERA_ESTABLE") or 20),
        max_intentos=int(os.environ.get("ONDA_MAX_INTENTOS") or 3),
        fallbacks=_si("ONDA_FALLBACKS", "1"),
    )
