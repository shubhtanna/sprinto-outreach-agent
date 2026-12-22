"""One-time Google sign-in on your own computer: prints GOOGLE_REFRESH_TOKEN for your .env / hosting settings.

  1. Google Cloud console: enable the Gmail API and the Google Calendar API.
  2. Create an OAuth client of type "Desktop app"; put its id and secret in .env.
  3. python -m app.google_login
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import secrets
import urllib.parse
import webbrowser

import httpx

from app.config import settings
from app.mail.google_auth import SCOPES


def main() -> None:
    if not (settings.google_client_id and settings.google_client_secret):
        raise SystemExit("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env first.")
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    got: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state") == [state]:
                got.update(code=q.get("code", [None])[0], error=q.get("error", [None])[0])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and go back to the terminal.")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": settings.google_client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    print("Opening your browser. If nothing opens, visit:\n" + url)
    webbrowser.open(url)
    while not got:
        srv.handle_request()
    if not got.get("code"):
        raise SystemExit(f"Sign-in failed: {got.get('error')}")
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "client_id": settings.google_client_id, "client_secret": settings.google_client_secret, "code": got["code"],
        "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect})
    r.raise_for_status()
    print("\nAdd this line to .env and to your hosting settings. Treat it like a password:\n")
    print("GOOGLE_REFRESH_TOKEN=" + r.json()["refresh_token"])


if __name__ == "__main__":
    main()
