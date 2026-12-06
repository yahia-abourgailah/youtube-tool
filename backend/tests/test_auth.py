"""User management: login sessions, roles, admin user management and the create-admin command."""

import os
import sys

import pytest

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BACKEND_ROOT)

pytest.importorskip("argon2")
pytest.importorskip("fastapi")
pytest.importorskip("httpx")

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "admin-password-1"
VIEWER_EMAIL = "viewer@example.com"
VIEWER_PASSWORD = "viewer-password-1"
OPERATOR_EMAIL = "operator@example.com"
OPERATOR_PASSWORD = "operator-password-1"
PUBLIC_ROUTES = {"/", "/health", "/api/v1/auth/login", "/api/v1/auth/logout"}


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.sets = {}

    def get(self, key):
        value = self.values.get(key)
        return None if value is None else str(value).encode()

    def set(self, key, value, ex=None, nx=False, px=None):
        if nx and key in self.values:
            return None
        self.values[key] = value
        return True

    def incr(self, key):
        self.values[key] = int(self.values.get(key, 0)) + 1
        return self.values[key]

    def expire(self, key, seconds, nx=False):
        self.expired = getattr(self, "expired", []) + [key]
        return True

    def delete(self, *keys):
        for key in keys:
            self.values.pop(key, None)
            self.sets.pop(key, None)

    def sadd(self, key, member):
        self.sets.setdefault(key, set()).add(member)

    def srem(self, key, member):
        self.sets.get(key, set()).discard(member)

    def smembers(self, key):
        return set(self.sets.get(key, set()))

    def pipeline(self, transaction=True):
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def incr(self, key):
        self.calls.append(lambda: self.redis.incr(key))
        return self

    def expire(self, key, seconds, nx=False):
        self.calls.append(lambda: self.redis.expire(key, seconds))
        return self

    def execute(self):
        return [call() for call in self.calls]


@pytest.fixture
def stack(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app import auth, database, main, models

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    database.Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def get_db():
        with sessions() as db:
            yield db

    redis = FakeRedis()
    monkeypatch.setattr(auth, "_redis", redis)
    monkeypatch.setattr(database, "SessionLocal", sessions)
    main.app.dependency_overrides[database.get_db] = get_db

    with sessions() as db:
        db.add_all([
            models.User(email=ADMIN_EMAIL, password_hash=auth.hash_password(ADMIN_PASSWORD), role="admin", is_active=True),
            models.User(email=VIEWER_EMAIL, password_hash=auth.hash_password(VIEWER_PASSWORD), role="viewer", is_active=True),
            models.User(email=OPERATOR_EMAIL, password_hash=auth.hash_password(OPERATOR_PASSWORD), role="operator", is_active=True),
            models.Channel(id=3, url="https://example.com/c3", status="completed"),
            models.Video(id=1, video_id="yt1", channel_id=3, status="completed"),
            models.Video(id=2, video_id="yt2", channel_id=3, status="failed"),
            models.AudioChunk(chunk_id="yt1_0", video_id=1, file_path="yt1_0.wav", transcript_text="نص"),
        ])
        db.commit()

    yield main.app, sessions, redis, TestClient
    main.app.dependency_overrides.clear()


def _login(stack, email, password):
    app, _, _, TestClient = stack
    client = TestClient(app)
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return client, response


def _user_id(stack, email):
    from app import models

    with stack[1]() as db:
        return db.query(models.User).filter_by(email=email).one().id


def test_login_sets_a_strict_http_only_cookie_and_logout_ends_the_session(stack):
    client, response = _login(stack, " Admin@Example.com ", ADMIN_PASSWORD)

    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    token = client.cookies.get("session")
    assert token and not any(token in key for key in stack[2].values)
    assert client.get("/api/v1/auth/me").json()["email"] == ADMIN_EMAIL

    assert client.post("/api/v1/auth/logout").status_code == 204
    client.cookies.set("session", token)
    assert client.get("/api/v1/auth/me").status_code == 401


def test_bad_credentials_are_indistinguishable_and_throttled(stack):
    _, wrong_password = _login(stack, VIEWER_EMAIL, "not-the-password")
    _, unknown_user = _login(stack, "nobody@example.com", "not-the-password")
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()

    _, success = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    assert success.status_code == 200
    for _ in range(5):
        _login(stack, VIEWER_EMAIL, "not-the-password")
    _, locked = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    assert locked.status_code == 429


def test_the_attempt_counter_is_taken_before_the_password_is_checked(stack, monkeypatch):
    from app import auth

    seen = []
    real_verify = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda h, p: seen.append(stack[2].values[auth._failures_key(VIEWER_EMAIL)]) or real_verify(h, p))

    _login(stack, VIEWER_EMAIL, "not-the-password")
    assert seen == [1]


