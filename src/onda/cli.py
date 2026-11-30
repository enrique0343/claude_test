"""Línea de comandos de Onda."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

from . import __version__, db, flujo, ingesta
from .claude import ClienteClaude, ErrorClaude
from .config import Config, cargar
from .plantillas import cargar as cargar_plantillas
from .transcripcion import marca

log = logging.getLogger("onda")

# Precios por millón de tokens (entrada, salida), solo para estimar el costo en `onda costos`.
# Verifique los vigentes en https://platform.claude.com/docs/en/about-claude/pricing
PRECIOS = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0),
           "claude-haiku-5-5": (0.10, 0.50), "claude-fable-5-2": (8.0, 40.0)}


def _claude(cfg: Config) -> ClienteClaude:
    if not os.environ.get("ANTHROPIC_API_KEY") and not os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        sys.exit("Falta ANTHROPIC_API_KEY. Copie .env.example como .env y coloque la clave.")
    return ClienteClaude(cfg.modelo, cfg.fallbacks)


def _grabacion(con, id_: str):
    g = db.obtener(con, id_)
    if not g:
        sys.exit(f"No hay una grabación única con el ID «{id_}». Use `onda listar`.")
    return g


def cmd_verificar(cfg: Config, args) -> int:
    fallas = 0

    def linea(ok: bool, texto: str) -> None:
        nonlocal fallas
        fallas += not ok
        print(("  OK     " if ok else "  FALLA  ") + texto)

    linea(cfg.carpeta_audio.is_dir(), f"Carpeta de audio: {cfg.carpeta_audio}")
    try:
        cfg.biblioteca.mkdir(parents=True, exist_ok=True)
        linea(os.access(cfg.biblioteca, os.W_OK), f"Biblioteca con permiso de escritura: {cfg.biblioteca}")
    except OSError as e:
        linea(False, f"Biblioteca: {e}")
    try:
        import faster_whisper  # noqa: F401
        linea(True, f"Whisper local disponible (modelo {cfg.whisper_modelo})")
    except ImportError:
        linea(False, "Whisper local: instale las dependencias con `pip install -e .`")
    plantillas = cargar_plantillas(cfg.carpeta_plantillas)
    faltan = [p for p in cfg.plantillas_auto if p not in plantillas]
    linea(not faltan, "Plantillas automáticas: " + (", ".join(cfg.plantillas_auto) or "ninguna")
          + (f" (no existen: {', '.join(faltan)})" if faltan else ""))
    tiene_clave = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    linea(tiene_clave, "Clave ANTHROPIC_API_KEY configurada")
    if tiene_clave and args.api:
        try:
            ClienteClaude(cfg.modelo, cfg.fallbacks).probar()
            linea(True, f"Conexión con la API de Claude ({cfg.modelo})")
        except ErrorClaude as e:
            linea(False, f"API de Claude: {e}")
    return 1 if fallas else 0


def cmd_escanear(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    nuevos = ingesta.escanear(con, cfg.carpeta_audio, cfg.espera_estable)
    print(f"{len(nuevos)} grabación(es) nueva(s) registradas.")
    return 0


def cmd_importar(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    ruta = Path(args.archivo).expanduser().resolve()
    if not ruta.is_file():
        sys.exit(f"No existe el archivo: {ruta}")
    id_ = ingesta.registrar(con, ruta)
    print(f"Registrada con ID {id_}." if id_ else "Ese audio ya estaba registrado.")
    return 0


def _ciclo(cfg: Config, con, claude) -> tuple[int, int]:
    ingesta.escanear(con, cfg.carpeta_audio, cfg.espera_estable)
    return flujo.procesar_pendientes(cfg, con, claude)


def cmd_procesar(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    claude = _claude(cfg)
    with flujo.candado(cfg.biblioteca):
        if args.reintentar:
            with con:
                con.execute("UPDATE grabaciones SET intentos = 0 WHERE etapa != ?", (db.LISTA,))
        if args.id:
            g = _grabacion(con, args.id)
            db.actualizar(con, g["id"], intentos=0)
            ok = flujo.procesar(cfg, con, claude, g["id"])
            listas, errores = int(ok), int(not ok)
        else:
            listas, errores = _ciclo(cfg, con, claude)
    print(f"{listas} lista(s), {errores} con error. Biblioteca: {cfg.biblioteca}")
    return 1 if errores else 0


def cmd_vigilar(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    claude = _claude(cfg)
    with flujo.candado(cfg.biblioteca):
        log.info("Vigilando %s cada %d s. Ctrl+C para detener.", cfg.carpeta_audio, args.intervalo)
        try:
            while True:
                try:
                    _ciclo(cfg, con, claude)
                except FileNotFoundError as e:
                    log.warning("%s", e)  # p. ej. disco externo desconectado: se reintenta
                except Exception:
                    log.exception("Fallo en el ciclo de vigilancia; se reintenta en el siguiente.")
                time.sleep(args.intervalo)
        except KeyboardInterrupt:
            print("\nVigilancia detenida.")
            return 0


def cmd_listar(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    filas = con.execute("SELECT * FROM grabaciones ORDER BY mtime DESC").fetchall()
    if not filas:
        print("Aún no hay grabaciones registradas. Ejecute `onda procesar`.")
        return 0
    print(f"{'ID':<13}{'FECHA':<12}{'DURACIÓN':<10}{'ETAPA':<12}ARCHIVO")
    for g in filas:
        fecha = time.strftime("%d/%m/%Y", time.localtime(g["mtime"]))
        dur = marca(g["duracion"]) if g["duracion"] else "-"
        etapa = g["etapa"] + ("*" if g["error"] else "")
        print(f"{g['id']:<13}{fecha:<12}{dur:<10}{etapa:<12}{g['nombre']}")
        if g["error"]:
            print(f"{'':<13}* error (intento {g['intentos']}/{cfg.max_intentos}): {g['error']}")
    return 0


def cmd_mostrar(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    g = _grabacion(con, args.id)
    if g["etapa"] == db.PENDIENTE:
        sys.exit("Esa grabación todavía no se ha transcrito.")
    carpeta = flujo.carpeta_de(cfg, g)
    ruta = carpeta / "analisis" / f"{args.plantilla}.md" if args.plantilla else carpeta / "transcripcion.md"
    if not ruta.is_file():
        sys.exit(f"No existe {ruta}")
    print(ruta.read_text(encoding="utf-8"))
    return 0


def cmd_analizar(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    g = _grabacion(con, args.id)
    if g["etapa"] == db.PENDIENTE:
        sys.exit("Esa grabación todavía no se ha transcrito. Ejecute `onda procesar` primero.")
    plantillas = cargar_plantillas(cfg.carpeta_plantillas)
    elegidas = list(plantillas) if args.todas else args.plantilla
    if not elegidas:
        sys.exit("Indique --plantilla ID (puede repetirse) o --todas. Vea `onda plantillas`.")
    for pid in elegidas:
        if pid not in plantillas:
            sys.exit(f"No existe la plantilla «{pid}». Vea `onda plantillas`.")
    claude = _claude(cfg)
    try:
        for pid in elegidas:
            print(flujo.analizar(cfg, con, claude, g, plantillas[pid]))
    except ErrorClaude as e:
        sys.exit(f"Error: {e}")
    return 0


def cmd_plantillas(cfg: Config, args) -> int:
    for p in cargar_plantillas(cfg.carpeta_plantillas).values():
        auto = " (automática)" if p.id in cfg.plantillas_auto else ""
        print(f"{p.id}{auto}\n    {p.nombre}. {p.descripcion}")
    print(f"\nPlantillas propias: coloque archivos .md en {cfg.carpeta_plantillas}")
    return 0


def cmd_costos(cfg: Config, args) -> int:
    con = db.conectar(cfg.db)
    filas = con.execute(
        "SELECT modelo, SUM(entrada) e, SUM(salida) s, SUM(cache_lectura) cl, SUM(cache_escritura) ce,"
        " COUNT(DISTINCT grabacion_id) n FROM uso GROUP BY modelo").fetchall()
    if not filas:
        print("Aún no hay consumo registrado.")
        return 0
    for f in filas:
        print(f"{f['modelo']}: {f['n']} grabación(es), entrada {f['e']:,}, salida {f['s']:,}, "
              f"caché leída {f['cl']:,}, caché escrita {f['ce']:,} tokens")
        if f["modelo"] in PRECIOS:
            pe, ps = PRECIOS[f["modelo"]]
            usd = (f["e"] * pe + f["s"] * ps + f["cl"] * pe * 0.1 + f["ce"] * pe * 1.25) / 1e6
            print(f"    Costo estimado: USD {usd:.2f} (referencial; confirme en la consola de Anthropic)")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="onda", description=__doc__)
    p.add_argument("--version", action="version", version=f"onda {__version__}")
    p.add_argument("-v", "--detalle", action="store_true", help="muestra más información de diagnóstico")
    sub = p.add_subparsers(dest="comando", required=True)

    s = sub.add_parser("verificar", help="comprueba carpetas, dependencias y clave")
    s.add_argument("--api", action="store_true", help="hace además una llamada de prueba a Claude")
    s.set_defaults(f=cmd_verificar)
    sub.add_parser("escanear", help="registra los audios nuevos sin procesarlos").set_defaults(f=cmd_escanear)
    s = sub.add_parser("importar", help="registra un audio que está fuera de la carpeta vigilada")
    s.add_argument("archivo")
    s.set_defaults(f=cmd_importar)
    s = sub.add_parser("procesar", help="escanea y procesa todo lo pendiente")
    s.add_argument("--id", help="procesa solo esta grabación")
    s.add_argument("--reintentar", action="store_true", help="reinicia los intentos de las que quedaron en error")
    s.set_defaults(f=cmd_procesar)
    s = sub.add_parser("vigilar", help="queda en ejecución y procesa cada grabación que llegue")
    s.add_argument("--intervalo", type=int, default=30, help="segundos entre revisiones (30)")
    s.set_defaults(f=cmd_vigilar)
    sub.add_parser("listar", help="muestra las grabaciones y su etapa").set_defaults(f=cmd_listar)
    s = sub.add_parser("mostrar", help="imprime la transcripción o un análisis")
    s.add_argument("id")
    s.add_argument("--plantilla", help="ID del análisis a mostrar")
    s.set_defaults(f=cmd_mostrar)
    s = sub.add_parser("analizar", help="genera o regenera análisis de una grabación")
    s.add_argument("id")
    s.add_argument("--plantilla", action="append", help="ID de plantilla; puede repetirse")
    s.add_argument("--todas", action="store_true", help="aplica todas las plantillas")
    s.set_defaults(f=cmd_analizar)
    sub.add_parser("plantillas", help="lista las plantillas disponibles").set_defaults(f=cmd_plantillas)
    sub.add_parser("costos", help="resume el consumo de la API de Claude").set_defaults(f=cmd_costos)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.detalle else logging.INFO,
                        format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    if not args.detalle:
        for ruidoso in ("httpx", "httpx2", "anthropic", "faster_whisper"):
            logging.getLogger(ruidoso).setLevel(logging.WARNING)
    try:
        return args.f(cargar(), args)
    except (FileNotFoundError, RuntimeError) as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    sys.exit(main())
