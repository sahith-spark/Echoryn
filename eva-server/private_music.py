#!/usr/bin/env python3
"""EVA Private Music: serve your own authorized native FLAC library.
Run behind a private HTTPS reverse proxy. No external Python dependencies.
"""
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True)
class Track:
    path: Path
    id: str
    title: str
    artist: str
    album: str
    rate: int
    bits: int
    channels: int
    samples: int
    size: int
    modified: int

    @property
    def duration(self):
        return self.samples / self.rate if self.samples else None

    @property
    def quality(self):
        return f"{self.bits}-bit {self.rate / 1000:g} kHz FLAC"

    def row(self):
        return dict(id=self.id, title=self.title, artist=self.artist, album=self.album,
                    duration=self.duration, format="flac", audioQuality=self.quality)


def tags_from_block(data):
    offset = 0
    def number():
        nonlocal offset
        value = struct.unpack_from('<I', data, offset)[0]
        offset += 4
        return value
    def string():
        nonlocal offset
        length = number()
        if length > len(data) - offset:
            raise ValueError('Truncated Vorbis comment')
        value = data[offset:offset + length].decode('utf-8', errors='replace')
        offset += length
        return value
    string()  # vendor
    count = number()
    if count > 20000:
        raise ValueError('Too many comments')
    tags = {}
    for _ in range(count):
        k, sep, v = string().partition('=')
        if sep and k.upper() in ('TITLE', 'ARTIST', 'ALBUM'):
            tags.setdefault(k.upper(), v[:500])
    return tags


def read_track(root, path):
    # Resolve and contain every indexed path. Never serve arbitrary client paths.
    path = path.resolve(strict=True)
    relative = path.relative_to(root)
    if not path.is_file():
        raise ValueError('Not a regular file')
    stat = path.stat()
    tags = {}
    info = None
    with path.open('rb') as f:
        if f.read(4) != b'fLaC':
            raise ValueError('Not native FLAC')
        for i in range(256):
            header = f.read(4)
            if len(header) != 4:
                raise ValueError('Truncated FLAC metadata')
            kind = header[0] & 127
            last = header[0] & 128
            length = int.from_bytes(header[1:], 'big')
            if f.tell() + length > stat.st_size:
                raise ValueError('Truncated FLAC block')
            if i == 0 and (kind != 0 or length != 34):
                raise ValueError('Missing STREAMINFO')
            if kind == 0:
                if info is not None or length != 34:
                    raise ValueError('Invalid STREAMINFO')
                block = f.read(length)
                n = int.from_bytes(block[10:18], 'big')
                info = (n >> 44, ((n >> 36) & 31) + 1,
                        ((n >> 41) & 7) + 1, n & ((1 << 36) - 1))
            elif kind == 4 and length <= 2 * 1024 * 1024:
                try:
                    tags.update(tags_from_block(f.read(length)))
                except (ValueError, struct.error):
                    pass
            else:
                f.seek(length, 1)
            if last:
                break
        else:
            raise ValueError('Too many FLAC metadata blocks')
        if f.tell() >= stat.st_size:
            raise ValueError('No audio frames')
    rate, bits, channels, samples = info
    if not (8000 <= rate <= 384000 and 8 <= bits <= 32 and 1 <= channels <= 8):
        raise ValueError('Unsupported FLAC metadata')
    ident = hashlib.sha256(relative.as_posix().encode('utf-8')).hexdigest()[:40]
    return Track(path, ident, tags.get('TITLE') or path.stem, tags.get('ARTIST', ''),
                 tags.get('ALBUM', ''), rate, bits, channels, samples, stat.st_size,
                 stat.st_mtime_ns)


def catalogue(root):
    tracks = {}
    skipped = 0
    for path in sorted(root.rglob('*')):
        if path.suffix.lower() != '.flac':
            continue
        try:
            track = read_track(root, path)
            tracks[track.id] = track
        except (OSError, ValueError, struct.error):
            skipped += 1
    return tracks, skipped


def validate_origin(value):
    url = urlsplit(value)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password
            or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('Use an HTTPS origin, without a path, query, or credentials')
    return value.rstrip('/')


def get_token(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        token = path.read_text(encoding='ascii').strip()
    else:
        token = secrets.token_urlsafe(32)
        with os.fdopen(fd, 'w', encoding='ascii') as f:
            f.write(token + '\n')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', token):
        raise ValueError('Invalid token file')
    return token


class PrivateServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, root, origin, token):
        self.root = root
        self.origin = origin
        self.token = token
        self.tracks, self.skipped = catalogue(root)
        super().__init__(address, Handler)

    def signature(self, ident, expiry):
        msg = f'eva-flac-v1:{ident}:{expiry}'.encode('ascii')
        return hmac.new(self.token.encode('ascii'), msg, hashlib.sha256).hexdigest()

    def stream_url(self, ident):
        expiry = int(time.time()) + 12 * 60 * 60
        return (f'{self.origin}/audio/{ident}.flac?exp={expiry}'
                f'&sig={self.signature(ident, expiry)}')


