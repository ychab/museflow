"""The first journey of a user against the offline stack (`make e2e-up`), as a web client runs it: `make e2e-journey`.

Register through Mailpit, connect Spotify, import a streaming history, tag its tracks, build a taste profile,
create a discovery playlist, whose tracks the stubs decide, then show its album covers.
"""

import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any
from typing import Final
from urllib.parse import parse_qs
from urllib.parse import urlsplit

import httpx

API_URL: Final[str] = "http://127.0.0.1:8010/api/v1"
MAILPIT_URL: Final[str] = "http://127.0.0.1:8035/api/v1"
REDIRECT_URI: Final[str] = "http://127.0.0.1:3000/spotify/callback"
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

        _step("Import the streaming history")
        with ARCHIVE.open("rb") as archive:
            response = client.post("/tracks/streaming-history", files={"archive": (ARCHIVE.name, archive)})

        job = _wait_for_job(client, response)
        print(f"  {job['result']['tracks_created']} tracks, {job['result']['plays_created']} plays")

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
