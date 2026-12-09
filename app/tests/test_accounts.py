"""Accounts: deleting one, two-step sign-in (TOTP and recovery codes), and password reset by email."""

import base64
import dataclasses
import json
import re
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_web import ORIGIN, PASSWORD, SETTINGS, FakeEngine

from mailflow import auth, cli, mailer
from mailflow.store import FORMER, FORMER_NAME, Store
from mailflow.vault import Vault
from mailflow.web import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deck"))
from demo_n8n import GOOD_PASSWORD, FakeSmtp

H = {"X-MailFlow": "1"}
NEW_PASSWORD = "a brand new passphrase"
KEY = Fernet.generate_key().decode()
NOW = 1_800_000_000.0  # a fixed clock, on a 30-second step boundary
MINUTE = 60.0


def ip(n: int = 1) -> str:
    return f"10.1.0.{n}"


@pytest.fixture
def store():
    s = Store(":memory:")
    s.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    s.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    return s


def user(store, email="staff@example.com"):
    return store.user_by_email(email)


def enrol(store, vault, email="staff@example.com", now=NOW) -> tuple[str, list[str]]:
    """Turn two-step sign-in on for this person; (secret, recovery codes). The first code uses step now."""
    setup = auth.enrol_begin(store, vault, user(store, email), now)
    codes = auth.enrol_finish(store, vault, user(store, email), auth.totp(setup["secret"], int(now // 30)), ip(9), now)
    return setup["secret"], codes


def challenge(store, email="staff@example.com", now=NOW, require="off") -> auth.CodeNeeded:
    with pytest.raises(auth.CodeNeeded) as needed:
        auth.login(store, email, PASSWORD, ip(), now, require)
    return needed.value


# --- TOTP ---------------------------------------------------------------------------------------


def test_totp_matches_the_rfc_6238_sha1_test_vector():
    secret = base64.b32encode(b"12345678901234567890").decode()  # RFC 6238 appendix B, SHA-1
    assert auth.totp(secret, 59 // 30) == "287082"  # 94287082, the last 6 digits
    assert auth.totp(secret, 1111111109 // 30) == "081804"  # 07081804


def test_with_two_step_on_the_password_alone_opens_no_session(store):
    vault = Vault("")
    secret, _ = enrol(store, vault)
    needed = challenge(store)
    assert not needed.enrol
    assert store.dump_sessions() == []
    token, signed_in = auth.finish_login(store, vault, needed.challenge, auth.totp(secret, int(NOW // 30) + 1), ip(), NOW + 30)
    assert signed_in.email == "staff@example.com" and auth.session_user(store, token, NOW + 31) is not None


def test_a_code_works_once_even_inside_its_window(store):
    vault = Vault("")
    secret, _ = enrol(store, vault)
    code = auth.totp(secret, int(NOW // 30) + 1)
    auth.finish_login(store, vault, challenge(store, now=NOW + 30).challenge, code, ip(), NOW + 30)
    with pytest.raises(auth.LoginRefused, match="used already"):
        auth.finish_login(store, vault, challenge(store, now=NOW + 40).challenge, code, ip(), NOW + 40)
    # The code of the enrolment's own step, or older, is spent too.
    with pytest.raises(auth.LoginRefused):
        auth.finish_login(store, vault, challenge(store, now=NOW + 40).challenge, auth.totp(secret, int(NOW // 30)), ip(), NOW + 40)
    # The next step's code works.
    auth.finish_login(store, vault, challenge(store, now=NOW + 60).challenge, auth.totp(secret, int(NOW // 30) + 2), ip(), NOW + 60)


def test_codes_one_step_off_are_accepted_two_steps_off_refused(store):
    vault = Vault("")
    secret, _ = enrol(store, vault)
    later = NOW + 10 * MINUTE
    here = int(later // 30)
    with pytest.raises(auth.LoginRefused):
        auth.finish_login(store, vault, challenge(store, now=later).challenge, auth.totp(secret, here + 2), ip(), later)
    auth.finish_login(store, vault, challenge(store, now=later).challenge, auth.totp(secret, here - 1), ip(), later)


def test_wrong_codes_count_toward_the_password_lockout(store):
    vault = Vault("")
    enrol(store, vault)
    needed = challenge(store)
    for _ in range(auth.LOCK_AFTER):
        with pytest.raises(auth.LoginRefused, match="Wrong code"):
            auth.finish_login(store, vault, needed.challenge, "000000", ip(), NOW + 1)
    with pytest.raises(auth.LoginRefused, match="15 minutes"):
        auth.login(store, "staff@example.com", PASSWORD, ip(2), NOW + 2)


def test_the_right_password_does_not_wipe_earlier_failures_before_the_code(store):
    vault = Vault("")
    enrol(store, vault)
    for _ in range(auth.LOCK_AFTER - 1):
        with pytest.raises(auth.LoginRefused):
            auth.login(store, "staff@example.com", "wrong password!", ip(), NOW)
    needed = challenge(store)
    with pytest.raises(auth.LoginRefused, match="Wrong code"):
        auth.finish_login(store, vault, needed.challenge, "000000", ip(), NOW + 1)
    with pytest.raises(auth.LoginRefused, match="15 minutes"):  # 4 passwords + 1 code
        auth.finish_login(store, vault, needed.challenge, "111111", ip(), NOW + 2)


def test_recovery_codes_work_once_each(store):
    vault = Vault("")
    _, codes = enrol(store, vault)
    assert len(codes) == auth.RECOVERY_CODES == len(set(codes))
    auth.finish_login(store, vault, challenge(store).challenge, codes[0].upper().replace("-", " "), ip(), NOW + 1)
    with pytest.raises(auth.LoginRefused):
        auth.finish_login(store, vault, challenge(store).challenge, codes[0], ip(), NOW + 2)
    assert store.recovery_codes_left(user(store).id) == auth.RECOVERY_CODES - 1
    stored = {row["code_hash"] for row in store._run("SELECT code_hash FROM recovery_codes")}
    assert len(stored) == auth.RECOVERY_CODES - 1 and not stored & set(codes)  # only hashes are kept


def test_a_challenge_expires_is_bound_to_its_purpose_and_ends_with_a_password_change(store):
    vault = Vault("")
    secret, _ = enrol(store, vault)
    code = auth.totp(secret, int((NOW + auth.CHALLENGE_SECONDS + 30) // 30))
    needed = challenge(store)
    with pytest.raises(auth.LoginRefused, match="took too long"):
        auth.finish_login(store, vault, needed.challenge, code, ip(), NOW + auth.CHALLENGE_SECONDS + 30)
    with pytest.raises(auth.LoginRefused, match="took too long"):  # a code challenge cannot start an enrolment
        auth.challenged_user(store, needed.challenge, NOW + 1)
    kind, _, at, mac = needed.challenge.split(".")
    with pytest.raises(auth.LoginRefused, match="took too long"):  # another person's id under the same signature
        auth.finish_login(store, vault, f"{kind}.1.{at}.{mac}", code, ip(), NOW + 1)
    store.set_password(user(store).id, auth.hash_password(NEW_PASSWORD))
    with pytest.raises(auth.LoginRefused, match="took too long"):
        auth.finish_login(store, vault, needed.challenge, code, ip(), NOW + 1)


def test_the_secret_is_sealed_with_the_secret_key_when_the_server_has_one(store):
    sealed = Vault(KEY)
    secret, _ = enrol(store, sealed)
    stored = store.totp(user(store).id)["secret"]
    assert stored.startswith("v:") and secret not in stored
    with pytest.raises(auth.LoginRefused, match="MAILFLOW_SECRET_KEY"):  # another key cannot read it
        auth.finish_login(store, Vault(Fernet.generate_key().decode()), challenge(store).challenge, "123456", ip(), NOW + 1)
    store.add_user("other@example.com", "Other", auth.hash_password(PASSWORD), is_admin=False)
    plain_secret, _ = enrol(store, Vault(""), "other@example.com")
    assert store.totp(user(store, "other@example.com").id)["secret"] == f"p:{plain_secret}"


def test_required_two_step_sends_people_without_it_to_set_it_up_first(store):
    vault = Vault("")
    token, _ = auth.login(store, "staff@example.com", PASSWORD, ip(), NOW, "admins")  # staff: not asked
    assert auth.session_user(store, token, NOW) is not None
    needed = challenge(store, "boss@example.com", require="admins")
    assert needed.enrol and len(store.dump_sessions()) == 1
    with pytest.raises(auth.LoginRefused):  # an enrol challenge is not a code challenge
        auth.finish_login(store, vault, needed.challenge, "123456", ip(), NOW + 1)
    boss = auth.challenged_user(store, needed.challenge, NOW + 1)
    setup = auth.enrol_begin(store, vault, boss, NOW + 1)
    assert setup["qr"].startswith("data:image/svg+xml") and setup["uri"].startswith("otpauth://totp/MailFlow%3Aboss%40example.com?")
    codes = auth.enrol_finish(store, vault, boss, auth.totp(setup["secret"], int((NOW + 1) // 30)), ip(), NOW + 1)
    token, signed_in = auth.enrolled_login(store, store.user_by_id(boss.id), NOW + 1)
    assert signed_in.two_step and len(codes) == 10
    assert challenge(store, "staff@example.com", require="all").enrol  # "all": staff too
    assert not challenge(store, "boss@example.com", require="all").enrol  # set up: now the code


def test_turning_it_off_needs_a_code_or_the_password(store):
    vault = Vault("")
    secret, _ = enrol(store, vault)
    with pytest.raises(auth.LoginRefused):
        auth.turn_off(store, vault, user(store), "wrong password!", ip(), NOW + 30)
    with pytest.raises(auth.LoginRefused):
        auth.turn_off(store, vault, user(store), "000000", ip(), NOW + 30)
    auth.turn_off(store, vault, user(store), auth.totp(secret, int(NOW // 30) + 1), ip(), NOW + 30)
    assert not user(store).two_step and store.totp(user(store).id) is None
    enrol(store, vault, now=NOW + 60)
    auth.turn_off(store, vault, user(store), PASSWORD, ip(), NOW + 90)
    assert not user(store).two_step


# --- deleting an account --------------------------------------------------------------------------


def test_deleting_removes_everything_kept_about_the_person_and_frees_their_emails(store):
    vault = Vault("")
    staff = user(store)
    enrol(store, vault)
    token, _ = auth.login(store, "boss@example.com", PASSWORD, ip(), NOW)
    store.add_session("staff-session", staff.id, NOW)
    store.add_failure(f"email:{staff.email}", NOW)
    store.link_google(staff.id, "1001")
    store.set_mailbox_access(staff.id, ["gmail"])
    store.add_reset("reset-hash", staff.id, NOW)
    store.set_assignee(7, staff.id, NOW, expected=None)
    store.add_activity(7, staff.id, "took it", NOW)
    store.add_activity(8, staff.id, "marked it Done", NOW)
    store.add_comment(8, staff.id, "Refunded", [], NOW)
    store.add_comment(8, user(store, "boss@example.com").id, "Thanks", [staff.id], NOW)

    assert store.delete_user(staff.id, NOW + 1) == [7]

    assert user(store) is None and store.user_by_google_sub("1001") is None
    assert store.assignments() == {}
    assert [(e["name"], e["text"]) for e in store.activity(7)] == [
        (None, "A former team member's email went back to the queue"), (FORMER_NAME, "took it")]
    assert store.activity(8)[0]["name"] == FORMER_NAME
    assert [(c["user_id"], c["name"], c["mentions"]) for c in store.comments([8])] == [(FORMER, FORMER_NAME, []), (1, "Boss", [])]
    for table in ("sessions", "user_mailboxes", "user_totp", "recovery_codes", "password_resets"):
        assert store._run(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (staff.id,))[0][0] == 0
    assert store.failures_since(f"email:{staff.email}", 0) == 0
    assert auth.session_user(store, token, NOW + 2) is not None  # the admin's own session is untouched
    # SQLite gives the highest id again: the next person must not inherit the lines.
    new_id = store.add_user("new@example.com", "Newcomer", auth.hash_password(PASSWORD), is_admin=False)
    assert new_id == staff.id
    assert store.activity(8)[0]["name"] == FORMER_NAME
    assert store.comments([8])[0]["name"] == FORMER_NAME


def test_the_last_active_admin_cannot_be_deleted(store):
    boss = user(store, "boss@example.com")
    with pytest.raises(ValueError, match="last active admin"):
        store.delete_user(boss.id, NOW)
    other = store.add_user("boss2@example.com", "Boss Two", auth.hash_password(PASSWORD), is_admin=True)
    store.set_active(other, False)  # a disabled admin does not count
    with pytest.raises(ValueError, match="last active admin"):
        store.delete_user(boss.id, NOW)
    assert user(store, "boss@example.com") is not None
    store.set_active(other, True)
    store.delete_user(boss.id, NOW)
    assert user(store, "boss@example.com") is None


def test_cli_delete_asks_for_the_address_first(store, monkeypatch, tmp_path, capsys):
    db = str(tmp_path / "mailflow.db")
    on_disk = Store(db)
    on_disk.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    on_disk.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    monkeypatch.setenv("DB_PATH", db)
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    assert cli.main(["user", "delete", "staff@example.com"]) == 1
    assert Store(db).user_by_email("staff@example.com") is not None
    monkeypatch.setattr("builtins.input", lambda prompt: "Staff@Example.com ")
    assert cli.main(["user", "delete", "staff@example.com"]) == 0
    assert Store(db).user_by_email("staff@example.com") is None
    monkeypatch.setattr("builtins.input", lambda prompt: "boss@example.com")
    assert cli.main(["user", "delete", "boss@example.com"]) == 1
    assert "last active admin" in capsys.readouterr().err


def test_cli_count_active_leaves_out_disabled_accounts(monkeypatch, tmp_path, capsys):
    db = str(tmp_path / "mailflow.db")
    on_disk = Store(db)
    on_disk.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    gone = on_disk.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    on_disk.set_active(gone, False)
    monkeypatch.setenv("DB_PATH", db)
    assert cli.main(["user", "count", "--active"]) == 0
    assert capsys.readouterr().out == "1\n"
    assert cli.main(["user", "count"]) == 0
    assert capsys.readouterr().out == "2\n"


def test_cli_add_refuses_a_name_with_a_tab(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "mailflow.db"))
    monkeypatch.setattr("getpass.getpass", lambda prompt: PASSWORD)
    assert cli.main(["user", "add", "--email", "new@example.com", "--name", "New\tdisabled"]) == 1
    assert "control characters" in capsys.readouterr().err
    assert Store(str(tmp_path / "mailflow.db")).user_by_email("new@example.com") is None


# --- password reset links -------------------------------------------------------------------------


def test_a_reset_link_works_once_ends_every_session_and_keeps_two_step(store):
    vault = Vault("")
    enrol(store, vault)
    session, _ = auth.login(store, "boss@example.com", PASSWORD, ip(), NOW)
    store.add_session("staff-session", user(store).id, NOW)
    token, who = auth.reset_begin(store, "Staff@Example.com", ip(), NOW)
    assert who.email == "staff@example.com" and token not in str(store._run("SELECT * FROM password_resets")[0][0])
    with pytest.raises(ValueError):  # too short: the link still works afterwards
        auth.reset_finish(store, token, "short", NOW + 1)
    auth.reset_finish(store, token, NEW_PASSWORD, NOW + 2)
    assert [s for s in store.dump_sessions() if s[1] == user(store).id] == []
    assert auth.session_user(store, session, NOW + 3) is not None  # the boss is not signed out
    with pytest.raises(auth.LoginRefused, match="used already"):
        auth.reset_finish(store, token, "another new passphrase", NOW + 3)
    with pytest.raises(auth.CodeNeeded):  # the new password, and still the second step
        auth.login(store, "staff@example.com", NEW_PASSWORD, ip(), NOW + 5)


def test_a_reset_link_expires_after_30_minutes_and_with_a_newer_link_or_password_change(store):
    token, _ = auth.reset_begin(store, "staff@example.com", ip(), NOW)
    with pytest.raises(auth.LoginRefused):
        auth.reset_finish(store, token, NEW_PASSWORD, NOW + auth.RESET_SECONDS + 1)
    first, _ = auth.reset_begin(store, "staff@example.com", ip(), NOW)
    auth.reset_begin(store, "staff@example.com", ip(), NOW + 1)
    with pytest.raises(auth.LoginRefused):
        auth.reset_finish(store, first, NEW_PASSWORD, NOW + 2)
    third, _ = auth.reset_begin(store, "staff@example.com", ip(2), NOW + 3 + auth.LOCK_SECONDS)
    store.set_password(user(store).id, auth.hash_password(NEW_PASSWORD))
    with pytest.raises(auth.LoginRefused):
        auth.reset_finish(store, third, "another new passphrase", NOW + 4 + auth.LOCK_SECONDS)


def test_no_link_for_unknown_disabled_or_google_only_accounts(store):
    store.set_active(user(store).id, False)
    store.add_user("g@gmail.com", "G", "!", is_admin=False)
    for email in ("staff@example.com", "nobody@example.com", "g@gmail.com"):
        assert auth.reset_begin(store, email, ip(), NOW) is None
    token, _ = auth.reset_begin(store, "boss@example.com", ip(), NOW)
    store.set_active(user(store, "boss@example.com").id, False)  # disabled after the link left
    with pytest.raises(auth.LoginRefused):
        auth.reset_finish(store, token, NEW_PASSWORD, NOW + 1)


def test_reset_emails_are_rate_limited_per_address_and_per_client(store):
    for n in range(auth.RESETS_PER_ADDRESS):
        auth.reset_begin(store, "nobody@example.com", ip(n), NOW)
    with pytest.raises(auth.LoginRefused, match="Too many"):  # the same for an address with no account
        auth.reset_begin(store, "nobody@example.com", ip(50), NOW)
    for n in range(auth.RESETS_PER_IP - 1):  # ip(0) asked once above
        auth.reset_begin(store, f"x{n}@example.com", ip(0), NOW)
    with pytest.raises(auth.LoginRefused, match="Too many"):
        auth.reset_begin(store, "staff@example.com", ip(0), NOW)
    assert auth.reset_begin(store, "staff@example.com", ip(0), NOW + auth.LOCK_SECONDS + 1) is not None


# --- through the API ------------------------------------------------------------------------------


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(mailer, "SMTP", FakeSmtp)
    monkeypatch.setattr(mailer, "SMTP_SSL", FakeSmtp)
    FakeSmtp.sent, FakeSmtp.recipients = [], []
    store = Store(":memory:")
    store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    clock = [NOW]

    def app(**changes):
        settings = dataclasses.replace(SETTINGS, secret_key=KEY, **changes)
        return TestClient(create_app(settings, FakeEngine(), store, clock=lambda: clock[0]), base_url=ORIGIN)

    return app, store, clock


def sign_in(client, email="staff@example.com", password=PASSWORD):
    response = client.post("/api/login", json={"email": email, "password": password}, headers=H)
    assert response.status_code == 200, response.text
    return response.json()


def test_api_refuses_a_name_with_a_tab_or_line_break(world):
    app, store, _ = world
    client = app()
    sign_in(client, "boss@example.com")
    for name in ("New\tdisabled", "New\nperson"):
        refused = client.post("/api/users", json={"email": "new@example.com", "name": name, "password": PASSWORD}, headers=H)
        assert refused.status_code == 400 and "control characters" in refused.text
    assert store.user_by_email("new@example.com") is None


def test_api_two_step_set_up_asks_for_the_current_password(world):
    app, store, _ = world
    client = app()
    sign_in(client)
    for wrong in ({}, {"password": "not the password at all"}):
        refused = client.post("/api/me/two-step", json=wrong, headers=H)
        assert refused.status_code == 400 and "password is wrong" in refused.text
    assert store.totp(user(store).id) is None
    assert "secret" in client.post("/api/me/two-step", json={"password": PASSWORD}, headers=H).json()


def test_recovery_codes_carry_80_random_bits_and_turn_two_step_off(store):
    vault = Vault("")
    _, codes = enrol(store, vault)
    assert len(set(codes)) == auth.RECOVERY_CODES
    for code in codes:
        assert re.fullmatch(r"[0-9a-f]{5}(-[0-9a-f]{5}){3}", code)  # 20 hex digits: 80 bits
    auth.turn_off(store, vault, user(store), codes[0].upper(), ip(), NOW)
    assert not user(store).two_step


def test_api_two_step_from_the_account_menu_to_the_next_sign_in(world):
    app, store, clock = world
    client = app()
    sign_in(client)
    setup = client.post("/api/me/two-step", json={"password": PASSWORD}, headers=H).json()
    assert setup["qr"].startswith("data:image/svg+xml") and "<script" not in setup["qr"]
    bad = client.post("/api/me/two-step/confirm", json={"code": "000000"}, headers=H)
    assert bad.status_code == 400
    done = client.post("/api/me/two-step/confirm", json={"code": auth.totp(setup["secret"], int(NOW // 30))}, headers=H)
    assert len(done.json()["recovery_codes"]) == 10
    assert client.get("/api/me").json()["two_step"] is True

    fresh = app()
    step = sign_in(fresh)
    assert step["step"] == "code" and "mf_session" not in fresh.cookies
    assert fresh.get("/api/me").status_code == 401
    clock[0] = NOW + 30
    wrong = fresh.post("/api/login/code", json={"challenge": step["challenge"], "code": "000000"}, headers=H)
    assert wrong.status_code == 401
    right = fresh.post("/api/login/code", json={"challenge": step["challenge"], "code": auth.totp(setup["secret"], int(NOW // 30) + 1)}, headers=H)
    assert right.status_code == 200 and fresh.get("/api/me").json()["email"] == "staff@example.com"

    # An admin clears it for someone who lost their phone; then the password alone signs in.
    boss = app()
    sign_in(boss, "boss@example.com")
    staff_id = store.user_by_email("staff@example.com").id
    assert boss.post(f"/api/users/{staff_id}/two-step/clear", json={}, headers=H).status_code == 200
    assert "step" not in sign_in(app())


def test_api_required_two_step_is_set_up_at_sign_in_and_cannot_be_turned_off(world):
    app, _, _ = world
    client = app(require_2fa="all")
    step = sign_in(client)
    assert step["step"] == "enrol" and client.get("/api/me").status_code == 401
    setup = client.post("/api/login/enrol", json={"challenge": step["challenge"]}, headers=H).json()
    done = client.post("/api/login/enrol/confirm", json={"challenge": step["challenge"], "code": auth.totp(setup["secret"], int(NOW // 30))}, headers=H)
    assert done.status_code == 200 and len(done.json()["recovery_codes"]) == 10
    assert client.get("/api/me").json()["two_step"] is True
    off = client.post("/api/me/two-step/off", json={"proof": PASSWORD}, headers=H)
    assert off.status_code == 400 and "required" in off.json()["error"]
    assert 'twoStepRequired": true' in client.get("/").text


def test_api_delete_an_account(world):
    app, store, _ = world
    boss = app()
    sign_in(boss, "boss@example.com")
    boss_id, staff_id = store.user_by_email("boss@example.com").id, store.user_by_email("staff@example.com").id
    staff = app()
    sign_in(staff)
    assert staff.request("DELETE", f"/api/users/{boss_id}", json={"name": "Boss"}, headers=H).status_code == 403
    me = boss.request("DELETE", f"/api/users/{boss_id}", json={"name": "Boss"}, headers=H)
    assert me.status_code == 400 and "own account" in me.json()["error"]
    wrong = boss.request("DELETE", f"/api/users/{staff_id}", json={"name": "staff"}, headers=H)
    assert wrong.status_code == 400 and store.user_by_id(staff_id) is not None
    assert boss.request("DELETE", "/api/users/99", json={"name": "x"}, headers=H).status_code == 404
    done = boss.request("DELETE", f"/api/users/{staff_id}", json={"name": "Staff"}, headers=H)
    assert done.status_code == 200 and store.user_by_id(staff_id) is None
    assert staff.get("/api/me").status_code == 401  # their session ended with the account
    assert [u["email"] for u in boss.get("/api/users").json()] == ["boss@example.com"]


def test_api_forgot_password_sends_one_link_and_answers_the_same_for_any_address(world):
    app, store, _ = world
    client = app()
    assert client.post("/api/password/forgot", json={"email": "staff@example.com"}, headers=H).status_code == 404
    assert "data-reset hidden" in client.get("/login").text

    # An admin picks a mailbox with SMTP set up.
    smtp = {"host": "smtp.example.com", "port": 465, "security": "ssl", "user": "support@example.com",
            "from_address": "support@example.com", "from_name": "Example Support"}
    store.save_smtp("support", json.dumps(smtp), Vault(KEY).seal(GOOD_PASSWORD), 1, NOW)
    boss = app()
    sign_in(boss, "boss@example.com")
    assert boss.put("/api/account-mail", json={"mailbox": "gmail"}, headers=H).status_code == 400
    assert boss.put("/api/account-mail", json={"mailbox": "support"}, headers=H).json()["mailbox"] == "support"
    assert boss.get("/api/account-mail").json() == {"mailbox": "support", "choices": ["support"]}
    assert "data-reset hidden" not in client.get("/login").text

    known = client.post("/api/password/forgot", json={"email": "staff@example.com"}, headers=H)
    unknown = client.post("/api/password/forgot", json={"email": "nobody@example.com"}, headers=H)
    assert known.status_code == unknown.status_code == 200 and known.json() == unknown.json()
    assert FakeSmtp.recipients == [["staff@example.com"]]
    message = FakeSmtp.sent[0]
    assert message["From"] == "Example Support <support@example.com>"
    token = re.search(rf"{ORIGIN}/reset#(\S+)", message.get_content()).group(1)

    staff = app()
    sign_in(staff)
    assert client.get("/reset").status_code == 200
    short = client.post("/api/password/reset", json={"token": token, "password": "short"}, headers=H)
    assert short.status_code == 400
    assert client.post("/api/password/reset", json={"token": token, "password": NEW_PASSWORD}, headers=H).status_code == 200
    assert staff.get("/api/me").status_code == 401  # every session of theirs ended
    again = client.post("/api/password/reset", json={"token": token, "password": "another new passphrase"}, headers=H)
    assert again.status_code == 400
    sign_in(app(), password=NEW_PASSWORD)
