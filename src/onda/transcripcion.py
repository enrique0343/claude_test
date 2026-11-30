"""Voz a texto local con Whisper (faster-whisper) y formato de la transcripción.

La API de Claude no recibe audio. Whisper produce el borrador con marcas de
tiempo en el propio equipo y Claude lo corrige después (ver claude.py).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

_modelos: dict[str, object] = {}


@dataclass
class Segmento:
    inicio: float
    fin: float
    texto: str            # versión vigente (corregida por Claude si se refinó)
    original: str = ""    # borrador de Whisper, se conserva para auditoría

    def a_dict(self) -> dict:
        return asdict(self)


def transcribir(ruta: Path, idioma: str | None, modelo: str) -> tuple[list[Segmento], float]:
    """Devuelve los segmentos y la duración del audio en segundos."""
    from faster_whisper import WhisperModel  # importación diferida: carga pesada

    if modelo not in _modelos:
        _modelos[modelo] = WhisperModel(modelo, device="auto", compute_type="int8")
    segmentos, info = _modelos[modelo].transcribe(
        str(ruta), language=idioma, vad_filter=True, condition_on_previous_text=False
    )
    resultado = [
        Segmento(round(s.start, 2), round(s.end, 2), s.text.strip(), s.text.strip())
        for s in segmentos
        if s.text.strip()
    ]
    return resultado, float(info.duration)


def marca(segundos: float) -> str:
    s = int(segundos)
    h, m, s = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def a_texto(segmentos: list[Segmento], ventana: float = 60.0) -> str:
    """Agrupa los segmentos en párrafos de ~un minuto, cada uno con su marca de tiempo."""
    parrafos: list[str] = []
    actual: list[str] = []
    inicio = 0.0
    for s in segmentos:
        if actual and s.inicio - inicio >= ventana:
            parrafos.append(f"[{marca(inicio)}] " + " ".join(actual))
            actual = []
        if not actual:
            inicio = s.inicio
        actual.append(s.texto)
    if actual:
        parrafos.append(f"[{marca(inicio)}] " + " ".join(actual))
    return "\n\n".join(parrafos)
