import json
import stat

import pytest
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials

from youtube_playlist_mcp import auth, authenticate


@pytest.fixture
def expired_login(token_path, credentials):
    saved = json.loads(credentials.to_json())
    saved["expiry"] = "2020-01-01T00:00:00Z"
    token_path.parent.mkdir()
    token_path.write_text(json.dumps(saved))
    return token_path


def fail_refresh(monkeypatch, error):
    def refresh(self, request):
        raise error

    monkeypatch.setattr(Credentials, "refresh", refresh)


def test_missing_login_asks_to_authenticate():
    with pytest.raises(RuntimeError, match="uv run authenticate"):
        auth.get_credentials()


def test_corrupt_login_asks_to_authenticate(token_path):
    token_path.parent.mkdir()
    token_path.write_text("{broken")

    with pytest.raises(RuntimeError, match="uv run authenticate"):
        auth.get_credentials()


def test_rejected_login_says_why(monkeypatch, expired_login):
    fail_refresh(monkeypatch, RefreshError("invalid_grant: Bad Request", {}))

    with pytest.raises(RuntimeError) as error:
        auth.get_credentials()

    assert "invalid_grant" in str(error.value)
    assert "uv run authenticate" in str(error.value)


@pytest.mark.parametrize(
    "failure",
    [TransportError("no network"), RefreshError("server_error", retryable=True)],
)
def test_temporary_failure_does_not_ask_for_a_new_login(
    monkeypatch, expired_login, failure
):
    fail_refresh(monkeypatch, failure)

    with pytest.raises(RuntimeError) as error:
        auth.get_credentials()

    assert "uv run authenticate" not in str(error.value)
    assert "try again" in str(error.value)


def test_refreshed_login_is_saved_privately(monkeypatch, expired_login):
    expired_login.chmod(0o644)  # how earlier versions left the file

    def refresh(self, request):
        self.token = "renewed"
        self.expiry = None

    monkeypatch.setattr(Credentials, "refresh", refresh)
    auth.get_credentials()

    assert json.loads(expired_login.read_text())["token"] == "renewed"
    assert stat.S_IMODE(expired_login.stat().st_mode) == 0o600
    assert list(expired_login.parent.iterdir()) == [expired_login]


def test_authenticate_logs_in_again_when_login_was_rejected(monkeypatch, expired_login):
    fail_refresh(monkeypatch, RefreshError("invalid_grant: Bad Request", {}))
    logins = []
    monkeypatch.setattr(
        authenticate, "authenticate_interactive", lambda: logins.append(1)
    )

    authenticate.main()

    assert logins == [1]


def test_authenticate_stops_when_google_is_unreachable(
    monkeypatch, expired_login, capsys
):
    fail_refresh(monkeypatch, TransportError("no network"))
    monkeypatch.setattr(
        authenticate, "authenticate_interactive", lambda: pytest.fail("opened login")
    )

    with pytest.raises(SystemExit) as exit_info:
        authenticate.main()

    assert exit_info.value.code == 1
    assert "no network" in capsys.readouterr().err
