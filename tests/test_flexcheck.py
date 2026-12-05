"""Zeitraum-Prüfung, Namenskürzung und die Einbindung in Abruf und Erzeugung (synthetische Daten, kein Netzwerk)."""
import datetime as dt
from pathlib import Path

import pytest

from app import flex, flexcheck, runner, settings as st, workflow


def flex_xml(statements, name="Test Kunde", extra_attrs="", decl=""):
    """statements: Liste (accountId, fromDate, toDate)."""
    parts = []
    for acct, fd, td in statements:
        parts.append(f'<FlexStatement accountId="{acct}" fromDate="{fd}" toDate="{td}" period="Custom" whenGenerated="20261205;120000">'
                     f'<AccountInformation accountId="{acct}" name="{name}" {extra_attrs}/></FlexStatement>')
    return (f'{decl}<FlexQueryResponse queryName="q" type="AF"><FlexStatements count="{len(parts)}">'
            + "".join(parts) + "</FlexStatements></FlexQueryResponse>")


FULL = ("U1", "20250101", "20251231")


# ---------------------------------------------------------------- Zeitraum lesen

@pytest.mark.parametrize("fd,td", [("20250101", "20251231"), ("2025-01-01", "2025-12-31"),
                                   ("20250101;000000", "20251231;235959"), ("2025-01-01, 00:00:00", "2025-12-31 23:59:59")])
def test_read_statements_date_formats(fd, td):
    [p] = flexcheck.read_statements(flex_xml([("U1", fd, td)]))
    assert (p.account_id, p.from_date, p.to_date, p.period) == ("U1", dt.date(2025, 1, 1), dt.date(2025, 12, 31), "Custom")


def test_read_statements_multiple_and_garbage():
    ps = flexcheck.read_statements(flex_xml([FULL, ("U2", "20250601", "20251231")]))
    assert [p.account_id for p in ps] == ["U1", "U2"]
    assert flexcheck.read_statements("kein xml") == []
    assert flexcheck.read_statements(flex_xml([FULL], decl='<!DOCTYPE x [<!ENTITY a "b">]>')) == []
    [p] = flexcheck.read_statements('<FlexQueryResponse><FlexStatements><FlexStatement accountId="U1" fromDate="x"/></FlexStatements></FlexQueryResponse>')
    assert p.from_date is None and p.to_date is None


def test_coverage_cases():
    today = dt.date(2026, 12, 5)
    chk = lambda fd, td, y=2025: flexcheck.check_year_coverage(flex_xml([("U1", fd, td)]), y, today)
    assert chk("20250101", "20251231") == []
    assert chk("20250101", "20261204") == []  # über das Jahr hinaus ist ok
    assert chk("20240101", "20261204") == []
    assert len(chk("20261204", "20261204")) == 1  # nur ein Tag
    assert len(chk("20250301", "20251231")) == 1  # Teiljahr, Beginn
    assert len(chk("20250101", "20250930")) == 1  # Teiljahr, Ende
    # laufendes Jahr: bis (fast) heute reicht
    assert chk("20261201".replace("1201", "0101"), "20261204", 2026) == []
    assert len(chk("20260101", "20260630", 2026)) == 1


def test_coverage_multiple_statements_reports_bad_one():
    bad = flexcheck.check_year_coverage(flex_xml([FULL, ("U2", "20261204", "20261204")]), 2025, dt.date(2026, 12, 5))
    assert [p.account_id for p in bad] == ["U2"]


def test_period_label_and_unknown():
    assert flexcheck.period_label(flexcheck.read_statements(flex_xml([FULL]))) == "01.01.2025–31.12.2025"
    assert flexcheck.period_label([]) is None


# ---------------------------------------------------------------- Abruf-Job

def _settings_with_query():
    return {"flex_token": "TOK-123", "flex_queries": [{"name": "Konto", "query_id": "1"}], "tool_repo": "x"}


def _fake_ibkr(monkeypatch, statement_xml):
    def fake_get(url):
        if "SendRequest" in url:
            return "<FlexStatementResponse><Status>Success</Status><ReferenceCode>R1</ReferenceCode></FlexStatementResponse>"
        return statement_xml
    monkeypatch.setattr(flex, "_default_http_get", fake_get)


def test_fetch_one_day_aborts_and_stores_nothing(monkeypatch):
    _fake_ibkr(monkeypatch, flex_xml([("U9", "20261204", "20261204")]))
    logs = []
    ok = workflow.job_flex(_settings_with_query(), 2025)(type("J", (), {"log": logs.append})())
    assert ok is False
    text = "\n".join(logs)
    assert "Angefragt: 01.01.2025–31.12.2025 / Geliefert: 04.12.2026–04.12.2026" in text
    assert "IBKR hat den Zeitraum 04.12.2026–04.12.2026" in text and "nicht das Steuerjahr 2025" in text
    assert "Lieferkonfiguration" in text and "01.01.–31.12.2025" in text
    assert not st.UPLOAD_DIR.exists() or list(st.UPLOAD_DIR.glob("*.xml")) == []


