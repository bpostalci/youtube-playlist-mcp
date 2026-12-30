"""YouTube Playlist MCP Server.

Exposes YouTube Data API v3 playlist operations as MCP tools
via FastMCP. All tools return clean JSON-serializable dicts and raise
ToolError on failure.
"""

import logging
import sys
import threading
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from google.auth.exceptions import GoogleAuthError
from pydantic import Field

from youtube_playlist_mcp.auth import (
    LoginRequiredError,
    explain_auth_failure,
    get_credentials,
)
from youtube_playlist_mcp.youtube import YouTubeAPIError, YouTubeClient

# Log to stderr only — stdout is reserved for MCP protocol
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)

mcp = FastMCP("YouTube Playlist Manager")

TOOL_ERRORS = (YouTubeAPIError, RuntimeError, GoogleAuthError)

# Hints that let MCP clients ask the user before a risky call.
READ_ONLY = {"readOnlyHint": True}
ADDS = {"readOnlyHint": False, "destructiveHint": False}
REORDERS = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True}
DESTROYS = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True}

# Checked before a tool runs, so bad input never costs YouTube quota.
Id = Annotated[str, Field(min_length=1)]
VideoId = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9_-]+$", description="A video ID, not a link.")
]
Title = Annotated[str, Field(min_length=1, max_length=150)]
Description = Annotated[str, Field(max_length=5000)]
Privacy = Literal["public", "private", "unlisted"]
Count = Annotated[int, Field(ge=1)]
Position = Annotated[int, Field(ge=0)]

_client: YouTubeClient | None = None
_client_lock = threading.Lock()


def _get_client() -> YouTubeClient:
    """Lazy-init the YouTube client with cached credentials."""
    global _client
    with _client_lock:
        if _client is None:
            creds = get_credentials()
            _client = YouTubeClient(creds)
            logger.info("YouTube client initialized")
        return _client


def _tool_error(e: Exception) -> ToolError:
    """Turn an exception into an error the MCP client sees as a failed call."""
    global _client
    if isinstance(e, GoogleAuthError):
        e = explain_auth_failure(e)
        if isinstance(e, LoginRequiredError):
            _client = None  # so the next call picks up a new login
    return ToolError(str(e))


@mcp.tool(annotations=READ_ONLY)
def list_playlists(max_results: Count = 50) -> list[dict]:
    """List your YouTube playlists.

    Returns a list of playlists with fields: id, title, description,
    privacy (public/private/unlisted), item_count, published_at.

    When the user asks to see their playlists, unless they want another format:
    - Start with one line: the total and how many are private, public, unlisted.
    - Group the playlists by topic, judging by title. Give each group a heading
      with its playlist count, then a markdown table.
    - Table columns: Playlist, Videos, Public. One playlist per row, most videos
      first. Under Public write "yes" or "unlisted"; leave private ones blank.
    - Include every playlist. Never run several together on one line.

    Args:
        max_results: Maximum number of playlists to return (default 50).
    """
    try:
        return _get_client().list_playlists(max_results=max_results)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=READ_ONLY)
def get_playlist(playlist_id: Id, max_items: Count = 25) -> dict:
    """Get detailed info about a specific playlist including its items.

    Returns: id, title, description, privacy, item_count, published_at,
    channel_title, and an items list (each with playlist_item_id, video_id,
    title, channel_title, position, added_at).

    Args:
        playlist_id: The YouTube playlist ID (e.g. "PLxxxxxxxx").
        max_items: Max number of items to include (default 25).
    """
    try:
        return _get_client().get_playlist(playlist_id, max_items=max_items)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=READ_ONLY)
def list_playlist_items(playlist_id: Id, max_results: Count = 50) -> list[dict]:
    """List videos in a playlist with pagination.

    Returns a list of items, each with: playlist_item_id, video_id,
    title, channel_title, position, added_at.

    Args:
        playlist_id: The YouTube playlist ID.
        max_results: Maximum items to return (default 50, max 50 per page).
    """
    try:
        return _get_client().list_playlist_items(playlist_id, max_results=max_results)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=ADDS)