def test_requests_without_a_valid_session_are_rejected(stack):
    app, _, _, TestClient = stack
    client = TestClient(app)
    assert client.get("/api/v1/auth/me").status_code == 401
    client.cookies.set("session", "forged")
    assert client.get("/api/v1/auth/me").status_code == 401


def test_only_admins_manage_users(stack):
    viewer, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)

    assert viewer.get("/api/v1/users/").status_code == 403
    assert viewer.post("/api/v1/users/", json={"email": "x@example.com", "password": "long-enough-1"}).status_code == 403
    assert [u["email"] for u in admin.get("/api/v1/users/").json()] == [ADMIN_EMAIL, OPERATOR_EMAIL, VIEWER_EMAIL]


def test_admin_creates_users_with_validated_input(stack):
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)

    created = admin.post("/api/v1/users/", json={"email": " New@Example.com", "password": "long-enough-1", "role": "operator"})
    assert created.status_code == 201
    assert (created.json()["email"], created.json()["role"]) == ("new@example.com", "operator")
    assert admin.post("/api/v1/users/", json={"email": "new@example.com", "password": "long-enough-1"}).status_code == 409
    assert admin.post("/api/v1/users/", json={"email": "not-an-email", "password": "long-enough-1"}).status_code == 422
    assert admin.post("/api/v1/users/", json={"email": "a@example.com", "password": "short"}).status_code == 422
    assert admin.post("/api/v1/users/", json={"email": "a@example.com", "password": "long-enough-1", "role": "owner"}).status_code == 422

    _, login = _login(stack, "new@example.com", "long-enough-1")
    assert login.status_code == 200


def test_the_last_active_admin_cannot_be_demoted_or_deactivated(stack):
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)
    admin_id = _user_id(stack, ADMIN_EMAIL)
    viewer_id = _user_id(stack, VIEWER_EMAIL)

    assert admin.patch(f"/api/v1/users/{admin_id}", json={"role": "viewer"}).status_code == 409
    assert admin.patch(f"/api/v1/users/{admin_id}", json={"is_active": False}).status_code == 409

    assert admin.patch(f"/api/v1/users/{viewer_id}", json={"role": "admin"}).status_code == 200
    assert admin.patch(f"/api/v1/users/{admin_id}", json={"role": "operator"}).json()["role"] == "operator"
    assert admin.get("/api/v1/users/").status_code == 403
    assert admin.patch("/api/v1/users/999999", json={"role": "viewer"}).status_code == 403


def test_deactivating_or_resetting_a_user_ends_their_sessions(stack):
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)
    viewer, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    viewer_id = _user_id(stack, VIEWER_EMAIL)

    assert admin.patch(f"/api/v1/users/{viewer_id}", json={"password": "reset-password-1"}).status_code == 200
    assert viewer.get("/api/v1/auth/me").status_code == 401

    viewer, _ = _login(stack, VIEWER_EMAIL, "reset-password-1")
    assert admin.patch(f"/api/v1/users/{viewer_id}", json={"is_active": False}).status_code == 200
    assert viewer.get("/api/v1/auth/me").status_code == 401
    _, login = _login(stack, VIEWER_EMAIL, "reset-password-1")
    assert login.status_code == 401
    assert admin.patch("/api/v1/users/999999", json={"role": "viewer"}).status_code == 404


