"""Anleitung in der Oberfläche: Dialoge, "?"-Knöpfe und Abschnittsliste (README und UI dürfen nicht auseinanderlaufen)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = (ROOT / "static" / "index.html").read_text(encoding="utf-8")


def _dialog(dialog_id):
    m = re.search(rf'<dialog id="{dialog_id}".*?</dialog>', INDEX, re.S)
    assert m, dialog_id
    return m.group(0)


def test_both_dialogs_and_buttons_exist():
    for dialog_id, button_id in (("help-ibkr", "help-btn-ibkr"), ("help-flex", "help-btn-flex")):
        assert f'<dialog id="{dialog_id}"' in INDEX
        btn = re.search(rf'<button[^>]*id="{button_id}"[^>]*>', INDEX).group(0)
        assert 'type="button"' in btn and f'data-help="{dialog_id}"' in btn and 'aria-label="Anleitung:' in btn
        assert "data-help-close" in _dialog(dialog_id)


def test_external_links_are_safe():
    for tag in re.findall(r'<a [^>]*target="_blank"[^>]*>', _dialog("help-ibkr") + _dialog("help-flex")):
        assert 'rel="noopener noreferrer"' in tag


def test_ibkr_dialog_lists_same_sections_as_readme():
    readme = (ROOT / "README.de.md").read_text(encoding="utf-8")
    line = next(l for l in readme.splitlines() if l.startswith("2. Sections aktivieren"))
    expected = [x.strip(" .") for x in line.split(":", 1)[1].split(",")]
    assert len(expected) == 8
    ul = re.search(r'<ul class="help-sections".*?</ul>', _dialog("help-ibkr"), re.S).group(0)
    assert re.findall(r"<li>(.*?)</li>", ul) == expected


def test_dialogs_explain_period_must_cover_tax_year():
    ibkr, flex = _dialog("help-ibkr"), _dialog("help-flex")
    assert "ganze Steuerjahr abdeckt" in ibkr and "nicht zuverlässig" in ibkr
    assert "beim automatischen Abruf setzt die App das Steuerjahr" not in ibkr
    assert "bricht sie mit einem Hinweis ab" in flex
    assert "Der Zeitraum ist beliebig" not in INDEX
    for name in ("README.md", "README.de.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "any (it is overridden" not in text and "beliebig (wird beim automatischen" not in text
