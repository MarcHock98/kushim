"""API der Karte „Entwicklungsauftrag“ (P7 Stufe 2): src/kushim/api/werkstatt_api.py."""
import json
import threading

import pytest

from kushim.api import werkstatt_api as wa
from kushim.api.protocol import ApiCore, new_token
from kushim.safety import killswitch
from kushim.stage import auftrag as a

TOKEN = new_token()
AID = "a1b2c3d4e5f6"
OK = {"titel": "Simulation Doppelstern", "art": "simulation",
      "ziel": "Eine Simulation zweier Sterne mit Massenverlust (GEHEIMWORT-ZIEL).",
      "abnahme": ["Die Simulation läuft im Fenster", "Punkt GEHEIMWORT-ABNAHME"]}


def make(tmp_path, audit=True):
    store = a.AuftragStore()
    store.put({"id": AID, **OK})
    log = []
    core = ApiCore(TOKEN)
    wa.register_werkstatt(core, store, tmp_path, audit=(lambda e, d: log.append((e, d))) if audit else None)
    return core, store, log


def rejected(log):
    """Nur abgewiesene Versuche im Audit: (Code, Form der id), nie Inhalt."""
    assert all(e == "werkstatt" and d.startswith("ui abgewiesen ") for e, d in log), log
    assert "GEHEIMWORT" not in repr(log) and "Doppelstern" not in repr(log)
    return [tuple(d.split(" ")[2:]) for _, d in log]


def call(core, type_, **m):
    return json.loads(core.handle(json.dumps({"token": TOKEN, "type": type_, **m})))


def decide(core, store, choice="annehmen", aid=AID, **over):
    item = store.get(aid)
    msg = {"id": aid, "hash": item["hash"] if item else "0" * 64, "entscheidung": choice, "confirm": True, **over}
    return call(core, "werkstatt.decide", **msg)


def test_get_returns_the_exact_text_hash_and_status(tmp_path):
    core, store, _ = make(tmp_path)
    r = call(core, "werkstatt.get")
    assert r["ok"] and len(r["auftraege"]) == 1
    item = r["auftraege"][0]
    assert item == {"id": AID, **OK, "hash": a.digest({"id": AID, **OK}), "status": "offen"}
    assert json.loads(core.handle(json.dumps({"token": "falsch" * 8, "type": "werkstatt.get"}))) == {"ok": False, "error": "unauthorized"}


def test_accept_writes_the_data_file_atomically_sets_status_and_audits_without_content(tmp_path):
    core, store, log = make(tmp_path)
    r = decide(core, store)
    # Werkstatt-Verdrahtung: dazu das Startergebnis (hier ohne Claude bzw. ohne Sperrregeln in tmp_path: nicht gestartet)
    assert {k: v for k, v in r.items() if k != "start"} == {"ok": True, "status": "angenommen", "id": AID}
    assert r["start"]["gestartet"] is False and r["start"]["fehler"] in ("claude_fehlt", "settings")
    path = tmp_path / "run" / "werkstatt" / AID / "auftrag.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert {k: data[k] for k in ("id", "titel", "ziel", "art", "abnahme")} == {"id": AID, **OK}
    assert data["status"] == "angenommen" and data["hash"] == a.digest({"id": AID, **OK}) and data["version"] == 1
    assert [p.name for p in path.parent.iterdir()] == ["auftrag.json"]                 # keine Temp-Datei übrig
    assert store.get(AID)["status"] == "angenommen"
    assert call(core, "werkstatt.get")["auftraege"][0]["status"] == "angenommen"
    assert log == [("werkstatt", f"ui angenommen {AID}")]
    assert "GEHEIMWORT" not in json.dumps(log) and "Doppelstern" not in json.dumps(log)
    assert decide(core, store) == {"ok": False, "error": "already"}                    # nur einmal


def test_reject_discards_and_writes_nothing(tmp_path):
    core, store, log = make(tmp_path)
    assert decide(core, store, "ablehnen") == {"ok": True, "status": "abgelehnt", "id": AID}
    assert store.items() == [] and not (tmp_path / "run" / "werkstatt").exists()
    assert log == [("werkstatt", f"ui abgelehnt {AID}")]
    assert call(core, "werkstatt.get")["auftraege"] == []
    assert decide(core, store, "ablehnen") == {"ok": False, "error": "none"}


def test_hash_binds_to_the_exact_text(tmp_path):
    core, store, log = make(tmp_path)
    for bad in ("0" * 64, a.digest({"id": AID, **OK, "titel": "anders"}), "", "x" * 500, "ä" * 64):
        assert decide(core, store, hash=bad) == {"ok": False, "error": "stale"}
    assert decide(core, store, "ablehnen", hash="0" * 64) == {"ok": False, "error": "stale"}
    assert store.get(AID)["status"] == "offen" and not (tmp_path / "run").exists()
    assert rejected(log) == [("stale", "id:gueltig")] * 6