def create_playlist(
    title: Title, description: Description = "", privacy: Privacy = "private"
) -> dict:
    """Create a new YouTube playlist.

    Returns the created playlist: id, title, description, privacy.
    Costs 50 quota units.

    Args:
        title: Playlist title.
        description: Playlist description (default empty).
        privacy: One of "public", "private", or "unlisted" (default "private").
    """
    try:
        return _get_client().create_playlist(title, description, privacy)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=DESTROYS)
def update_playlist(
    playlist_id: Id,
    title: Title | None = None,
    description: Description | None = None,
    privacy: Privacy | None = None,
) -> dict:
    """Update a playlist's title, description, or privacy status.

    Only the provided fields are changed; others remain as-is.
    Returns the updated playlist: id, title, description, privacy.
    Costs 50 quota units.

    Args:
        playlist_id: The playlist ID to update.
        title: New title (optional).
        description: New description (optional).
        privacy: New privacy status — "public", "private", or "unlisted" (optional).
    """
    if title is None and description is None and privacy is None:
        raise ToolError(
            "Nothing to update. Provide a title, description or privacy status."
        )
    try:
        return _get_client().update_playlist(playlist_id, title, description, privacy)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=DESTROYS)
def delete_playlist(playlist_id: Id, confirm: bool = False) -> dict:
    """Delete a YouTube playlist. This action is irreversible.

    You MUST set confirm=True to actually delete. Returns {"deleted": true}
    on success. Costs 50 quota units.

    Args:
        playlist_id: The playlist ID to delete.
        confirm: Safety flag — must be True to proceed with deletion.
    """
    if not confirm:
        raise ToolError(
            "Deletion not confirmed. Set confirm=True to delete this playlist. "
            "This action is irreversible."
        )
    try:
        return _get_client().delete_playlist(playlist_id)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=ADDS)
def add_video_to_playlist(
    playlist_id: Id, video_id: VideoId, position: Position | None = None
) -> dict:
    """Add a video to a playlist.

    Returns the new item: playlist_item_id, video_id, title, position.
    Costs 50 quota units.

    Args:
        playlist_id: Target playlist ID.
        video_id: YouTube video ID to add (e.g. "dQw4w9WgXcQ").
        position: 0-based position to insert at (optional, appends to end if omitted).
    """
    try:
        return _get_client().add_video_to_playlist(playlist_id, video_id, position)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=DESTROYS)
def remove_video_from_playlist(playlist_item_id: Id) -> dict:
    """Remove a video from a playlist.

    Use list_playlist_items to find the playlist_item_id first.
    Returns {"deleted": true} on success. Costs 50 quota units.

    Args:
        playlist_item_id: The playlist item ID (NOT the video ID).
            Get this from list_playlist_items.
    """
    try:
        return _get_client().remove_video_from_playlist(playlist_item_id)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=REORDERS)
def move_video_in_playlist(playlist_item_id: Id, new_position: Position) -> dict:
    """Move a video to a different position within its playlist.

    Returns the updated item: playlist_item_id, video_id, title, new_position.
    Costs 50 quota units.

    Args:
        playlist_item_id: The playlist item ID to move.
        new_position: 0-based target position.
    """
    try:
        return _get_client().move_video_in_playlist(playlist_item_id, new_position)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


@mcp.tool(annotations=READ_ONLY)
def search_videos(
    query: Annotated[str, Field(min_length=1)],
    max_results: Annotated[int, Field(ge=1, le=50)] = 10,
) -> list[dict]:
    """Search YouTube for videos.

    Returns a list of results, each with: video_id, title, channel_title,
    description, published_at. Use the video_id to add videos to playlists.
    Costs 100 quota units.

    Args:
        query: Search query string.
        max_results: Maximum results to return (default 10, max 50).
    """
    try:
        return _get_client().search_videos(query, max_results=max_results)
    except TOOL_ERRORS as e:
        raise _tool_error(e) from e


def main() -> None:
    """Entry point for the MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