def test_fetch_full_year_saves(monkeypatch):
    _fake_ibkr(monkeypatch, flex_xml([("U9", "20250101", "20261204")]))
    logs = []
    assert workflow.job_flex(_settings_with_query(), 2025)(type("J", (), {"log": logs.append})()) is True
    assert (st.UPLOAD_DIR / "flex_2025_Konto.xml").is_file()
    assert any("Geliefert: 01.01.2025–04.12.2026" in l for l in logs)


# ---------------------------------------------------------------- Erzeugen

def test_generate_skips_file_with_wrong_period(monkeypatch, tmp_path):
    st.UPLOAD_DIR.mkdir(parents=True)
    bad = st.UPLOAD_DIR / "bad.xml"
    good = st.UPLOAD_DIR / "good.xml"
    bad.write_text(flex_xml([("U9", "20261204", "20261204")]), encoding="utf-8")
    good.write_text(flex_xml([("U1", "20250101", "20251231")]), encoding="utf-8")
    calls = []

    def fake_run(cmd, cwd, log, redact=()):
        calls.append(cmd)
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"%PDF")
        return 0
    monkeypatch.setattr(runner, "run_streaming", fake_run)
    logs, results = [], []
    ok = workflow.generate({"tool_repo": str(tmp_path)}, 2025, [bad, good], logs.append, results)
    assert ok is False
    assert len(calls) == 1 and str(good) in calls[0]
    text = "\n".join(logs)
    assert "bad.xml übersprungen" in text and "Konto U9" in text and "04.12.2026–04.12.2026" in text
    assert [r["name"] for r in results] == ["Steuerauszug_U1_2025.pdf"]


# ---------------------------------------------------------------- Namen kürzen

JOINT = "Max Egloff and Michelle G Bruggemann"
LONG_SINGLE = "Maximilian Bartholomaeus Wolfgangamadeus Hohenzollern-Sigmaringen-Grossmann"


def _names(data):
    return flexcheck._parse(data)  # nur Wohlgeformtheit


def _attrs(data, attr="name"):
    import xml.etree.ElementTree as ET
    return [e.get(attr) for e in ET.fromstring(data).iter("AccountInformation")]


def test_short_name_no_change_returns_same_bytes():
    data = flex_xml([FULL], name="Max Muster").encode()
    new, changes = flexcheck.shorten_account_names(data)
    assert new is data and changes == []


def test_joint_account_cut_at_and():
    data = flex_xml([FULL], name=JOINT).encode()
    new, changes = flexcheck.shorten_account_names(data)
    assert _attrs(new) == ["Max Egloff"]
    assert changes == [("name", JOINT, "Max Egloff")]
    # nur der Attributwert ändert sich
    assert new.replace(b'name="Max Egloff"', f'name="{JOINT}"'.encode()) == data


def test_last_name_attribute_joint_and_case_insensitive():
    data = flex_xml([FULL], name="X", extra_attrs='firstName="Max" lastName="Egloff AND Michelle G Bruggemann"').encode()
    new, changes = flexcheck.shorten_account_names(data)
    assert _attrs(new, "lastName") == ["Egloff"] and _attrs(new, "firstName") == ["Max"]
    assert [c[0] for c in changes] == ["lastName"]


def test_very_long_single_name_truncated_to_limits():
    data = flex_xml([FULL], name=LONG_SINGLE).encode()
    new, changes = flexcheck.shorten_account_names(data)
    first, rest = _attrs(new)[0].split(" ", 1)
    assert len(first) <= 30 and len(rest) <= 30 and changes
    # Wortgrenze: nur ganze Wörter im Nachnamen, wenn möglich
    assert rest == "Bartholomaeus Wolfgangamadeus"


def test_very_long_unbroken_token():
    data = flex_xml([FULL], name="A" * 50).encode()
    new, _ = flexcheck.shorten_account_names(data)
    assert _attrs(new) == ["A" * 30]


def test_tool_split_limits_hold_after_shortening():
    for nm in (JOINT, LONG_SINGLE, "B" * 80, "Vorname " + "C" * 70, "Hans Meier and Sohn and Tochter"):
        new, _ = flexcheck.shorten_account_names(flex_xml([FULL], name=nm).encode())
        value = _attrs(new)[0]
        parts = value.split()
        first, last = (parts[0], " ".join(parts[1:])) if len(parts) > 1 else (None, value)
        assert (first is None or len(first) <= 30) and len(last) <= 30, value


def test_special_characters_roundtrip():
    nm = "Jürg Müller &amp; Söhne AG &lt;Zürich&gt; and Anna Bäumli-Ünsal"
    data = flex_xml([FULL], name=nm, extra_attrs='note="a &amp; b"').encode("utf-8")
    new, changes = flexcheck.shorten_account_names(data)
    assert changes[0][1] == "Jürg Müller & Söhne AG <Zürich> and Anna Bäumli-Ünsal"
    assert b'note="a &amp; b"' in new
    assert b"&amp;" in new and b"&lt;" in new and b"&gt;" in new  # im neuen Wert korrekt escaped
    assert flexcheck._parse(new)[0]
    # Der neue Wert ist ohne " and " und passt in die Limits
    first, rest = _attrs(new)[0].split(" ", 1)
    assert "Anna" not in rest and len(rest) <= 30