def test_confirm_is_required_for_every_decision(tmp_path):
    core, store, log = make(tmp_path)
    for over in ({"confirm": False}, {"confirm": "true"}, {"confirm": 1}, {"confirm": None}):
        assert decide(core, store, **over) == {"ok": False, "error": "confirm_required"}
        assert decide(core, store, "ablehnen", **over) == {"ok": False, "error": "confirm_required"}
    msg = {"id": AID, "hash": store.get(AID)["hash"], "entscheidung": "annehmen"}
    assert call(core, "werkstatt.decide", **msg) == {"ok": False, "error": "confirm_required"}
    assert store.get(AID)["status"] == "offen" and not (tmp_path / "run").exists()
    assert rejected(log) == [("confirm_required", "id:gueltig")] * 9


def test_bad_requests_wrong_ids_and_paths(tmp_path):
    core, store, log = make(tmp_path)
    for choice in ("ja", "Annehmen", "", None, True, "allow"):
        assert decide(core, store, entscheidung=choice) == {"ok": False, "error": "bad_request"}
    assert decide(core, store, hash=5) == {"ok": False, "error": "bad_request"}
    assert call(core, "werkstatt.decide", hash="0" * 64, entscheidung="annehmen", confirm=True) == {"ok": False, "error": "bad_request"}
    for bad_id in ("../../evil", "..\\..\\evil", "ABCDEFGH12", "abc", "a" * 17, "a1b2c3d4/x", "a1b2c3d4e5f6\n",
                   "C:\\x\\a1b2c3d4", "a1b2c3d4e5f6.json", "%2e%2e%2fa1b2"):
        assert decide(core, store, aid=bad_id) == {"ok": False, "error": "bad_id"}
    assert decide(core, store, aid="ffffffffffff") == {"ok": False, "error": "none"}
    assert not (tmp_path / "run").exists()
    assert rejected(log) == ([("bad_request", "id:gueltig")] * 7 + [("bad_request", "id:fehlt")]
                             + [("bad_id", "id:ungueltig")] * 10 + [("none", "id:gueltig")])
    for bad_id in ("../x1234567", "a", "A1234567"):
        with pytest.raises(wa.ApiError):
            wa.auftrag_path(tmp_path, bad_id)
    assert wa.auftrag_path(tmp_path, AID) == (tmp_path / "run" / "werkstatt" / AID / "auftrag.json").resolve()


def test_kill_switch_blocks_every_decision_and_clears_open_proposals(tmp_path):
    core, store, log = make(tmp_path)
    killswitch.trigger(tmp_path)
    assert decide(core, store) == {"ok": False, "error": "kill"}
    assert decide(core, store, "ablehnen") == {"ok": False, "error": "kill"}
    assert store.get(AID)["status"] == "offen" and not (tmp_path / "run" / "werkstatt").exists()
    assert call(core, "werkstatt.get") == {"ok": True, "auftraege": []}
    assert store.items() == []                                                         # fail-closed: offene verworfen
    killswitch.clear(tmp_path)
    assert call(core, "werkstatt.get") == {"ok": True, "auftraege": []}                # kommen nicht wieder
    assert rejected(log) == [("kill", "id:gueltig")] * 2


def test_existing_file_or_write_error_keeps_the_proposal_open(tmp_path, monkeypatch):
    core, store, log = make(tmp_path)
    target = tmp_path / "run" / "werkstatt" / AID / "auftrag.json"
    target.parent.mkdir(parents=True)
    target.write_text("alt", encoding="utf-8")
    assert decide(core, store) == {"ok": False, "error": "not_saved"}
    assert target.read_text(encoding="utf-8") == "alt" and store.get(AID)["status"] == "offen"
    target.unlink()

    def boom(*args, **kw):
        raise OSError("voll")
    monkeypatch.setattr(wa.os, "replace", boom)
    assert decide(core, store) == {"ok": False, "error": "not_saved"}
    assert not target.exists() and list(target.parent.iterdir()) == []                # Temp-Datei aufgeräumt
    assert store.get(AID)["status"] == "offen"
    assert rejected(log) == [("not_saved", "id:gueltig")] * 2