class Handler(BaseHTTPRequestHandler):
    server_version = 'EVA-Private/1.0'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *args):
        # Paths can contain private credentials. Do not log them.
        pass

    def reply(self, status, obj, head=False):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        if not head:
            self.wfile.write(data)

    def do_GET(self):
        self.dispatch(False)

    def do_HEAD(self):
        self.dispatch(True)

    def dispatch(self, head):
        try:
            self.route(head)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def route(self, head):
        req = urlsplit(self.path)
        parts = req.path.split('/')[1:]
        query = parse_qs(req.query)
        if len(parts) == 2 and parts[0] == 'audio' and re.fullmatch(r'[a-f0-9]{40}\.flac', parts[1]):
            ident = parts[1][:-5]
            try:
                expiry = int(query.get('exp', ['0'])[0])
                sig = query.get('sig', [''])[0]
            except ValueError:
                return self.reply(401, {'error': 'Unauthorized'}, head)
            if (not int(time.time()) <= expiry <= int(time.time()) + 43200
                    or not re.fullmatch(r'[a-f0-9]{64}', sig)
                    or not hmac.compare_digest(sig, self.server.signature(ident, expiry))):
                return self.reply(401, {'error': 'Unauthorized'}, head)
            track = self.server.tracks.get(ident)
            return self.audio(track, head) if track else self.reply(404, {'error': 'Not found'}, head)
        # Existing EVA/BitChord add-on client uses /{private-token}/manifest.json, etc.
        if len(parts) >= 2 and parts[0] == 'eva' and re.fullmatch(r'[A-Za-z0-9_-]{43,128}', parts[1]):
            authorized = hmac.compare_digest(parts[1], self.server.token)
            parts = parts[2:]
        else:
            provided = self.headers.get('Authorization', '')
            authorized = hmac.compare_digest(provided.encode('utf-8'),
                                              ('Bearer ' + self.server.token).encode('ascii'))
        if not authorized:
            return self.reply(401, {'error': 'Unauthorized'}, head)
        if parts == ['manifest.json']:
            return self.reply(200, {'id': 'eva.catalogue', 'name': 'EVA Private Lossless',
                                    'version': '1.1.0', 'resources': ['search', 'stream'],
                                    'allowDownloads': False, 'checkValidLossless': False}, head)
        if parts == ['search']:
            q = query.get('q', [''])[0].strip().casefold()
            if len(q) > 200:
                return self.reply(400, {'error': 'Query too long'}, head)
            rows = []
            if q:
                for track in self.server.tracks.values():
                    haystack = ' '.join((track.title, track.artist, track.album)).casefold()
                    if all(word in haystack for word in q.split()):
                        rows.append(track.row())
                        if len(rows) == 50:
                            break
            return self.reply(200, {'tracks': rows}, head)
        if len(parts) == 2 and parts[0] == 'stream':
            track = self.server.tracks.get(parts[1])
            if not track:
                return self.reply(404, {'error': 'Not found'}, head)
            return self.reply(200, {'url': self.server.stream_url(track.id), 'format': 'flac',
                                    'codec': 'flac', 'container': 'flac', 'quality': track.quality,
                                    'sampleRate': track.rate, 'bitDepth': track.bits,
                                    'mimeType': 'audio/flac', 'encrypted': False}, head)
        return self.reply(404, {'error': 'Not found'}, head)

    def audio(self, track, head):
        try:
            path = track.path.resolve(strict=True)
            path.relative_to(self.server.root)
            f = path.open('rb')
        except (OSError, ValueError):
            return self.reply(404, {'error': 'Not found'}, head)
        with f:
            stat = os.fstat(f.fileno())
            if stat.st_size != track.size or stat.st_mtime_ns != track.modified:
                return self.reply(409, {'error': 'File changed; restart server to re-index'}, head)
            size = track.size
            start, end = 0, size - 1
            partial = False
            header = self.headers.get('Range')
            if header:
                m = re.fullmatch(r'bytes=(\d*)-(\d*)', header.strip())
                try:
                    if not m or not any(m.groups()):
                        raise ValueError()
                    a, b = m.groups()
                    if a:
                        start = int(a)
                        end = min(int(b), size - 1) if b else size - 1
                    else:
                        count = int(b)
                        if count == 0:
                            raise ValueError()
                        start = max(0, size - count)
                    if start >= size or end < start:
                        raise ValueError()
                except ValueError:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                partial = True
            length = end - start + 1
            self.send_response(206 if partial else 200)
            self.send_header('Content-Type', 'audio/flac')
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(length))
            self.send_header('Cache-Control', 'private, no-store')
            if partial:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.end_headers()
            if not head:
                f.seek(start)
                remaining = length
                while remaining:
                    chunk = f.read(min(remaining, 65536))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--music', type=Path, required=True, help='Folder with owned/authorized FLAC music')
    parser.add_argument('--public-url', required=True, help='Private HTTPS proxy origin, e.g. https://pc.example.ts.net')
    parser.add_argument('--token-file', type=Path, default=Path.home() / '.eva-private' / 'token.txt')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    root = args.music.expanduser().resolve(strict=True)
    if not root.is_dir():
        parser.error('Music path must be a directory')
    origin = validate_origin(args.public_url)
    token_path = args.token_file.expanduser().resolve()
    if token_path.is_relative_to(root):
        parser.error('Token file must be outside the music directory')
    token = get_token(token_path)
    with PrivateServer(('127.0.0.1', args.port), root, origin, token) as server:
        print(f'Indexed {len(server.tracks)} FLAC tracks; skipped {server.skipped}.', flush=True)
        print('Private add-on URL (keep this secret):', flush=True)
        print(f'{origin}/eva/{token}/manifest.json', flush=True)
        print(f'Listening on 127.0.0.1:{args.port}; keep this window open.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