def test_changing_your_password_ends_other_sessions_but_keeps_yours(stack):
    first, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    second, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)

    wrong = first.post("/api/v1/auth/password", json={"current_password": "nope", "new_password": "brand-new-pass-1"})
    assert wrong.status_code == 400
    changed = first.post("/api/v1/auth/password", json={"current_password": VIEWER_PASSWORD, "new_password": "brand-new-pass-1"})
    assert changed.status_code == 204

    assert first.get("/api/v1/auth/me").status_code == 200
    assert second.get("/api/v1/auth/me").status_code == 401
    _, login = _login(stack, VIEWER_EMAIL, "brand-new-pass-1")
    assert login.status_code == 200


def test_create_admin_command_creates_and_recovers_admins(stack, monkeypatch):
    from app import cli, models

    passwords = iter(["recovered-pass-1", "recovered-pass-1", "first-admin-pass", "typo"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(passwords))

    viewer, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    assert cli.main(["create-admin", VIEWER_EMAIL]) == 0
    assert viewer.get("/api/v1/auth/me").status_code == 401
    _, login = _login(stack, VIEWER_EMAIL, "recovered-pass-1")
    assert login.json()["role"] == "admin"

    assert cli.main(["create-admin", "other@example.com"]) == 1
    with stack[1]() as db:
        assert db.query(models.User).filter_by(email="other@example.com").count() == 0
    with pytest.raises(ValueError):
        cli.create_admin("not-an-email", "long-enough-1")


def _dependencies(dependant):
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _dependencies(dependency)


def test_every_route_outside_the_public_list_requires_a_login():
    from fastapi.routing import APIRoute

    from app import auth, main

    unprotected = [
        route.path for route in main.app.routes
        if isinstance(route, APIRoute)
        and route.path not in PUBLIC_ROUTES
        and auth.current_user not in set(_dependencies(route.dependant))
    ]
    assert unprotected == []

    unversioned = [
        route.path for route in main.app.routes
        if isinstance(route, APIRoute)
        and route.path not in {"/", "/health"}
        and not route.path.startswith(f"{main.API_PREFIX}/")
    ]
    assert main.API_PREFIX == "/api/v1"
    assert unversioned == []


def test_viewers_read_operators_work_and_admins_destroy(stack, monkeypatch):
    from app.tasks import download

    monkeypatch.setattr(download.download_video_task, "apply_async", lambda *a, **k: None)
    viewer, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    operator, _ = _login(stack, OPERATOR_EMAIL, OPERATOR_PASSWORD)
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)
    anonymous = stack[3](stack[0])

    assert anonymous.get("/api/v1/stats").status_code == 401
    assert anonymous.get("/health").status_code == 200
    assert viewer.get("/api/v1/stats").status_code == 200
    assert viewer.get("/api/v1/videos/").json()["total"] == 2
    assert viewer.post("/api/v1/videos/retry-failed").status_code == 403
    assert operator.post("/api/v1/videos/retry-failed").status_code == 200

    assert operator.post("/api/v1/settings/", json={}).status_code == 403
    assert operator.post("/api/v1/logs/prune").status_code == 403
    assert operator.delete("/api/v1/videos/1").status_code == 403
    assert operator.delete("/api/v1/channels/3").status_code == 403
    assert admin.delete("/api/v1/videos/999").status_code == 404


