"""The first journey of a user against the offline stack (`make e2e-up`), as a web client runs it: `make e2e-journey`.

Register through Mailpit, connect Spotify, subscribe a device to the push notifications, import a streaming history,
which notifies the device, tag its tracks, build a taste profile, create a discovery playlist, whose tracks the stubs
decide, then show its album covers. Another user then logs in with Google.
"""

import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any
from typing import Final
from urllib.parse import parse_qs
from urllib.parse import urlsplit

import httpx

import http_ece
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import PublicFormat

API_URL: Final[str] = "http://127.0.0.1:8010/api/v1"
MAILPIT_URL: Final[str] = "http://127.0.0.1:8035/api/v1"
WIREMOCK_ADMIN_URL: Final[str] = "http://127.0.0.1:8090/__admin"
# As the workers reach WireMock, inside the network of the stack
PUSH_ORIGIN: Final[str] = "http://wiremock:8080"
REDIRECT_URI: Final[str] = "http://127.0.0.1:3000/spotify/callback"
GOOGLE_AUTH_URL: Final[str] = "http://127.0.0.1:8090/google/auth"
GOOGLE_REDIRECT_URI: Final[str] = "http://127.0.0.1:3000/login/google"
ARCHIVE: Final[Path] = Path(__file__).parent / "assets" / "streaming-history.zip"
TIMEOUT_SECONDS: Final[int] = 120
# What the advisor stubs pick, among what the search stubs find
PLAYLIST_TRACKS: Final[set[str]] = {
    "Glass Meridian",
    "Snowline Radio",
    "Pale Fire Waltz",
    "Compass Rose",
    "Harbour Lights Suite",
    "Longitude",
    "Deck Lamps",
    "Salt Air Static",
    "Last Boat Home",
    "Orbit Letters",
}


def main() -> None:
    email = f"e2e-{uuid.uuid4().hex[:8]}@example.com"

    with httpx.Client(base_url=API_URL, timeout=30) as client:
        _step(f"Register {email}")
        client.post("/users/register", json={"email": email, "locale": "en"}).raise_for_status()
        token = _read_link_token(email)
        response = client.post("/users/register/confirm", json={"token": token, "password": "e2e-password"})
        response.raise_for_status()
        client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"

        _step("Connect Spotify")
        response = client.post("/spotify/connect", params={"redirect_uri": REDIRECT_URI})
        response.raise_for_status()
        # The browser's part: the provider's page sends it back to the client with the code
        response = httpx.get(response.json()["authorization_url"])
        if response.status_code != httpx.codes.FOUND:
            raise SystemExit(f"The authorize page answered {response.status_code}, not a redirect")

        callback = parse_qs(urlsplit(response.headers["Location"]).query)
        client.post(
            "/spotify/connect/complete",
            params={"redirect_uri": REDIRECT_URI},
            json={"code": callback["code"][0], "state": callback["state"][0]},
        ).raise_for_status()

        _step("Subscribe a device to the push notifications")
        # The browser's part: its push service gives the address, itself the keys
        push_path = f"/push/{uuid.uuid4()}"
        device_key = ec.generate_private_key(ec.SECP256R1())
        device_point = device_key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        device_auth = os.urandom(16)

        client.get("/users/me/push-subscription/public-key").raise_for_status()

        client.put(
            "/users/me/push-subscription",
            json={
                "endpoint": f"{PUSH_ORIGIN}{push_path}",
                "keys": {"p256dh": _to_base64url(device_point), "auth": _to_base64url(device_auth)},
            },
        ).raise_for_status()

        _step("Import the streaming history")
        with ARCHIVE.open("rb") as archive:
            response = client.post("/tracks/streaming-history", files={"archive": (ARCHIVE.name, archive)})

        job = _wait_for_job(client, response)
        print(f"  {job['result']['tracks_created']} tracks, {job['result']['plays_created']} plays")

        _step("Receive the notification of its end")
        push = _wait_for_push(push_path)
        headers = {name.lower(): value for name, value in push["headers"].items()}
        if not headers["authorization"].startswith("vapid ") or headers["content-encoding"] != "aes128gcm":
            raise SystemExit("The push is not signed or not encrypted")

        content = http_ece.decrypt(
            base64.b64decode(push["bodyAsBase64"]),
            private_key=device_key,
            auth_secret=device_auth,
            version="aes128gcm",
        )
        notification = json.loads(content)
        if notification != {"kind": job["kind"], "job_id": job["id"], "status": "done"}:
            raise SystemExit(f"Unexpected notification: {notification}")
        print(f"  {notification['kind']}: {notification['status']}")

        _step("Tag the tracks")
        subprocess.run(["make", "--no-print-directory", "e2e-enrich"], check=True)

        _step("Build a taste profile")
        job = _wait_for_job(client, client.post("/taste-profiles", json={"title": "Night Harbour"}))
        print(f"  Profile '{job['result']['name']}' from {job['result']['tracks_count']} tracks")

        _step("Create a discovery playlist")
        job = _wait_for_job(client, client.post("/playlists/discovery", json={}))
        playlist = client.get(f"/playlists/{job['result']['playlist_id']}").raise_for_status().json()
        tracks = {track["name"] for track in playlist["tracks"]}
        if tracks != PLAYLIST_TRACKS:
            raise SystemExit(f"Unexpected playlist tracks: {sorted(tracks)}")
        print(f"  '{playlist['title']}': {len(tracks)} tracks")

        first_track_ids = {link["provider_id"] for link in playlist["tracks"][0]["provider_links"]}
        if playlist["cover_provider_id"] not in first_track_ids:
            raise SystemExit(f"Unexpected playlist cover: {playlist['cover_provider_id']}")

        _step("Show the album covers")
        track_ids = {link["provider_id"] for track in playlist["tracks"] for link in track["provider_links"]}
        response = client.get("/tracks/covers", params={"provider": "spotify", "ids": sorted(track_ids)})
        covers = response.raise_for_status().json()["covers"]
        if {track_id for track_id, cover in covers.items() if cover} != track_ids:
            raise SystemExit(f"Unexpected album covers: {covers}")
        if not covers.get(playlist["cover_provider_id"]):
            raise SystemExit("The playlist has no album cover")
        print(f"  {len(covers)} covers")

    with httpx.Client(base_url=API_URL, timeout=30) as client:
        _step("Log in with Google")
        # The browser's part: it draws the secrets of the login, and Google's page sends it back with the code
        state, nonce, code_verifier = secrets.token_urlsafe(), secrets.token_urlsafe(), secrets.token_urlsafe(48)

        response = httpx.get(
            GOOGLE_AUTH_URL,
            params={
                "client_id": "e2e-google-client-id",
                "response_type": "code",
                "scope": "openid email",
                "redirect_uri": GOOGLE_REDIRECT_URI,
                "state": state,
                "nonce": nonce,
                "code_challenge": _to_base64url(hashlib.sha256(code_verifier.encode()).digest()),
                "code_challenge_method": "S256",
            },
        )
        if response.status_code != httpx.codes.FOUND:
            raise SystemExit(f"Google's page answered {response.status_code}, not a redirect")

        callback = parse_qs(urlsplit(response.headers["Location"]).query)
        if callback["state"] != [state]:
            raise SystemExit("Google's page gave another state back")

        response = client.post(
            "/users/login/google",
            json={
                "code": callback["code"][0],
                "code_verifier": code_verifier,
                "nonce": nonce,
                "redirect_uri": GOOGLE_REDIRECT_URI,
                "locale": "en",
            },
        ).raise_for_status()
        client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"

        account = client.get("/users/me").raise_for_status().json()
        if account["has_password"]:
            raise SystemExit("An account opened with Google has a password")
        print(f"  {account['email']}")

    _step("Journey done")