def test_two_clicks_at_once_decide_only_once(tmp_path):
    core, store, log = make(tmp_path)
    results = []
    threads = [threading.Thread(target=lambda: results.append(decide(core, store))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert sum(r.get("ok") is True for r in results) == 1
    assert all(r == {"ok": False, "error": "already"} for r in results if not r["ok"])
    assert [d for _, d in log if not d.startswith("ui abgewiesen")] == [f"ui angenommen {AID}"]
    assert sorted(d for _, d in log if d.startswith("ui abgewiesen")) == ["ui abgewiesen already id:gueltig"] * 7


def test_rejected_attempts_are_audited_with_code_and_id_form_only(tmp_path):
    core, store, log = make(tmp_path)
    decide(core, store, hash="0" * 64)
    decide(core, store, confirm=False)
    decide(core, store, aid="GEHEIMWORT-ID")
    call(core, "werkstatt.decide", hash="x", entscheidung="annehmen", confirm=True)
    decide(core, store, aid="ffffffffffff")
    decide(core, store)
    decide(core, store)
    killswitch.trigger(tmp_path)
    decide(core, store, "ablehnen", aid="ffffffffffff")
    assert [d for _, d in log] == [
        "ui abgewiesen stale id:gueltig", "ui abgewiesen confirm_required id:gueltig", "ui abgewiesen bad_id id:ungueltig",
        "ui abgewiesen bad_request id:fehlt", "ui abgewiesen none id:gueltig", f"ui angenommen {AID}",
        "ui abgewiesen already id:gueltig", "ui abgewiesen kill id:gueltig"]
    assert "GEHEIMWORT" not in repr(log) and "ffffffffffff" not in repr(log) and "0" * 64 not in repr(log)


def test_register_returns_angenommen_for_the_window_starter(tmp_path):
    store = a.AuftragStore()
    store.put({"id": AID, **OK})
    core = ApiCore(TOKEN)
    angenommen = wa.register_werkstatt(core, store, tmp_path)
    assert angenommen(AID) is None
    decide(core, store)
    assert angenommen(AID) == a.digest({"id": AID, **OK}) == store.angenommen(AID)
    assert angenommen("ffffffffffff") is None and angenommen("../x") is None


def test_audit_errors_do_not_undo_the_decision(tmp_path):
    store = a.AuftragStore()
    store.put({"id": AID, **OK})
    core = ApiCore(TOKEN)

    def broken(e, d):
        raise RuntimeError("vault zu")
    wa.register_werkstatt(core, store, tmp_path, audit=broken)
    assert decide(core, store)["status"] == "angenommen"


def test_no_process_is_started_and_only_the_fixed_file_is_written(tmp_path, monkeypatch):
    import subprocess
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a_, **k: started.append(a_))
    monkeypatch.setattr(subprocess, "run", lambda *a_, **k: started.append(a_))
    core, store, _ = make(tmp_path)
    decide(core, store)
    assert started == []
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert files == [f"run/werkstatt/{AID}/auftrag.json"]
    src = open(wa.__file__, encoding="utf-8").read()
    assert "subprocess" not in src and "Popen" not in src and "os.system" not in src


# --- Verdrahtung mit dem Werkstatt-Fenster (werkstatt/launch.py), 2026-11-25 ------------------------------------------------

def make_mit_start(tmp_path, ergebnis=None, fehler=None):
    """Wie make(), aber mit Ersatz-Starter: zeichnet die Aufrufe auf, startet nie etwas."""
    store = a.AuftragStore()
    store.put({"id": AID, **OK})
    log, aufrufe = [], []
    core = ApiCore(TOKEN)

    def starte(root, aid, st):
        aufrufe.append((root, aid, st))
        if fehler is not None:
            raise fehler
        return {"gestartet": True} if ergebnis is None else ergebnis
    angenommen = wa.register_werkstatt(core, store, tmp_path, audit=lambda e, d: log.append((e, d)), starte=starte)
    return core, store, log, aufrufe, angenommen


def test_accept_starts_the_window_once_and_returns_the_result(tmp_path):
    core, store, log, aufrufe, _ = make_mit_start(tmp_path)
    r = decide(core, store)
    assert r == {"ok": True, "status": "angenommen", "id": AID, "start": {"gestartet": True}}
    assert aufrufe == [(tmp_path, AID, store)]
    assert (tmp_path / "run" / "werkstatt" / AID / "auftrag.json").exists()           # erst die Datei, dann der Start
    assert log == [("werkstatt", f"ui angenommen {AID}")]
    assert decide(core, store)["error"] == "already" and len(aufrufe) == 1             # kein zweiter Start


def test_reject_starts_nothing(tmp_path):
    core, store, _, aufrufe, _ = make_mit_start(tmp_path)
    assert decide(core, store, "ablehnen") == {"ok": True, "status": "abgelehnt", "id": AID}
    assert aufrufe == []


@pytest.mark.parametrize("ergebnis, erwartet", [
    ({"gestartet": False, "fehler": "worktree"}, {"gestartet": False, "fehler": "worktree"}),
    ({"gestartet": False, "fehler": "Text <b> aus dem Auftrag"}, {"gestartet": False, "fehler": "intern"}),
    ({"gestartet": False}, {"gestartet": False, "fehler": "intern"}),
    ({"gestartet": "ja"}, {"gestartet": False, "fehler": "intern"}),
    ("kaputt", {"gestartet": False, "fehler": "intern"}),
    ({"gestartet": True, "fehler": "x", "extra": 1}, {"gestartet": True}),
])
def test_start_result_has_a_fixed_form(tmp_path, ergebnis, erwartet):
    core, store, _, _, _ = make_mit_start(tmp_path, ergebnis=ergebnis)
    r = decide(core, store)
    assert r["status"] == "angenommen" and r["start"] == erwartet
    assert store.get(AID)["status"] == "angenommen"                                    # die Annahme bleibt gültig


def test_start_never_raises_and_the_acceptance_stays(tmp_path):
    core, store, _, aufrufe, angenommen = make_mit_start(tmp_path, fehler=RuntimeError("geheim GEHEIMWORT"))
    r = decide(core, store)
    assert r == {"ok": True, "status": "angenommen", "id": AID, "start": {"gestartet": False, "fehler": "intern"}}
    assert "GEHEIMWORT" not in json.dumps(r) and len(aufrufe) == 1
    assert angenommen(AID) == store.angenommen(AID) is not None


def test_no_start_when_the_kill_switch_fires_between_accept_and_start(tmp_path):
    store = a.AuftragStore()
    store.put({"id": AID, **OK})
    aufrufe = []
    core = ApiCore(TOKEN)
    # Das Audit läuft nach dem Annehmen und vor dem Start: dort den Notaus auslösen.
    angenommen = wa.register_werkstatt(core, store, tmp_path, audit=lambda e, d: killswitch.trigger(tmp_path),
                                       starte=lambda *x: aufrufe.append(x) or {"gestartet": True})
    r = decide(core, store)
    assert r["status"] == "angenommen" and r["start"] == {"gestartet": False, "fehler": "notaus"}
    assert aufrufe == []
    assert angenommen(AID) is None and store.angenommen(AID) is None                   # verfallen
    killswitch.clear(tmp_path)
    assert angenommen(AID) is None and store.angenommen(AID) is None                   # bleibt verfallen
    assert call(core, "werkstatt.get") == {"ok": True, "auftraege": []}


def test_after_a_kill_accepted_but_not_started_orders_expire(tmp_path):
    core, store, _, aufrufe, angenommen = make_mit_start(tmp_path, ergebnis={"gestartet": False, "fehler": "git_fehlt"})
    decide(core, store)
    assert angenommen(AID) is not None and store.angenommen(AID) is not None
    killswitch.trigger(tmp_path)
    assert call(core, "werkstatt.get") == {"ok": True, "auftraege": []}
    killswitch.clear(tmp_path)
    assert angenommen(AID) is None and store.angenommen(AID) is None                   # Starter fände keinen Hash mehr
    assert call(core, "werkstatt.get") == {"ok": True, "auftraege": []}
    assert store.put({"id": AID, **OK}) is False                                       # dieselbe id kommt nicht wieder


def test_after_a_kill_started_orders_keep_their_hash(tmp_path):
    core, store, _, _, angenommen = make_mit_start(tmp_path)
    decide(core, store)
    killswitch.trigger(tmp_path)
    assert angenommen(AID) is None                                                     # bei aktivem Notaus nie ein Hash
    killswitch.clear(tmp_path)
    assert angenommen(AID) == a.digest({"id": AID, **OK})                              # gestartet: nicht verfallen
    assert call(core, "werkstatt.get")["auftraege"][0]["status"] == "angenommen"


def test_default_starter_uses_launch_with_the_store_lookup(tmp_path, monkeypatch):
    from kushim.werkstatt import launch
    gesehen = []

    def fake(root, aid, lookup, **kw):
        gesehen.append((root, aid, lookup(aid), lookup("ffffffffffff"), kw))
        return {"gestartet": False, "fehler": "test"}
    monkeypatch.setattr(launch, "starte_nach_annahme", fake)
    core, store, _ = make(tmp_path)
    r = decide(core, store)
    assert r["start"] == {"gestartet": False, "fehler": "test"}
    assert gesehen == [(tmp_path, AID, a.digest({"id": AID, **OK}), None, {})]
