#!/usr/bin/env python3
"""EVA Master Source v1: verified-decode FLAC catalogue and private quality API.
Requires private_music.py and eva_audio_inspector.py in the same directory,
plus ffmpeg and ffprobe on PATH. Original files are never modified.
"""
import argparse
import hashlib
import hmac
import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import eva_audio_inspector as inspector
import private_music as private


def fingerprint(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def unchanged(track):
    stat = track.path.stat()
    return stat.st_size == track.size and stat.st_mtime_ns == track.modified


def verify(track):
    if not unchanged(track):
        raise ValueError('File changed since indexing')
    result = subprocess.run([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'crccheck+explode',
        '-i', str(track.path), '-map', '0:a:0', '-c:a', 'pcm_s32le', '-f', 'framecrc', '-'
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    if result.returncode or result.stderr.strip():
        raise ValueError('Full audio decode reported an error')
    decoded = result.stdout.decode('ascii')
    if f'#tb 0: 1/{track.rate}' not in decoded.splitlines():
        raise ValueError('Unexpected decoder time base')
    frames = sum(int(line.split(',')[3]) for line in decoded.splitlines() if line and not line.startswith('#'))
    if frames <= 0 or (track.samples and frames != track.samples):
        raise ValueError('Decoded sample count does not match FLAC header')
    digest = fingerprint(track.path)
    measured = inspector.inspect_file(track.path)
    if (measured['sample_rate_hz'], measured['bit_depth'], measured['channels']) != (track.rate, track.bits, track.channels):
        raise ValueError('Decoder and FLAC header disagree')
    if not unchanged(track):
        raise ValueError('File changed during verification')
    measured.pop('file', None)
    return dict(id=track.id, title=track.title, artist=track.artist, album=track.album,
                full_decode='passed', decoded_frames=frames, sha256=digest, provenance='unknown',
                measurement=measured)


class MasterHandler(private.Handler):
    def route(self, head):
        parts = urlsplit(self.path).path.split('/')[1:]
        if parts == ['quality']:
            supplied = self.headers.get('Authorization', '').encode('utf-8')
            allowed = hmac.compare_digest(supplied, ('Bearer ' + self.server.token).encode('ascii'))
        elif len(parts) == 3 and parts[0] == 'eva' and parts[2] == 'quality':
            allowed = hmac.compare_digest(parts[1].encode('utf-8'), self.server.token.encode('ascii'))
        else:
            return super().route(head)
        if not allowed:
            return self.reply(401, {'error': 'Unauthorized'}, head)
        rows = []
        for ident, row in self.server.quality.items():
            try:
                if unchanged(self.server.tracks[ident]):
                    rows.append(row)
            except OSError:
                pass
        return self.reply(200, {'version': 1, 'tracks': rows,
                                'excluded_at_startup': self.server.skipped,
                                'changed_since_startup': len(self.server.quality) - len(rows)}, head)


class MasterServer(private.PrivateServer):
    def __init__(self, address, root, origin, token):
        super().__init__(address, root, origin, token)
        self.RequestHandlerClass = MasterHandler
        self.quality = {}
        for ident, track in list(self.tracks.items()):
            try:
                self.quality[ident] = verify(track)
                print(f'PASS: {track.title} | {track.quality}', flush=True)
            except Exception as exc:
                del self.tracks[ident]
                self.skipped += 1
                print(f'EXCLUDED: {track.title} | {type(exc).__name__}: {exc}', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--music', type=Path, required=True)
    p.add_argument('--public-url', required=True)
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--token-file', type=Path, default=Path.home() / '.eva-private' / 'token.txt')
    p.add_argument('--report', type=Path, default=Path.home() / 'EVA-Server' / 'master-report.json')
    args = p.parse_args()
    if not all(shutil.which(x) for x in ('ffmpeg', 'ffprobe')):
        p.error('FFmpeg and FFprobe must be available on PATH')
    root = args.music.expanduser().resolve(strict=True)
    if not root.is_dir():
        p.error('Music path must be a directory')
    origin = private.validate_origin(args.public_url)
    token_path = args.token_file.expanduser().resolve()
    report_path = args.report.expanduser().resolve()
    if token_path.is_relative_to(root) or report_path.is_relative_to(root) or report_path == token_path:
        p.error('Token and report must be distinct files outside the music directory')
    token = private.get_token(token_path)
    with MasterServer(('127.0.0.1', args.port), root, origin, token) as server:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps({'tool': 'EVA Master Source v1',
                                           'tracks': list(server.quality.values()),
                                           'excluded': server.skipped}, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'Verified {len(server.tracks)} FLAC tracks; excluded {server.skipped}.', flush=True)
        print(f'Quality report: {report_path}', flush=True)
        print('Private add-on URL (keep secret):', flush=True)
        print(f'{origin}/eva/{token}/manifest.json', flush=True)
        print(f'Listening on 127.0.0.1:{args.port}; keep this window open.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
