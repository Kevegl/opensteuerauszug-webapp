"""Prüfungen und Aufbereitung von Flex-XML-Dateien (netzwerkfrei, nur Standardbibliothek).

* ``read_statements``: liest alle FlexStatement-Elemente (Konto und Zeitraum).
* ``check_year_coverage``: prüft, ob der gelieferte Zeitraum das Steuerjahr ganz abdeckt.
* ``shorten_account_names``: kürzt Namensattribute in AccountInformation auf die Limits des Steuerauszug-Formats
  (rein textuell, alles andere bleibt bytegleich).

Es wird nie ein DTD/Entity zugelassen (kein Entity-Expansion-Risiko).
"""
from __future__ import annotations

import codecs
import datetime as dt
import re
from dataclasses import dataclass
from xml.parsers import expat

NAME_LIMIT = 30  # FirstName/LastName im eCH-0196-Modell des Tools (StringConstraints max_length=30)
NAME_ATTRS = ("firstName", "lastName", "name", "accountHolderName")
# Bei laufendem Jahr liefert IBKR höchstens bis zum letzten Handelstag (Wochenende, Feiertage)
CURRENT_YEAR_TOLERANCE_DAYS = 5

_DATE_RE = re.compile(r"^\s*(\d{4})-?(\d{2})-?(\d{2})")


class _ForbiddenDtd(Exception):
    pass


@dataclass
class FlexPeriod:
    account_id: str | None
    from_date: dt.date | None
    to_date: dt.date | None
    period: str | None = None


def parse_flex_date(value: str | None) -> dt.date | None:
    """yyyyMMdd, yyyy-MM-dd, auch mit angehängter Zeit (';' oder ',' oder Leerzeichen)."""
    if not value:
        return None
    m = _DATE_RE.match(value)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def read_statements(data: bytes | str) -> list[FlexPeriod]:
    """Alle FlexStatement-Elemente. Leere Liste bei ungültigem oder unerlaubtem XML (DTD/Entity)."""
    return _parse(data)[1]


def _parse(data: bytes | str) -> tuple[bool, list[FlexPeriod]]:
    """(sicher und wohlgeformt, FlexStatements)."""
    out: list[FlexPeriod] = []

    def forbid(*_a):
        raise _ForbiddenDtd()

    def start(name, attrs):
        if name == "FlexStatement":
            out.append(FlexPeriod(
                attrs.get("accountId"), parse_flex_date(attrs.get("fromDate")),
                parse_flex_date(attrs.get("toDate")), attrs.get("period")))

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = forbid
    parser.EntityDeclHandler = forbid
    parser.StartElementHandler = start
    try:
        parser.Parse(data, True)
    except (_ForbiddenDtd, expat.ExpatError):
        return False, []
    return True, out


def read_statements_file(path) -> list[FlexPeriod]:
    try:
        with open(path, "rb") as fh:
            return read_statements(fh.read())
    except OSError:
        return []


def fmt_date(d: dt.date | None) -> str:
    return d.strftime("%d.%m.%Y") if d else "?"


def format_period(p: FlexPeriod) -> str:
    return f"{fmt_date(p.from_date)}–{fmt_date(p.to_date)}"


def period_label(statements: list[FlexPeriod]) -> str | None:
    """Kurztext für die Dateiliste, z. B. '01.01.2025–31.12.2025' (mehrere Konten: alle, durch '; ')."""
    labels = [format_period(s) for s in statements if s.from_date or s.to_date]
    if not labels:
        return None
    uniq = list(dict.fromkeys(labels))
    return "; ".join(uniq)


def covers_year(p: FlexPeriod, year: int, today: dt.date | None = None) -> bool:
    """True, wenn der Zeitraum das Steuerjahr ganz abdeckt. Unbekannter Zeitraum gilt als nicht prüfbar (True)."""
    if p.from_date is None or p.to_date is None:
        return True
    today = today or dt.date.today()
    need_end = dt.date(year, 12, 31)
    if year == today.year:
        need_end = today - dt.timedelta(days=CURRENT_YEAR_TOLERANCE_DAYS)
    return p.from_date <= dt.date(year, 1, 1) and p.to_date >= need_end


def year_mismatch_message(p: FlexPeriod, year: int) -> str:
    acct = f" (Konto {p.account_id})" if p.account_id else ""
    return (f"IBKR hat den Zeitraum {format_period(p)}{acct} geliefert, nicht das Steuerjahr {year}. "
            f"IBKR übernimmt den Zeitraum aus der Flex Query. Bitte in der Flex Query (Bearbeiten → "
            f"Lieferkonfiguration/Zeitraum) einen Zeitraum wählen, der das ganze Jahr {year} umfasst, "
            f"oder die Query im Portal manuell mit dem Zeitraum 01.01.–31.12.{year} ausführen und die Datei hochladen.")


def file_mismatch_message(p: FlexPeriod, year: int) -> str:
    acct = f" Konto {p.account_id}:" if p.account_id else ""
    return (f"{acct} Die Datei enthält den Zeitraum {format_period(p)}, das Steuerjahr {year} ist nicht vollständig "
            f"abgedeckt. Bitte die Query im Portal mit dem Zeitraum 01.01.–31.12.{year} ausführen und die Datei neu "
            f"hochladen (oder den Zeitraum in der Flex Query anpassen und neu abrufen).").strip()