def _step(title: str) -> None:
    print(f"==> {title}", flush=True)


def _read_link_token(email: str) -> str:
    """Returns the secret of the link the last email to `email` holds, waiting for it to arrive."""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        response = httpx.get(f"{MAILPIT_URL}/search", params={"query": f'to:"{email}"'}).raise_for_status()
        if messages := response.json()["messages"]:
            message = httpx.get(f"{MAILPIT_URL}/message/{messages[0]['ID']}").raise_for_status().json()
            if match := re.search(r"#token=(\S+)", message["Text"]):
                return match[1]
        time.sleep(1)

    raise SystemExit(f"No email with a link reached {email}")


def _to_base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def _wait_for_push(path: str) -> dict[str, Any]:
    """Returns the one push WireMock received on a device's path, waiting for it: it leaves once the job has ended."""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        response = httpx.post(f"{WIREMOCK_ADMIN_URL}/requests/find", json={"urlPath": path}).raise_for_status()
        pushes: list[dict[str, Any]] = response.json()["requests"]
        if len(pushes) > 1:
            raise SystemExit(f"{len(pushes)} pushes for one job")
        if pushes:
            return pushes[0]
        time.sleep(1)

    raise SystemExit("No push reached the device")


def _wait_for_job(client: httpx.Client, response: httpx.Response) -> dict[str, Any]:
    """Polls the job a `202` answered until it ends, at the pace its `Retry-After` asks."""
    # The job's JSON, read as a client reads it: no schema of ours on this side of the API
    job: dict[str, Any] = response.raise_for_status().json()

    deadline = time.monotonic() + TIMEOUT_SECONDS
    while job["status"] in {"pending", "running"}:
        if time.monotonic() > deadline:
            raise SystemExit(f"Job {job['id']} ({job['kind']}) still {job['status']}")

        time.sleep(int(response.headers.get("Retry-After", 1)))
        response = client.get(f"/jobs/{job['id']}").raise_for_status()
        job = response.json()

    if job["status"] != "done":
        raise SystemExit(f"Job {job['id']} ({job['kind']}) failed: {job['error']}")

    return job


if __name__ == "__main__":
    main()