def test_special_characters_value_only_amp_cut():
    new, _ = flexcheck.shorten_account_names(flex_xml([FULL], name="Müller &amp; Co and Y").encode())
    assert _attrs(new) == ["Müller & Co"] and b'name="M\xc3\xbcller &amp; Co"' in new


def test_multiple_account_information_and_single_quotes():
    xml = ('<FlexQueryResponse><FlexStatements>'
           f"<FlexStatement accountId='U1' fromDate='20250101' toDate='20251231'><AccountInformation accountId='U1' name='{JOINT}'/></FlexStatement>"
           f'<FlexStatement accountId="U2"><AccountInformation accountId="U2" name="Kurz"/></FlexStatement>'
           "</FlexStatements></FlexQueryResponse>").encode()
    new, changes = flexcheck.shorten_account_names(xml)
    assert _attrs(new) == ["Max Egloff", "Kurz"] and len(changes) == 1
    assert b"name='Max Egloff'" in new


def test_utf16_with_bom_preserved():
    text = '<?xml version="1.0" encoding="UTF-16"?>\n' + flex_xml([FULL], name=JOINT)
    data = text.encode("utf-16")
    new, changes = flexcheck.shorten_account_names(data)
    assert changes and new[:2] == data[:2]
    assert "Max Egloff" in new.decode("utf-16") and JOINT not in new.decode("utf-16")


def test_dtd_file_is_left_alone():
    data = flex_xml([FULL], name=JOINT, decl='<!DOCTYPE x [<!ENTITY a "b">]>').encode()
    assert flexcheck.shorten_account_names(data) == (data, [])


def test_generate_uses_copy_original_unchanged_and_copy_deleted(monkeypatch, tmp_path):
    st.UPLOAD_DIR.mkdir(parents=True)
    f = st.UPLOAD_DIR / "joint.xml"
    original = flex_xml([FULL], name=JOINT).encode()
    f.write_bytes(original)
    seen = {}

    def fake_run(cmd, cwd, log, redact=()):
        used = Path(cmd[cmd.index("--importer") - 1])
        seen["path"] = used
        seen["content"] = used.read_bytes()
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"%PDF")
        return 0
    monkeypatch.setattr(runner, "run_streaming", fake_run)
    logs, results = [], []
    assert workflow.generate({"tool_repo": str(tmp_path)}, 2025, [f], logs.append, results) is True
    assert seen["path"] != f and st.DATA_DIR / "work" / "tmp" in seen["path"].parents
    assert _attrs(seen["content"]) == ["Max Egloff"]
    assert not seen["path"].exists() and not seen["path"].parent.exists()
    assert f.read_bytes() == original
    assert any(l.startswith("Hinweis: Kontoinhaber-Name für den Steuerauszug gekürzt: "
                            f"'{JOINT}' → 'Max Egloff' (Gemeinschaftskonto bzw. Höchstlänge 30 Zeichen") for l in logs)


def test_generate_short_name_uses_original(monkeypatch, tmp_path):
    st.UPLOAD_DIR.mkdir(parents=True)
    f = st.UPLOAD_DIR / "ok.xml"
    f.write_bytes(flex_xml([FULL], name="Max Muster").encode())
    used = []

    def fake_run(cmd, cwd, log, redact=()):
        used.append(Path(cmd[cmd.index("--importer") - 1]))
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"%PDF")
        return 0
    monkeypatch.setattr(runner, "run_streaming", fake_run)
    logs = []
    assert workflow.generate({"tool_repo": str(tmp_path)}, 2025, [f], logs.append, []) is True
    assert used == [f] and not any("gekürzt" in l for l in logs)
    assert not (st.DATA_DIR / "work" / "tmp").exists()


def test_copy_deleted_even_if_tool_fails(monkeypatch, tmp_path):
    st.UPLOAD_DIR.mkdir(parents=True)
    f = st.UPLOAD_DIR / "joint.xml"
    f.write_bytes(flex_xml([FULL], name=JOINT).encode())
    monkeypatch.setattr(runner, "run_streaming", lambda *a, **k: 1)
    assert workflow.generate({"tool_repo": str(tmp_path)}, 2025, [f], lambda s: None, []) is False
    tmp_root = st.DATA_DIR / "work" / "tmp"
    assert not tmp_root.exists() or list(tmp_root.iterdir()) == []




def test_files_api_lists_period(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    st.UPLOAD_DIR.mkdir(parents=True)
    (st.UPLOAD_DIR / "a.xml").write_text(flex_xml([("U1", "20261204", "20261204")]), encoding="utf-8")
    (st.UPLOAD_DIR / "b.xml").write_text("<FlexQueryResponse/>", encoding="utf-8")
    rows = {r["name"]: r for r in TestClient(main.app).get("/api/files").json()}
    assert rows["a.xml"]["period"] == "04.12.2026–04.12.2026"
    assert rows["b.xml"]["period"] is None
