import json
import time
from types import SimpleNamespace

from kushim.api.protocol import ApiCore, new_token
from kushim.api.safety_view import DETAIL_CHARS, backup_age_days, register_safety_view
from kushim.config import Config, LiveConfig
from kushim.memory.local import LocalStore
from kushim.miro import MIRO_INVALID
from kushim.safety import killswitch

TOKEN = new_token()


def cfg(**kw):
    base = dict(memory_location="local:" , backup_target="")
    base.update(kw)
    return SimpleNamespace(**base)


def call(core):
    return json.loads(core.handle(json.dumps({"token": TOKEN, "type": "safety.overview"})))


def make(tmp_path, c=None, **kw):
    core = ApiCore(TOKEN)
    register_safety_view(core, c or cfg(memory_location=f"local:{tmp_path / 'vault'}"), tmp_path, **kw)
    return core


def test_default_no_kill_money_limit_zero(tmp_path):
    r = call(make(tmp_path))
    assert "mode" not in r and r["kill"] is False and r["money_limit_eur"] == 0.0
    assert r["vault"] == {"where": "local", "exists": False, "open": False}
    assert r["tools_active"] == [] and r["audit"] == [] and r["backup"] == {"configured": False, "age_days": None}


def test_kill_and_remote_vault(tmp_path):
    killswitch.trigger(tmp_path)
    r = call(make(tmp_path, cfg(memory_location="remote:nas")))
    assert r["kill"] is True and r["tools_active"] == []
    assert r["vault"]["where"] == "remote"


def test_live_config_object_is_read_fresh_each_call(tmp_path):
    state = {"c": cfg()}
    live = SimpleNamespace(get=lambda: state["c"])
    core = ApiCore(TOKEN)
    register_safety_view(core, live, tmp_path)
    assert call(core)["vault"]["where"] == "local"
    state["c"] = cfg(memory_location="remote:nas")
    assert call(core)["vault"]["where"] == "remote"


def test_never_exposes_paths_keys_or_tokens(tmp_path):
    r = call(make(tmp_path, cfg(memory_location=f"local:{tmp_path}", backup_target=str(tmp_path / "bak"))))
    text = json.dumps(r)
    assert str(tmp_path) not in text and "token" not in text.lower() and "key" not in text.lower()


def test_audit_tail_is_limited_truncated_and_ordered(tmp_path):
    with LocalStore(tmp_path / "vault", create=True) as store:
        for i in range(60):
            store.audit(f"e{i}", "x" * 500)
        r = call(make(tmp_path, store=store))
    assert len(r["audit"]) == 50 and r["audit"][-1]["event"] == "e59" and r["audit"][0]["event"] == "e10"
    assert all(len(a["detail"]) <= DETAIL_CHARS for a in r["audit"])
    assert r["vault"]["open"] is True and r["vault"]["exists"] is True


def test_failing_store_gives_empty_audit_not_an_error(tmp_path):
    class Broken:
        def audit_tail(self, n):
            raise RuntimeError("zu")
    assert call(make(tmp_path, store=Broken()))["audit"] == []


def test_backup_age(tmp_path):
    assert backup_age_days("", time.time()) is None
    assert backup_age_days(str(tmp_path / "nix"), time.time()) is None
    snap = tmp_path / "vault-20261001-000000"
    snap.mkdir()
    now = snap.stat().st_mtime + 3 * 86400
    assert backup_age_days(str(tmp_path), now) == 3.0


def test_miro_off_by_default_and_for_old_config_objects(tmp_path):
    assert call(make(tmp_path))["miro"] == {"aktiv": False, "hinweis": ""}       # Konfiguration ohne Miro-Felder: aus


def test_miro_on_only_with_real_true(tmp_path):
    assert call(make(tmp_path, cfg(miro_aktiv=True, miro_note="")))["miro"] == {"aktiv": True, "hinweis": ""}
    for raw in ("true", 1, "ja", None):
        assert call(make(tmp_path, cfg(miro_aktiv=raw, miro_note="")))["miro"]["aktiv"] is False


def test_miro_note_only_text(tmp_path):
    r = call(make(tmp_path, cfg(miro_aktiv=False, miro_note=MIRO_INVALID)))
    assert r["miro"] == {"aktiv": False, "hinweis": MIRO_INVALID}
    assert call(make(tmp_path, cfg(miro_aktiv=False, miro_note=["x"])))["miro"]["hinweis"] == ""


def _live_from(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return LiveConfig(ttl=0, loader=lambda: Config.load(path))


def test_miro_from_fresh_config_file(tmp_path):
    core = ApiCore(TOKEN)
    path = tmp_path / "config.toml"
    path.write_text("[miro]\naktiv = true\n", encoding="utf-8")
    register_safety_view(core, LiveConfig(ttl=0, loader=lambda: Config.load(path)), tmp_path)
    assert call(core)["miro"] == {"aktiv": True, "hinweis": ""}
    path.write_text("[miro]\naktiv = false\n", encoding="utf-8")               # gelesen wie beim nächsten Start: frisch
    assert call(core)["miro"] == {"aktiv": False, "hinweis": ""}
    path.write_text('[miro]\naktiv = "true"\n', encoding="utf-8")
    assert call(core)["miro"] == {"aktiv": False, "hinweis": MIRO_INVALID}
    path.write_text("", encoding="utf-8")
    assert call(core)["miro"] == {"aktiv": False, "hinweis": ""}


def test_miro_field_has_only_two_keys_and_no_paths(tmp_path):
    core = ApiCore(TOKEN)
    register_safety_view(core, _live_from(tmp_path, "[miro]\naktiv = true\n"), tmp_path)
    r = call(core)
    assert set(r["miro"]) == {"aktiv", "hinweis"} and str(tmp_path) not in json.dumps(r)


def test_needs_token(tmp_path):
    assert json.loads(make(tmp_path).handle(json.dumps({"type": "safety.overview"})))["error"] == "unauthorized"
