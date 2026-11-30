"""Pruebas del flujo con Whisper y Claude simulados. No requieren red ni clave."""

import json
import os
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from onda import db, flujo, ingesta
from onda.claude import ClienteClaude, ErrorClaude
from onda.config import Config
from onda.plantillas import cargar as cargar_plantillas
from onda.transcripcion import Segmento, a_texto, marca


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "audio").mkdir()
    return Config(
        carpeta_audio=tmp_path / "audio", biblioteca=tmp_path / "biblioteca", idioma="es",
        whisper_modelo="prueba", modelo="claude-opus-5-5", refinar=True,
        plantillas_auto=("resumen-ejecutivo", "puntos-de-mejora"),
        espera_estable=20, max_intentos=3, fallbacks=True,
    )


def audio(cfg, nombre, contenido=b"audio", antiguedad=60):
    ruta = cfg.carpeta_audio / nombre
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(contenido)
    t = time.time() - antiguedad
    os.utime(ruta, (t, t))
    return ruta


def whisper_falso(ruta, idioma, modelo):
    return [Segmento(0, 5, "ola a todos", "ola a todos"), Segmento(70, 75, "revisemos el almasen", "revisemos el almasen")], 75.0


class ClaudeFalso:
    def __init__(self, fallo=None):
        self.fallo = fallo
        self.analisis = []

    def refinar(self, segmentos, glosario=""):
        if self.fallo:
            raise self.fallo
        return [replace(s, texto=s.texto.replace("ola", "Hola").replace("almasen", "almacén")) for s in segmentos], \
            {"entrada": 10, "salida": 5, "cache_lectura": 0, "cache_escritura": 0}

    def analizar(self, segmentos, plantilla, titulo, fecha, duracion):
        self.analisis.append(plantilla.id)
        return f"# {plantilla.nombre}\n", {"entrada": 100, "salida": 50, "cache_lectura": 0, "cache_escritura": 0}


def test_escaneo_ignora_incompletos_y_duplicados(cfg):
    con = db.conectar(cfg.db)
    audio(cfg, "reunion.ogg", b"uno")
    audio(cfg, "sub/visita.mp3", b"dos")
    audio(cfg, "copia.ogg", b"uno")                 # mismo contenido
    audio(cfg, "descarga.ogg.part", b"tres")        # descarga en curso
    audio(cfg, "reciente.ogg", b"cuatro", antiguedad=0)  # aún se escribe
    audio(cfg, "notas.txt", b"cinco")
    audio(cfg, "vacio.ogg", b"")
    assert len(ingesta.escanear(con, cfg.carpeta_audio, 20)) == 2
    assert ingesta.escanear(con, cfg.carpeta_audio, 20) == []
    assert con.execute("SELECT COUNT(*) FROM grabaciones").fetchone()[0] == 2


def test_escaneo_sin_carpeta(cfg):
    with pytest.raises(FileNotFoundError):
        ingesta.escanear(db.conectar(cfg.db), cfg.carpeta_audio / "no-existe")


def test_flujo_completo(cfg):
    con = db.conectar(cfg.db)
    audio(cfg, "Reunión Almacén.ogg")
    (id_,) = ingesta.escanear(con, cfg.carpeta_audio, 20)
    claude = ClaudeFalso()
    assert flujo.procesar_pendientes(cfg, con, claude, whisper_falso) == (1, 0)

    g = db.obtener(con, id_)
    assert g["etapa"] == db.LISTA and g["error"] is None and g["duracion"] == 75.0
    carpeta = Path(g["carpeta"])
    assert "reunion-almacen" in carpeta.name
    datos = json.loads((carpeta / "transcripcion.json").read_text(encoding="utf-8"))
    assert datos["corregida_por"] == "claude-opus-5-5"
    assert datos["segmentos"][1] == {"inicio": 70, "fin": 75, "texto": "revisemos el almacén", "original": "revisemos el almasen"}
    md = (carpeta / "transcripcion.md").read_text(encoding="utf-8")
    assert "[00:00] Hola a todos" in md and "[01:10] revisemos el almacén" in md
    assert (carpeta / "analisis" / "resumen-ejecutivo.md").is_file()
    assert (carpeta / "analisis" / "puntos-de-mejora.md").is_file()
    assert con.execute("SELECT COUNT(*) FROM uso").fetchone()[0] == 3
    # Segunda pasada: nada que hacer.
    assert flujo.procesar_pendientes(cfg, con, claude, whisper_falso) == (0, 0)
    assert claude.analisis == ["resumen-ejecutivo", "puntos-de-mejora"]


def test_reanuda_sin_repetir_la_transcripcion(cfg):
    con = db.conectar(cfg.db)
    audio(cfg, "a.ogg")
    (id_,) = ingesta.escanear(con, cfg.carpeta_audio, 20)
    assert flujo.procesar_pendientes(cfg, con, ClaudeFalso(ErrorClaude("sin red", True)), whisper_falso) == (0, 1)
    g = db.obtener(con, id_)
    assert g["etapa"] == db.TRANSCRITA and g["error"] == "sin red" and g["intentos"] == 1

    def no_debe_llamarse(*a):
        raise AssertionError("se repitió la transcripción")

    assert flujo.procesar_pendientes(cfg, con, ClaudeFalso(), no_debe_llamarse) == (1, 0)
    assert db.obtener(con, id_)["etapa"] == db.LISTA


