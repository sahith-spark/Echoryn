#!/usr/bin/env python3
"""EVA Online Engine V1: local verified FLAC + reviewed remote FLAC candidates.
Run behind private HTTPS. Remote tracks are streamed directly from Internet Archive;
no full decode, caching, transcoding or proof of mastering for remote tracks.
Only explicitly approved report item identifiers are exposed.
"""
import argparse
import hashlib
import hmac
import json
import shutil
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

# Selector installs Windows native TLS validation before importing Finder.
import eva_source_selector as selector
import eva_master_source as master
import private_music as private


def online_id(row):
    return 'online-' + hashlib.sha256(json.dumps([row['identifier'], row['filename']], ensure_ascii=False).encode('utf-8')).hexdigest()[:40]


def text(value):
    if isinstance(value, list):
        return ', '.join(str(v) for v in value)
    return str(value or '')


def online_row(row):
    lic = row['license_url'].split('/licenses/')[-1].strip('/')
    if 'publicdomain/zero/' in row['license_url']:
        lic = 'CC0 1.0'
    else:
        lic = 'CC ' + lic.upper().replace('/', ' ')
    return dict(id=online_id(row), title=text(row['title']), artist=text(row.get('creator')),
                album=f"{text(row.get('item_title'))} | Internet Archive | {lic}",
                duration=row.get('duration_seconds'), format='flac',
                audioQuality=f"{row['bit_depth']}-bit {row['sample_rate_hz']/1000:g} kHz FLAC",
                licenseUrl=row['license_url'], sourcePage=row['source_page'],
                verification='header only; provenance unknown')


def match(row, q):
    hay = ' '.join(text(row.get(k)) for k in ('title', 'artist', 'album')).casefold()
    return all(word in hay for word in q.split())


def reviewed_catalogue(report, approved):
    rows = selector.load_rows(report)
    out = {}
    for row in rows:
        if not selector.eligible(row, 16, 44100) or row.get('identifier') not in approved:
            continue
        try:
            fresh, _, _ = selector.refresh(row)
            out[online_id(fresh)] = fresh
            print(f"ONLINE: {text(fresh['title'])} | {fresh['bit_depth']}-bit {fresh['sample_rate_hz']/1000:g} kHz", flush=True)
        except Exception as exc:
            print(f"ONLINE EXCLUDED: {text(row.get('title'))} | {type(exc).__name__}: {exc}", flush=True)
    return out


class OnlineHandler(master.MasterHandler):
    def route(self, head):
        req = urlsplit(self.path)
        parts = req.path.split('/')[1:]
        if len(parts) >= 2 and parts[0] == 'eva':
            allowed = hmac.compare_digest(parts[1].encode('utf-8'), self.server.token.encode('ascii'))
            relative = parts[2:]
        else:
            allowed = hmac.compare_digest(self.headers.get('Authorization','').encode('utf-8'), ('Bearer ' + self.server.token).encode('ascii'))
            relative = parts
        relevant = relative in (['manifest.json'], ['search']) or (len(relative) == 2 and relative[0] == 'stream' and relative[1].startswith('online-'))
        if not relevant:
            return super().route(head)
        if not allowed:
            return self.reply(401, {'error':'Unauthorized'}, head)
        if relative == ['manifest.json']:
            return self.reply(200, dict(id='eva.catalogue', name='EVA Private + Online Lossless', version='1.2.0', resources=['search','stream'], allowDownloads=False, checkValidLossless=False), head)
        if relative == ['search']:
            q = parse_qs(req.query).get('q',[''])[0].strip().casefold()
            if len(q) > 200:
                return self.reply(400, {'error':'Query too long'}, head)
            rows = []
            if q:
                for track in self.server.tracks.values():
                    row = track.row()
                    if match(row, q): rows.append(row)
                for remote in self.server.online.values():
                    row = online_row(remote)
                    if match(row, q): rows.append(row)
            return self.reply(200, {'tracks':rows[:50]}, head)
        row = self.server.online.get(relative[1])
        if not row:
            return self.reply(404, {'error':'Not found'}, head)
        # Recheck provider metadata and header when resolving playback. No audio download.
        try:
            fresh, _, _ = selector.refresh(row)
            url = selector.finder.safe_url(fresh['file_url'])
        except Exception:
            return self.reply(503, {'error':'Online source unavailable or changed'}, head)
        return self.reply(200, dict(url=url, format='flac', codec='flac', container='flac',
                          quality=online_row(fresh)['audioQuality'], sampleRate=fresh['sample_rate_hz'],
                          bitDepth=fresh['bit_depth'], mimeType='audio/flac', encrypted=False,
                          licenseUrl=fresh['license_url'], sourcePage=fresh['source_page'],
                          verification='header only; provenance unknown'), head)


class OnlineServer(master.MasterServer):
    def __init__(self, address, root, origin, token, report, approved):
        super().__init__(address, root, origin, token)
        try:
            self.online = reviewed_catalogue(report, approved)
            self.RequestHandlerClass = OnlineHandler
        except BaseException:
            self.server_close()
            raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--music', type=Path, default=Path.home()/'Music'/'EVA-FLAC')
    p.add_argument('--public-url', required=True)
    p.add_argument('--report', type=Path, default=Path.home()/'EVA-Server'/'source-report.json')
    p.add_argument('--approve-item', action='append', required=True, help='Reviewed archive item identifier; repeat for additional reviewed items')
    p.add_argument('--confirm-rights', action='store_true')
    p.add_argument('--token-file', type=Path, default=Path.home()/'.eva-private'/'token.txt')
    p.add_argument('--port', type=int, default=8765)
    a = p.parse_args()
    if not a.confirm_rights: p.error('Review the source and rights first; --confirm-rights required')
    if not all(shutil.which(x) for x in ('ffmpeg','ffprobe')): p.error('FFmpeg and FFprobe required')
    root = a.music.expanduser().resolve(strict=True)
    if not root.is_dir(): p.error('Music path must be a directory')
    token_path = a.token_file.expanduser().resolve()
    if token_path.is_relative_to(root): p.error('Token must be outside music directory')
    origin = private.validate_origin(a.public_url)
    with OnlineServer(('127.0.0.1', a.port), root, origin, private.get_token(token_path), a.report.expanduser(), set(a.approve_item)) as s:
        print(f'Verified local FLAC: {len(s.tracks)}; excluded {s.skipped}.', flush=True)
        print(f'Reviewed online candidates: {len(s.online)} (header checked only).', flush=True)
        print('Listening on 127.0.0.1:' + str(a.port) + '; keep this window open.', flush=True)
        # Do not print credential; old addon URL remains valid unless token is rotated.
        try: s.serve_forever()
        except KeyboardInterrupt: pass

if __name__ == '__main__':
    main()
