import asyncio
import threading
import time

import pytest
from fastmcp import Client
from google.auth.exceptions import RefreshError, TransportError

from youtube_playlist_mcp import server


def call(name, **arguments):
    async def run():
        async with Client(server.mcp) as client:
            return await client.call_tool(name, arguments, raise_on_error=False)

    return asyncio.run(run())


def call_error(name, **arguments):
    result = call(name, **arguments)
    assert result.is_error
    return result.content[0].text


def test_new_login_is_picked_up_without_a_restart(
    monkeypatch, youtube_api, credentials
):
    monkeypatch.setattr(server, "get_credentials", lambda: credentials)
    youtube_api.responses.append(RefreshError("invalid_grant: Bad Request", {}))
    youtube_api.reply({"items": []})

    error = call_error("get_playlist", playlist_id="PL1")
    dead_client = server._client
    call("get_playlist", playlist_id="PL1")

    assert "invalid_grant" in error
    assert "uv run authenticate" in error
    assert dead_client is None
    assert server._client is not None


def test_network_trouble_keeps_the_login(monkeypatch, youtube_api, credentials):
    monkeypatch.setattr(server, "get_credentials", lambda: credentials)
    youtube_api.responses.append(TransportError("no network"))

    error = call_error("get_playlist", playlist_id="PL1")

    assert "no network" in error
    assert "uv run authenticate" not in error
    assert server._client is not None


def test_parallel_first_calls_load_the_login_once(monkeypatch, credentials):
    loads = []

    def slow_load():
        loads.append(1)
        time.sleep(0.05)
        return credentials

    monkeypatch.setattr(server, "get_credentials", slow_load)
    threads = [threading.Thread(target=server._get_client) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert loads == [1]


def test_tools_say_whether_they_change_or_destroy_anything():
    async def run():
        async with Client(server.mcp) as client:
            return await client.list_tools()

    hints = {t.name: t.annotations.model_dump(by_alias=True) for t in asyncio.run(run())}
    read_only = {name for name, hint in hints.items() if hint["readOnlyHint"]}
    destructive = {name for name, hint in hints.items() if hint["destructiveHint"]}

    assert read_only == {
        "list_playlists",
        "get_playlist",
        "list_playlist_items",
        "search_videos",
    }
    assert destructive == {
        "update_playlist",
        "delete_playlist",
        "remove_video_from_playlist",
    }
    # Clients assume "destructive" when a writing tool leaves the hint out.
    assert all(
        hint["destructiveHint"] is not None
        for name, hint in hints.items()
        if name not in read_only
    )


def test_youtube_failure_is_a_real_error(monkeypatch, youtube_api, credentials):
    monkeypatch.setattr(server, "get_credentials", lambda: credentials)
    youtube_api.reply_error(403, "playlistForbidden", "Not your playlist.")

    error = call_error("delete_playlist", playlist_id="PL1", confirm=True)

    assert "Not your playlist." in error


def test_missing_login_is_a_real_error():
    assert "uv run authenticate" in call_error("list_playlists")


VIDEO = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "name, arguments, mentions",
    [
        ("list_playlists", {"max_results": -5}, "max_results"),
        ("list_playlist_items", {"playlist_id": "PL1", "max_results": 0}, "max_results"),
        ("get_playlist", {"playlist_id": "PL1", "max_items": 0}, "max_items"),
        ("get_playlist", {"playlist_id": ""}, "playlist_id"),
        ("search_videos", {"query": "x", "max_results": 51}, "max_results"),
        ("search_videos", {"query": ""}, "query"),
        ("create_playlist", {"title": ""}, "title"),
        ("create_playlist", {"title": "x" * 151}, "title"),
        ("create_playlist", {"title": "x", "privacy": "secret"}, "privacy"),
        ("update_playlist", {"playlist_id": "PL1", "privacy": "secret"}, "privacy"),
        ("update_playlist", {"playlist_id": "PL1"}, "Nothing to update"),
        ("delete_playlist", {"playlist_id": "PL1"}, "confirm"),
        (
            "add_video_to_playlist",
            {"playlist_id": "PL1", "video_id": f"https://youtu.be/{VIDEO}"},
            "video_id",
        ),
        (
            "add_video_to_playlist",
            {"playlist_id": "PL1", "video_id": VIDEO, "position": -1},
            "position",
        ),
        (
            "move_video_in_playlist",
            {"playlist_item_id": "I1", "new_position": -1},
            "new_position",
        ),
    ],
)
def test_bad_input_is_rejected_before_calling_youtube(
    monkeypatch, youtube_api, credentials, name, arguments, mentions
):
    monkeypatch.setattr(server, "get_credentials", lambda: credentials)

    assert mentions in call_error(name, **arguments)
    assert youtube_api.requests == []
