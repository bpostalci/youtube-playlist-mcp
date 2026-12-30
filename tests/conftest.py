import json

import httplib2
import pytest
from google.oauth2.credentials import Credentials

from youtube_playlist_mcp import auth, server


class FakeYouTube:
    """Stands in for the network: replays queued responses, records requests."""

    def __init__(self):
        self.responses = []
        self.requests = []

    def reply(self, body, status=200):
        self.responses.append((status, body))

    def reply_error(self, status, reason, message):
        error = {"code": status, "message": message, "errors": [{"reason": reason}]}
        self.reply({"error": error}, status)

    def handle(self, http, uri, method="GET", body=None, **kwargs):
        self.requests.append((method, uri, json.loads(body) if body else None))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        status, payload = response
        headers = {"status": str(status), "content-type": "application/json"}
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return httplib2.Response(headers), text.encode()


@pytest.fixture
def youtube_api(monkeypatch):
    fake = FakeYouTube()
    monkeypatch.setattr(
        httplib2.Http, "request", lambda http, *a, **k: fake.handle(http, *a, **k)
    )
    return fake


@pytest.fixture
def token_path(monkeypatch, tmp_path):
    """Point the saved login at a temp folder, never at the real one."""
    path = tmp_path / "config" / "token.json"
    monkeypatch.setattr(auth, "TOKEN_DIR", path.parent)
    monkeypatch.setattr(auth, "TOKEN_PATH", path)
    return path


@pytest.fixture(autouse=True)
def fresh_server(monkeypatch, token_path):
    monkeypatch.setattr(server, "_client", None)


@pytest.fixture
def credentials():
    return Credentials(
        "access",
        refresh_token="refresh",
        client_id="id",
        client_secret="secret",
        token_uri="https://oauth2.example.test/token",
    )
