"""OAuth 2.0 authentication for YouTube Data API v3.

Handles the initial browser-based consent flow, token persistence,
and automatic refresh on subsequent runs.
"""

import logging
import os
import tempfile
from pathlib import Path

from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/youtube"]
TOKEN_DIR = Path.home() / ".config" / "youtube-playlist-mcp"
TOKEN_PATH = TOKEN_DIR / "token.json"


class AuthError(RuntimeError):
    """The saved login can't be used right now; the message says what to do."""


class LoginRequiredError(AuthError):
    """The saved login is missing or dead, so the user has to authenticate."""


def get_client_secret_path() -> Path:
    """Resolve the path to client_secret.json.

    Checks YOUTUBE_CLIENT_SECRET env var first, then falls back to
    ./client_secret.json in the current working directory.
    """
    env_path = os.environ.get("YOUTUBE_CLIENT_SECRET")
    if env_path:
        return Path(env_path)
    return Path("client_secret.json")


def explain_auth_failure(e: GoogleAuthError) -> AuthError:
    """Turn a failed token refresh into an error that says what to do."""
    if isinstance(e, RefreshError) and not e.retryable:
        return LoginRequiredError(
            f"Google rejected the saved YouTube login ({e.args[0]}). "
            "Run 'uv run authenticate' to log in again. If this happens "
            "every 7 days, the OAuth app is in 'Testing' mode: publish it in the "
            "Google Cloud Console."
        )
    return AuthError(
        f"Could not reach Google to renew the YouTube login: {e}. "
        "The saved login was kept. Check your connection and try again."
    )


def get_credentials() -> Credentials:
    """Load the saved login, renewing and re-saving it if it has expired.

    For non-interactive use (the MCP server). Raises LoginRequiredError if the
    user has to authenticate, or AuthError if the problem is temporary.
    """
    if not TOKEN_PATH.exists():
        raise LoginRequiredError(
            "No saved YouTube login found. "
            "Run 'uv run authenticate' first to complete the OAuth flow."
        )

    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    except ValueError as e:
        raise LoginRequiredError(
            f"The saved YouTube login at {TOKEN_PATH} is unreadable ({e}). "
            "Run 'uv run authenticate' to log in again."
        ) from e

    if not creds.valid:
        try:
            creds.refresh(Request())
        except GoogleAuthError as e:
            raise explain_auth_failure(e) from e
        _save_credentials(creds)
        logger.info("Token refreshed successfully")
    return creds


def authenticate_interactive() -> Credentials:
    """Run the full OAuth browser flow and persist the token.

    This opens a browser window for the user to grant consent.
    Should only be needed once; subsequent calls use get_credentials().
    """
    secret_path = get_client_secret_path()
    if not secret_path.exists():
        raise FileNotFoundError(
            f"Client secret file not found at {secret_path}. "
            "Download it from Google Cloud Console and set YOUTUBE_CLIENT_SECRET "
            "or place it in the current directory as client_secret.json."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    creds = flow.run_local_server(port=0)
    _save_credentials(creds)
    logger.info("Authentication successful — token saved to %s", TOKEN_PATH)
    return creds


def _save_credentials(creds: Credentials) -> None:
    """Persist credentials to disk, readable only by the current user."""
    TOKEN_DIR.mkdir(parents=True, exist_ok=True)
    # mkstemp creates the file as 0600. Replacing the old file also fixes
    # tokens saved world-readable by earlier versions.
    fd, temp_path = tempfile.mkstemp(dir=TOKEN_DIR)
    with os.fdopen(fd, "w") as f:
        f.write(creds.to_json())
    os.replace(temp_path, TOKEN_PATH)
