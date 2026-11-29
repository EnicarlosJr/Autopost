import jwt
from app.core.security import DEFAULT_TOKEN_HOURS, create_access_token, hash_password, read_access_token, token_hours, verify_password
from app.core.ratelimit import LoginLimiter

def test_password_hash_and_token_round_trip(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "s" * 40)
    encoded = hash_password("correct horse battery staple")
    assert encoded != "correct horse battery staple"
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong", encoded)
    token = create_access_token("admin@localhost")
    assert read_access_token(token) == "admin@localhost"
    assert read_access_token("invalid-token") is None

def test_tokens_are_rejected_without_a_strong_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "s" * 40)
    token = create_access_token("admin@localhost")
    monkeypatch.setenv("JWT_SECRET", "")
    assert read_access_token(token) is None

def test_login_limiter_blocks_after_repeated_failures():
    limiter = LoginLimiter(max_failures=3, window_seconds=60)
    for _ in range(3):
        assert limiter.retry_after("ip|a@b") == 0
        limiter.fail("ip|a@b")
    assert limiter.retry_after("ip|a@b") > 0
    limiter.reset("ip|a@b")
    assert limiter.retry_after("ip|a@b") == 0

def test_token_lifetime_comes_from_env_with_safe_default(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "s" * 40)
    monkeypatch.delenv("TOKEN_HOURS", raising=False)
    assert token_hours() == DEFAULT_TOKEN_HOURS
    monkeypatch.setenv("TOKEN_HOURS", "abc")
    assert token_hours() == DEFAULT_TOKEN_HOURS
    monkeypatch.setenv("TOKEN_HOURS", "0")
    assert token_hours() == DEFAULT_TOKEN_HOURS
    monkeypatch.setenv("TOKEN_HOURS", "720")
    assert token_hours() == 720
    payload = jwt.decode(create_access_token("admin@localhost"), "s" * 40, algorithms=["HS256"])
    import time
    assert 719 * 3600 < payload["exp"] - time.time() <= 720 * 3600
