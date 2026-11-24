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
    assert r == {"ok": True, "status": "angenommen", "id": AID}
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
    assert store.get(AID)["status"] == "offen" and log == [] and not (tmp_path / "run").exists()


def test_confirm_is_required_for_every_decision(tmp_path):
    core, store, log = make(tmp_path)
    for over in ({"confirm": False}, {"confirm": "true"}, {"confirm": 1}, {"confirm": None}):
        assert decide(core, store, **over) == {"ok": False, "error": "confirm_required"}
        assert decide(core, store, "ablehnen", **over) == {"ok": False, "error": "confirm_required"}
    msg = {"id": AID, "hash": store.get(AID)["hash"], "entscheidung": "annehmen"}
    assert call(core, "werkstatt.decide", **msg) == {"ok": False, "error": "confirm_required"}
    assert store.get(AID)["status"] == "offen" and log == [] and not (tmp_path / "run").exists()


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
    assert not (tmp_path / "run").exists() and log == []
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
    assert log == []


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
    assert store.get(AID)["status"] == "offen" and log == []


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
    assert len(log) == 1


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