def test_only_admins_requeue_a_video_whose_chunks_a_download_would_delete(stack, monkeypatch):
    from app import models
    from app.tasks import download

    monkeypatch.setattr(download.download_video_task, "apply_async", lambda *a, **k: None)
    operator, _ = _login(stack, OPERATOR_EMAIL, OPERATOR_PASSWORD)
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)

    assert operator.post("/api/v1/videos/1/stop").status_code == 409
    assert operator.post("/api/v1/videos/1/reset?force=true").status_code == 403
    assert operator.post("/api/v1/videos/1/retry?force=true").status_code == 403
    assert operator.post("/api/v1/videos/1/refine-vad").status_code == 403
    assert operator.post("/api/v1/chunks/reprocess-lengthy").status_code == 403

    with stack[1]() as db:
        db.get(models.Video, 1).status = "failed"
        db.commit()
    assert operator.post("/api/v1/videos/1/reset").status_code == 403
    assert operator.post("/api/v1/videos/retry-failed").json()["message"] == "Retry triggered for 1 videos"
    with stack[1]() as db:
        assert db.get(models.Video, 1).status == "failed"
        assert db.get(models.Video, 2).status == "pending"

    assert admin.post("/api/v1/videos/1/reset").status_code == 200


def test_successful_changes_are_recorded_with_the_user_who_made_them(stack, monkeypatch):
    from app import models
    from app.tasks import download

    monkeypatch.setattr(download.download_video_task, "apply_async", lambda *a, **k: None)
    viewer, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    operator, _ = _login(stack, OPERATOR_EMAIL, OPERATOR_PASSWORD)
    operator_id = _user_id(stack, OPERATOR_EMAIL)

    viewer.get("/api/v1/videos/")
    viewer.post("/api/v1/videos/retry-failed")
    operator.post("/api/v1/videos/1/reset?force=true")
    operator.post("/api/v1/videos/2/retry?force=false")

    with stack[1]() as db:
        entries = [(log.user_id, log.message) for log in db.query(models.ActivityLog).order_by(models.ActivityLog.id)]
    assert entries == [
        (_user_id(stack, VIEWER_EMAIL), f"{VIEWER_EMAIL}: signed in"),
        (operator_id, f"{OPERATOR_EMAIL}: signed in"),
        (operator_id, f"{OPERATOR_EMAIL}: POST /api/v1/videos/2/retry"),
    ]

    assert all(log["user_id"] is None for log in viewer.get("/api/v1/logs/").json())
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)
    assert f"{OPERATOR_EMAIL}: POST /api/v1/videos/2/retry" in [log["message"] for log in admin.get("/api/v1/logs/").json()]


def test_a_change_after_a_rollback_is_still_answered_and_audited(stack, monkeypatch):
    from app import models
    from app.tasks import download

    monkeypatch.setattr(download.process_channel_task, "apply_async", lambda *a, **k: None)
    operator, _ = _login(stack, OPERATOR_EMAIL, OPERATOR_PASSWORD)

    upload = b"https://example.com/c3\nhttps://example.com/new\n"
    response = operator.post("/api/v1/channels/upload", files={"file": ("channels.txt", upload)})

    assert response.status_code == 200
    with stack[1]() as db:
        messages = [log.message for log in db.query(models.ActivityLog)]
    assert f"{OPERATOR_EMAIL}: POST /api/v1/channels/upload" in messages


def test_sessions_are_never_extended_beyond_their_lifetime(stack):
    viewer, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    for _ in range(3):
        assert viewer.get("/api/v1/auth/me").status_code == 200
    assert not any(key.startswith("session:") for key in getattr(stack[2], "expired", []))


def test_an_admin_resetting_their_own_password_stays_signed_in(stack):
    admin, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)
    other_device, _ = _login(stack, ADMIN_EMAIL, ADMIN_PASSWORD)

    assert admin.patch(f"/api/v1/users/{_user_id(stack, ADMIN_EMAIL)}", json={"password": "own-new-pass-1"}).status_code == 200
    assert admin.get("/api/v1/auth/me").status_code == 200
    assert other_device.get("/api/v1/auth/me").status_code == 401


def test_an_unknown_role_in_the_database_is_refused_not_a_crash(stack):
    from app import models

    viewer, _ = _login(stack, VIEWER_EMAIL, VIEWER_PASSWORD)
    with stack[1]() as db:
        db.query(models.User).filter_by(email=VIEWER_EMAIL).one().role = "owner"
        db.commit()
    assert viewer.get("/api/v1/videos/").status_code == 403