def test_error_definitivo_agota_intentos(cfg):
    con = db.conectar(cfg.db)
    audio(cfg, "a.ogg")
    (id_,) = ingesta.escanear(con, cfg.carpeta_audio, 20)
    flujo.procesar_pendientes(cfg, con, ClaudeFalso(ErrorClaude("clave inválida", False)), whisper_falso)
    assert db.obtener(con, id_)["intentos"] == cfg.max_intentos
    assert flujo.procesar_pendientes(cfg, con, ClaudeFalso(), whisper_falso) == (0, 0)


def test_un_audio_danado_no_detiene_los_demas(cfg):
    con = db.conectar(cfg.db)
    audio(cfg, "a-danado.ogg", b"x", antiguedad=120)
    audio(cfg, "b-bueno.ogg", b"y")
    ingesta.escanear(con, cfg.carpeta_audio, 20)

    def whisper(ruta, idioma, modelo):
        if "danado" in ruta.name:
            raise ValueError("formato inválido")
        return whisper_falso(ruta, idioma, modelo)

    assert flujo.procesar_pendientes(cfg, con, ClaudeFalso(), whisper) == (1, 1)


def test_candado_impide_dos_procesos(cfg):
    with flujo.candado(cfg.biblioteca):
        with pytest.raises(RuntimeError):
            with flujo.candado(cfg.biblioteca):
                pass


def _cliente(respuestas):
    """ClienteClaude cuyo _llamar devuelve respuestas preparadas."""
    c = ClienteClaude("claude-opus-5-5", cliente=object())
    cola = list(respuestas)

    def llamar(sistema, contenido, **kw):
        r = cola.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, {"entrada": 1, "salida": 1, "cache_lectura": 0, "cache_escritura": 0}

    c._llamar = llamar
    return c


SEGS = [Segmento(0, 1, "ola", "ola"), Segmento(1, 2, "mundo", "mundo")]


def test_refinar_aplica_correcciones():
    c = _cliente([json.dumps({"segmentos": [{"id": 0, "texto": "Hola"}, {"id": 1, "texto": "mundo."}]})])
    resultado, uso = c.refinar(SEGS)
    assert [(s.texto, s.original, s.inicio) for s in resultado] == [("Hola", "ola", 0), ("mundo.", "mundo", 1)]
    assert uso["entrada"] == 1


@pytest.mark.parametrize("respuesta", [
    json.dumps({"segmentos": [{"id": 0, "texto": "Hola mundo"}]}),          # fusionó segmentos
    json.dumps({"segmentos": [{"id": 0, "texto": "Hola"}, {"id": 7, "texto": "x"}]}),  # ID ajeno
    json.dumps({"segmentos": [{"id": 0, "texto": "Hola"}, {"id": 1, "texto": " "}]}),  # borró texto
    "esto no es JSON",
    ErrorClaude("declinó", False, True),
])
def test_refinar_conserva_el_borrador_si_la_respuesta_no_cuadra(respuesta):
    resultado, _ = _cliente([respuesta]).refinar(SEGS)
    assert [s.texto for s in resultado] == ["ola", "mundo"]


def test_refinar_propaga_fallos_de_conexion():
    with pytest.raises(ErrorClaude):
        _cliente([ErrorClaude("sin red", True)]).refinar(SEGS)


def test_peticion_a_la_api(monkeypatch):
    """Verifica la forma de la petición que sale hacia el SDK."""
    capturado = {}

    class Flujo:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return SimpleNamespace(
                stop_reason="end_turn", content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text="# Doc")],
                usage=SimpleNamespace(input_tokens=5, output_tokens=7, cache_read_input_tokens=3, cache_creation_input_tokens=None))

    def stream(**kw):
        capturado.update(kw)
        return Flujo()

    sdk = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    c = ClienteClaude("claude-opus-5-5", cliente=sdk)
    plantilla = cargar_plantillas()["resumen-ejecutivo"]
    texto, uso = c.analizar(SEGS, plantilla, "a.ogg", "30/11/2026", "00:02")
    assert texto == "# Doc\n" and uso == {"entrada": 5, "salida": 7, "cache_lectura": 3, "cache_escritura": 0}
    assert capturado["model"] == "claude-opus-5-5" and capturado["fallbacks"] == "default"
    assert capturado["output_config"] == {"effort": "high"}
    bloques = capturado["messages"][0]["content"]
    assert "[00:00] ola mundo" in bloques[0]["text"] and bloques[0]["cache_control"] == {"type": "ephemeral"}
    assert "Resumen ejecutivo" in bloques[1]["text"]


def test_plantillas_incluidas_y_propias(tmp_path):
    incluidas = cargar_plantillas()
    assert {"resumen-ejecutivo", "puntos-de-mejora", "acta-de-reunion", "seguimiento-de-tareas"} <= set(incluidas)
    (tmp_path / "mia.md").write_text("---\nid: resumen-ejecutivo\nnombre: Mío\n---\nHaz esto.", encoding="utf-8")
    (tmp_path / "libre.md").write_text("Sin encabezado.", encoding="utf-8")
    todas = cargar_plantillas(tmp_path)
    assert todas["resumen-ejecutivo"].nombre == "Mío" and todas["libre"].instrucciones == "Sin encabezado."


def test_formato_de_tiempos():
    assert marca(75) == "01:15" and marca(3725) == "1:02:05"
    assert a_texto([Segmento(0, 1, "a"), Segmento(30, 31, "b"), Segmento(61, 62, "c")]) == "[00:00] a b\n\n[01:01] c"
