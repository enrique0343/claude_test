"""Plantillas de análisis: archivos Markdown con un encabezado de metadatos.

Se cargan las incluidas en el paquete y después las de `<biblioteca>/plantillas/`.
Una plantilla propia con el mismo `id` sustituye a la incluida.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

INCLUIDAS = Path(__file__).parent / "plantillas"


@dataclass(frozen=True)
class Plantilla:
    id: str
    nombre: str
    descripcion: str
    esfuerzo: str
    instrucciones: str


def leer(ruta: Path) -> Plantilla:
    texto = ruta.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    cuerpo = texto
    if texto.startswith("---"):
        _, cabecera, cuerpo = texto.split("---", 2)
        for linea in cabecera.strip().splitlines():
            if ":" in linea:
                clave, valor = linea.split(":", 1)
                meta[clave.strip()] = valor.strip()
    if not cuerpo.strip():
        raise ValueError(f"La plantilla {ruta.name} no tiene instrucciones")
    return Plantilla(
        id=meta.get("id", ruta.stem),
        nombre=meta.get("nombre", ruta.stem),
        descripcion=meta.get("descripcion", ""),
        esfuerzo=meta.get("esfuerzo", "high"),
        instrucciones=cuerpo.strip(),
    )


def cargar(carpeta_usuario: Path | None = None) -> dict[str, Plantilla]:
    plantillas: dict[str, Plantilla] = {}
    for carpeta in (INCLUIDAS, carpeta_usuario):
        if carpeta and carpeta.is_dir():
            for ruta in sorted(carpeta.glob("*.md")):
                p = leer(ruta)
                plantillas[p.id] = p
    return plantillas
