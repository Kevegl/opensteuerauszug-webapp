"""Job-Abläufe: Kursliste, Flex-Abruf, Steuerauszug, Alles automatisch."""
from __future__ import annotations

import datetime as dt
import re
import shutil
import tempfile
from pathlib import Path
from typing import Callable

from . import flex, flexcheck, kursliste, runner
from . import settings as st

Log = Callable[[str], None]
FILENAME_RE = re.compile(r"^[A-Za-z0-9._ -]+\.xml$")


def upload_files() -> list[Path]:
    if not st.UPLOAD_DIR.is_dir():
        return []
    return sorted(st.UPLOAD_DIR.glob("*.xml"), key=lambda p: p.stat().st_mtime, reverse=True)


def ensure_kursliste(settings: dict, year: int, log: Log) -> bool:
    repo = settings["tool_repo"]
    if kursliste.is_available(repo, year):
        log(f"Kursliste {year} ist vorhanden.")
        return True
    log(f"Kursliste {year} fehlt, starte Download.")
    return kursliste.download(repo, year, log)


def fetch_flex_all(settings: dict, year: int, log: Log, job_results: list[dict] | None = None) -> list[Path]:
    token = settings.get("flex_token", "")
    queries = settings.get("flex_queries", [])
    if not token:
        raise RuntimeError("Kein Flex-Token gespeichert.")
    if not queries:
        raise RuntimeError("Keine Flex-Query-IDs gespeichert.")
    st.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for q in queries:
        log(f"--- Flex-Abruf: {q['name']} ---")
        body = flex.fetch_statement(token, q["query_id"], year, log=log)
        statements = flexcheck.read_statements(body)
        delivered = flexcheck.period_label(statements) or "unbekannt"
        log(f"Angefragt: {flexcheck.fmt_date(dt.date(year, 1, 1))}–{flexcheck.fmt_date(dt.date(year, 12, 31))} / "
            f"Geliefert: {delivered}")
        bad = [p for p in statements if not flexcheck.covers_year(p, year)]
        if bad:
            raise flex.FlexError(flexcheck.year_mismatch_message(bad[0], year))
        name = f"flex_{year}_{runner.safe_name(q['name'])}.xml"
        path = st.UPLOAD_DIR / name
        path.write_text(body, encoding="utf-8")
        log(f"Gespeichert: {name}")
        saved.append(path)
    return saved


def prepare_input(f: Path, log: Log, tmp_root: Path | None = None) -> tuple[Path, Path | None]:
    """Gibt (Eingabedatei, temporärer Ordner) zurück. Nur wenn Namen gekürzt werden müssen, entsteht eine Kopie."""
    try:
        data = f.read_bytes()
    except OSError:
        return f, None
    new, changes = flexcheck.shorten_account_names(data)
    if not changes:
        return f, None
    root = tmp_root or (st.DATA_DIR / "work" / "tmp")
    root.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="flex_", dir=root))
    try:
        tmp = tmp_dir / f.name
        tmp.write_bytes(new)
    except OSError:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return f, None
    for _attr, old, shortened in changes:
        log(f"Hinweis: Kontoinhaber-Name für den Steuerauszug gekürzt: '{old}' → '{shortened}' "
            f"(Gemeinschaftskonto bzw. Höchstlänge {flexcheck.NAME_LIMIT} Zeichen des Steuerauszug-Formats).")
    return tmp, tmp_dir


def _read(f: Path) -> bytes:
    try:
        return f.read_bytes()
    except OSError:
        return b""


def generate(settings: dict, year: int, files: list[Path], log: Log, results: list[dict]) -> bool:
    repo = settings["tool_repo"]
    if not files:
        log("FEHLER: Keine XML-Dateien ausgewählt.")
        return False
    out_dir = st.OUTPUT_DIR / str(year)
    out_dir.mkdir(parents=True, exist_ok=True)
    all_ok = True
    for f in files:
        base = runner.output_basename(f, year)
        pdf = out_dir / f"{base}.pdf"
        xml = out_dir / f"{base}.xml"
        log(f"=== Erzeuge Steuerauszug für {f.name} -> {pdf.name} ===")
        bad = flexcheck.check_year_coverage(_read(f), year)
        if bad:
            all_ok = False
            for p in bad:
                log("FEHLER: " + f.name + " übersprungen. " + flexcheck.file_mismatch_message(p, year))
            continue
        tool_in, tmp_dir = prepare_input(f, log)
        try:
            cmd = runner.build_steuerauszug_cmd(repo, tool_in, year, pdf, xml)
            code = runner.run_streaming(cmd, repo, log)
        finally:
            if tmp_dir is not None:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        if code == 0 and pdf.exists():
            log(f"OK: {pdf.name}")
            results.append({"year": year, "name": pdf.name, "ok": True})
            if xml.exists():
                results.append({"year": year, "name": xml.name, "ok": True})
        else:
            all_ok = False
            log(f"FEHLER: Lauf für {f.name} fehlgeschlagen (Exit-Code {code}).")
    return all_ok


def resolve_selected(names: list[str] | None) -> list[Path]:
    """Dateinamen aus der UI auf Uploads abbilden (nur Basisnamen, kein Pfad-Traversal)."""
    if not names:
        return upload_files()
    out = []
    for n in names:
        if Path(n).name != n or not FILENAME_RE.match(n):
            continue
        p = st.UPLOAD_DIR / n
        if p.is_file():
            out.append(p)
    return out


def job_kursliste(settings: dict, year: int):
    def run(job):
        return kursliste.download(settings["tool_repo"], year, job.log)
    return run


def job_flex(settings: dict, year: int):
    def run(job):
        try:
            fetch_flex_all(settings, year, job.log)
        except (flex.FlexError, RuntimeError) as exc:
            job.log(f"FEHLER: {exc}")
            return False
        return True
    return run


def job_generate(settings: dict, year: int, files: list[Path]):
    def run(job):
        if not ensure_kursliste(settings, year, job.log):
            job.log(f"FEHLER: Ohne Kursliste {year} kann kein Steuerauszug erzeugt werden.")
            return False
        return generate(settings, year, files, job.log, job.results)
    return run


def job_all(settings: dict, year: int):
    def run(job):
        job.log("Schritt 1/3: Kursliste prüfen")
        if not ensure_kursliste(settings, year, job.log):
            return False
        job.log("Schritt 2/3: Flex-Daten abrufen")
        try:
            files = fetch_flex_all(settings, year, job.log)
        except (flex.FlexError, RuntimeError) as exc:
            job.log(f"FEHLER: {exc}")
            return False
        job.log("Schritt 3/3: Steuerauszüge erzeugen")
        return generate(settings, year, files, job.log, job.results)
    return run


def history() -> list[dict]:
    items = []
    if st.OUTPUT_DIR.is_dir():
        for ydir in sorted(st.OUTPUT_DIR.iterdir(), reverse=True):
            if ydir.is_dir() and ydir.name.isdigit():
                files = [
                    {"name": f.name, "size": f.stat().st_size, "mtime": f.stat().st_mtime}
                    for f in sorted(ydir.iterdir()) if f.is_file()
                ]
                items.append({"year": int(ydir.name), "files": files})
    return items
