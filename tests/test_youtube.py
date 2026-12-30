import threading

import httplib2
import pytest

from youtube_playlist_mcp.youtube import YouTubeAPIError, YouTubeClient


def playlist(**extra):
    return {
        "id": "PL1",
        "snippet": {"title": "Old", "description": "Desc", **extra.pop("snippet", {})},
        "status": {"privacyStatus": "private"},
        **extra,
    }


def update(youtube_api, credentials, current, **changes):
    """Run update_playlist and return the (uri, body) it sent."""
    youtube_api.reply({"items": [current]})
    youtube_api.reply(current)
    YouTubeClient(credentials).update_playlist("PL1", **changes)
    method, uri, body = youtube_api.requests[-1]
    assert method == "PUT"
    return uri, body


def test_update_keeps_default_language_and_translations(youtube_api, credentials):
    turkish = {"title": "Eski", "description": "Açıklama"}
    current = playlist(
        snippet={"defaultLanguage": "en"}, localizations={"tr": turkish}
    )

    uri, body = update(youtube_api, credentials, current, title="New")

    assert "localizations" in youtube_api.requests[0][1]
    assert "localizations" in uri
    assert body["localizations"] == {"tr": turkish}
    assert body["snippet"] == {
        "title": "New",
        "description": "Desc",
        "defaultLanguage": "en",
    }


def test_update_keeps_default_language_translation_in_step(youtube_api, credentials):
    current = playlist(
        snippet={"defaultLanguage": "en"},
        localizations={"en": {"title": "Old", "description": "Desc"}},
    )

    _, body = update(youtube_api, credentials, current, title="New")

    assert body["localizations"] == {"en": {"title": "New", "description": "Desc"}}


def test_update_without_translations_sends_none(youtube_api, credentials):
    uri, body = update(youtube_api, credentials, playlist(), description="")

    assert "localizations" not in uri
    assert "localizations" not in body
    assert body["snippet"] == {"title": "Old", "description": ""}


@pytest.mark.parametrize(
    "reason, message",
    [
        ("playlistForbidden", "You may not edit this playlist."),
        ("accessNotConfigured", "YouTube Data API v3 is disabled."),
        ("insufficientPermissions", "Insufficient scopes."),
    ],
)
def test_403_reports_the_real_reason(youtube_api, credentials, reason, message):
    youtube_api.reply_error(403, reason, message)

    with pytest.raises(YouTubeAPIError) as error:
        YouTubeClient(credentials).delete_playlist("PL1")

    assert message in str(error.value)
    assert reason in str(error.value)
    assert "quota" not in str(error.value).lower()
    assert error.value.status_code == 403


def test_403_quota_and_rate_limit_are_told_apart(youtube_api, credentials):
    client = YouTubeClient(credentials)

    youtube_api.reply_error(403, "quotaExceeded", "Quota.")
    with pytest.raises(YouTubeAPIError, match="midnight Pacific"):
        client.list_playlists()

    youtube_api.reply_error(403, "rateLimitExceeded", "Slow down.")
    with pytest.raises(YouTubeAPIError, match="[Tt]oo many requests"):
        client.list_playlists()


def test_403_without_a_json_body(youtube_api, credentials):
    youtube_api.reply("<html>Blocked by proxy</html>", status=403)

    with pytest.raises(YouTubeAPIError) as error:
        YouTubeClient(credentials).list_playlists()

    assert "quota" not in str(error.value).lower()


def test_parallel_calls_use_separate_connections(monkeypatch, credentials):
    # httplib2.Http is not thread-safe. The barrier only opens once all three
    # calls are in flight, so the connections are compared while truly in use.
    in_flight = threading.Barrier(3, timeout=10)
    connections = []

    def request(http, *args, **kwargs):
        connections.append(http)
        in_flight.wait()
        return httplib2.Response({"status": "200"}), b'{"items": []}'

    monkeypatch.setattr(httplib2.Http, "request", request)
    client = YouTubeClient(credentials)
    threads = [
        threading.Thread(target=client.list_playlist_items, args=(f"PL{i}",))
        for i in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len({id(http) for http in connections}) == 3
