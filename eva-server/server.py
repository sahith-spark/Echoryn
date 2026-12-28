import os
import re
import json
import hmac

from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

TOKEN = os.environ.get("EVA_SERVER_TOKEN", "")

CATALOGUE = Path(
    os.environ.get("EVA_CATALOGUE", "catalogue.json")
)


def load_catalogue():
    if not CATALOGUE.exists():
        return []

    tracks = json.loads(
        CATALOGUE.read_text(encoding="utf-8")
    )

    if not isinstance(tracks, list):
        raise ValueError("Invalid catalogue")

    seen = set()

    for track in tracks:
        track_id = track["id"]

        if not re.fullmatch(
            r"[a-zA-Z0-9_-]{1,100}", track_id
        ):
            raise ValueError("Invalid track ID")

        if track_id in seen:
            raise ValueError("Duplicate track ID")

        seen.add(track_id)

        url = urlsplit(track["url"])

        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
        ):
            raise ValueError("HTTPS stream required")

        if track["format"] != "flac":
            raise ValueError("FLAC source required")

    return tracks


class EvaServer(BaseHTTPRequestHandler):

    server_version = "EVA-Listen/1.0"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def reply(self, status, data):
        body = json.dumps(
            data, ensure_ascii=False
        ).encode("utf-8")

        self.send_response(status)
        self.send_header(
            "Content-Type", "application/json"
        )
        self.send_header(
            "Content-Length", str(len(body))
        )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        provided = self.headers.get(
            "Authorization", ""
        )

        expected = "Bearer " + TOKEN

        return (
            len(TOKEN) >= 32
            and hmac.compare_digest(
                provided.encode("utf-8"),
                expected.encode("utf-8")
            )
        )

    def do_GET(self):

        if not self.authorized():
            return self.reply(
                401, {"error": "Unauthorized"}
            )

        request = urlsplit(self.path)
        path = request.path

        if path == "/manifest.json":
            return self.reply(200, {
                "id": "eva.catalogue",
                "name": "EVA Private Music",
                "version": "1.0.0",
                "resources": ["search", "stream"],
                "allowDownloads": False,
                "checkValidLossless": False
            })

        try:
            tracks = load_catalogue()
        except Exception:
            return self.reply(
                503, {"error": "Catalogue unavailable"}
            )

        if path == "/search":

            query = parse_qs(
                request.query
            ).get("q", [""])[0].strip().casefold()

            if not query:
                return self.reply(
                    200, {"tracks": []}
                )

            if len(query) > 200:
                return self.reply(
                    400, {"error": "Query too long"}
                )

            matches = []

            for track in tracks:

                searchable = " ".join([
                    track.get("title", ""),
                    track.get("artist", ""),
                    track.get("album", "")
                ]).casefold()

                if all(
                    word in searchable
                    for word in query.split()
                ):
                    matches.append({
                        "id": track["id"],
                        "title": track.get("title", ""),
                        "artist": track.get("artist", ""),
                        "album": track.get("album", ""),
                        "format": "flac"
                    })

                if len(matches) >= 50:
                    break

            return self.reply(
                200, {"tracks": matches}
            )

        if path.startswith("/stream/"):

            track_id = path.removeprefix("/stream/")

            for track in tracks:
                if track["id"] == track_id:
                    return self.reply(200, {
                        "url": track["url"],
                        "format": "flac",
                        "codec": "flac",
                        "container": "flac",
                        "encrypted": False
                    })

            return self.reply(
                404, {"error": "Track not found"}
            )

        return self.reply(
            404, {"error": "Not found"}
        )


if __name__ == "__main__":

    if len(TOKEN) < 32:
        raise SystemExit(
            "EVA_SERVER_TOKEN must be at least 32 characters"
        )

    load_catalogue()

    server = ThreadingHTTPServer(
        ("127.0.0.1", 8765), EvaServer
    )

    print("EVA PRIVATE MUSIC SERVER READY")

    server.serve_forever()