def check_year_coverage(data: bytes | str, year: int, today: dt.date | None = None) -> list[FlexPeriod]:
    """Gibt die FlexStatements zurück, die das Steuerjahr nicht abdecken (leer = alles ok oder nicht prüfbar)."""
    return [p for p in read_statements(data) if not covers_year(p, year, today)]


# ---------------------------------------------------------------- Namen kürzen

_TAG_RE = re.compile(r"<AccountInformation\b(?:\"[^\"]*\"|'[^']*'|[^>\"'])*>")
_ATTR_RE = re.compile(r"""(\s+)([A-Za-z_][\w:.-]*)(\s*=\s*)("[^"]*"|'[^']*')""")
_AND_RE = re.compile(r"\s+and\s+", re.I)
_REF_RE = re.compile(r"&(#x[0-9A-Fa-f]+|#[0-9]+|amp|lt|gt|quot|apos);")
_NAMED = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}


def _unescape(s: str) -> str:
    def rep(m):
        ref = m.group(1)
        if ref in _NAMED:
            return _NAMED[ref]
        try:
            return chr(int(ref[2:], 16) if ref[1] in "xX" else int(ref[1:]))
        except (ValueError, OverflowError):
            return m.group(0)
    return _REF_RE.sub(rep, s)


def _escape_attr(s: str, quote: str) -> str:
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return s.replace(quote, "&quot;" if quote == '"' else "&apos;")


def _cut_words(s: str, limit: int = NAME_LIMIT) -> str:
    if len(s) <= limit:
        return s
    idx = s.rfind(" ", 1, limit + 1)  # Wortgrenze, falls möglich
    return s[:idx].rstrip() if idx > 0 else s[:limit]


def _and_cut(s: str) -> str:
    head = _AND_RE.split(s.strip(), maxsplit=1)[0].strip()
    return head or s.strip()


def shorten_name_value(attr: str, value: str) -> str:
    """Bringt einen Namenswert auf die Tool-Limits (je ≤ 30 Zeichen für Vor- und Nachname). Unverändert, wenn ok."""
    if attr in ("firstName", "lastName"):
        new = _and_cut(value) if _AND_RE.search(value.strip()) else value
        return _cut_words(new.strip()) if len(new.strip()) > NAME_LIMIT else new
    # name / accountHolderName: das Tool teilt an Leerzeichen in Vorname (erstes Wort) und Nachname (Rest)
    parts = value.strip().split()
    if not parts:
        return value
    had_and = bool(_AND_RE.search(value.strip()))
    new = _and_cut(value) if had_and else value
    parts = new.split()
    first, rest = (parts[0], " ".join(parts[1:])) if len(parts) > 1 else (None, new.strip())
    too_long = (first is not None and len(first) > NAME_LIMIT) or len(rest) > NAME_LIMIT
    if not had_and and not too_long:
        return value
    if first is not None:
        return f"{first[:NAME_LIMIT]} {_cut_words(rest)}" if rest else first[:NAME_LIMIT]
    return _cut_words(rest) if len(rest) > NAME_LIMIT else rest


def _decode(data: bytes) -> tuple[str, str, bytes] | None:
    """(Text, Codec, BOM). None, wenn nicht sicher dekodierbar."""
    bom = b""
    codec = "utf-8"
    if data.startswith(codecs.BOM_UTF8):
        bom, codec = codecs.BOM_UTF8, "utf-8"
    elif data.startswith(codecs.BOM_UTF16_LE):
        bom, codec = codecs.BOM_UTF16_LE, "utf-16-le"
    elif data.startswith(codecs.BOM_UTF16_BE):
        bom, codec = codecs.BOM_UTF16_BE, "utf-16-be"
    else:
        m = re.match(rb"""<\?xml[^>]*encoding\s*=\s*["']([A-Za-z0-9._-]+)["']""", data)
        if m:
            codec = m.group(1).decode("ascii").lower()
    try:
        codecs.lookup(codec)
        return data[len(bom):].decode(codec), codec, bom
    except (LookupError, UnicodeDecodeError):
        return None


def shorten_account_names(data: bytes) -> tuple[bytes, list[tuple[str, str, str]]]:
    """Kürzt Namensattribute in AccountInformation. Rückgabe: (neue Bytes, [(Attribut, alt, neu)]).

    Ohne nötige Änderung kommen die Originalbytes unverändert zurück. Es wird nur der Attributwert ersetzt.
    """
    if not _parse(data)[0]:  # unerlaubtes DTD/Entity oder kein wohlgeformtes XML: nichts anfassen
        return data, []
    dec = _decode(data)
    if dec is None:
        return data, []
    text, codec, bom = dec
    changes: list[tuple[str, str, str]] = []

    def fix_tag(tm: re.Match) -> str:
        tag = tm.group(0)

        def fix_attr(am: re.Match) -> str:
            ws, name, eq, quoted = am.groups()
            if name not in NAME_ATTRS:
                return am.group(0)
            quote = quoted[0]
            old = _unescape(quoted[1:-1])
            new = shorten_name_value(name, old)
            if new == old:
                return am.group(0)
            changes.append((name, old, new))
            return f"{ws}{name}{eq}{quote}{_escape_attr(new, quote)}{quote}"

        return _ATTR_RE.sub(fix_attr, tag)

    new_text = _TAG_RE.sub(fix_tag, text)
    if not changes:
        return data, []
    try:
        return bom + new_text.encode(codec), changes
    except UnicodeEncodeError:
        return data, []
