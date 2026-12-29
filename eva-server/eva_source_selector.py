#!/usr/bin/env python3
"""EVA Source Selector V1: reviewed, verified import of openly licensed FLAC.
Requires the existing EVA server modules, FFmpeg/FFprobe, and truststore on Windows.
No transcoding. No authenticity guarantee. Only imports explicitly selected files.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request

# Use Windows native TLS validation in this standalone application.
if sys.platform == 'win32':
    try:
        import truststore
    except ImportError:
        raise SystemExit('Install Windows TLS support: python -m pip install truststore')
    truststore.inject_into_ssl()

import eva_source_finder as finder
import eva_master_source as master
import private_music as private

MAX_BYTES = 512 * 1024 * 1024


def load_rows(path):
    report = json.loads(path.read_text(encoding='utf-8'))
    if report.get('tool') != 'EVA Source Finder V1' or not isinstance(report.get('candidates'), list):
        raise ValueError('Expected an EVA Source Finder V1 report')
    return report['candidates']


def eligible(row, bits, rate):
    return (isinstance(row, dict) and row.get('provider') == 'Internet Archive'
            and isinstance(row.get('bit_depth'), int) and row['bit_depth'] >= bits
            and isinstance(row.get('sample_rate_hz'), int) and row['sample_rate_hz'] >= rate)


def refresh(row):
    ident, name = row.get('identifier'), row.get('filename')
    if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', ident) or ident in ('.', '..'):
        raise ValueError('Invalid archive identifier')
    if not isinstance(name, str):
        raise ValueError('Missing filename')
    doc = finder.get_json(f'{finder.BASE}/metadata/{quote(ident, safe="")}')
    matches = [r for r in finder.candidates(ident, doc) if r['filename'] == name]
    if len(matches) != 1:
        raise ValueError('File is no longer eligible or openly licensed')
    fresh = matches[0]
    if fresh['license_url'] != row.get('license_url'):
        raise ValueError('License changed; search again and review it')
    fresh.update(finder.flac_header(finder.fetch(fresh['file_url'], 42, header_only=True)))
    if any(fresh[k] != row.get(k) for k in ('bit_depth', 'sample_rate_hz', 'channels')):
        raise ValueError('Audio header changed; search again')
    f = next(f for f in doc['files'] if f.get('name') == name)
    size = int(f.get('size') or 0)
    if not 42 < size <= MAX_BYTES:
        raise ValueError('File size missing or exceeds 512 MiB limit')
    digest = f.get('sha1')
    if digest and not re.fullmatch(r'[0-9a-fA-F]{40}', str(digest)):
        raise ValueError('Invalid provider checksum')
    return fresh, size, digest


def download(row, size, sha1, path):
    req = Request(finder.safe_url(row['file_url']), headers={'User-Agent': finder.AGENT, 'Accept-Encoding': 'identity'})
    digest = hashlib.sha1()
    count = 0
    with finder.OPENER.open(req, timeout=30) as response, path.open('xb') as out:
        finder.safe_url(response.geturl())
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            count += len(chunk)
            if count > size or count > MAX_BYTES:
                raise ValueError('Download exceeded declared size')
            digest.update(chunk)
            out.write(chunk)
    if count != size or (sha1 and digest.hexdigest() != sha1.lower()):
        raise ValueError('Download size or provider checksum mismatch')


def import_track(row, root):
    fresh, size, sha1 = refresh(row)
    if not all(shutil.which(x) for x in ('ffmpeg', 'ffprobe')):
        raise ValueError('FFmpeg and FFprobe are required')
    # Download a .part file, not an indexable .flac, until full verification passes.
    with tempfile.TemporaryDirectory(prefix='.eva-import-', dir=root) as temp:
        part = Path(temp) / 'audio.part'
        download(fresh, size, sha1, part)
        track = private.read_track(root, part)
        if (track.rate, track.bits, track.channels) != (fresh['sample_rate_hz'], fresh['bit_depth'], fresh['channels']):
            raise ValueError('Downloaded file differs from inspected header')
        quality = master.verify(track)
        # Publish without overwriting any existing track; retain attribution beside it.
        online = root / 'EVA-Online'
        online.mkdir(exist_ok=True)
        online.resolve().relative_to(root)
        folder = online / quality['sha256']
        folder.mkdir()  # fail safely if content already exists
        try:
            attribution = dict(source=fresh, bytes=size, provider_sha1=sha1,
                               sha256=quality['sha256'], full_decode='passed',
                               provenance='unknown', license_status='uploader declaration; user reviewed',
                               modifications='none; original downloaded FLAC bytes')
            (folder / 'attribution.json').write_text(json.dumps(attribution, ensure_ascii=False, indent=2), encoding='utf-8')
            # Safe display fallback if the file has no embedded TITLE tag.
            stem = re.sub(r'[^\w .-]', '_', Path(fresh['filename']).stem).strip(' .')[:100]
            dest = folder / ('EVA - ' + (stem or 'Recording') + '.flac')
            os.replace(part, dest)
        except Exception:
            shutil.rmtree(folder)
            raise
    return dest, quality


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--report', type=Path, default=Path.home() / 'EVA-Server' / 'source-report.json')
    p.add_argument('--music', type=Path, default=Path.home() / 'Music' / 'EVA-FLAC')
    p.add_argument('--min-bits', type=int, default=16, choices=(8,16,24,32))
    p.add_argument('--min-rate', type=int, default=44100)
    p.add_argument('--import-index', type=int, help='1-based original report row number')
    p.add_argument('--confirm-rights', action='store_true', help='I reviewed the source, license, and authority to use this file')
    args = p.parse_args()
    try:
        rows = load_rows(args.report.expanduser())
        if args.import_index is None:
            count = 0
            for i, row in enumerate(rows, 1):
                if eligible(row, args.min_bits, args.min_rate):
                    count += 1
                    print(f"{i}. {row['title']} | {row['bit_depth']}-bit {row['sample_rate_hz']/1000:g} kHz")
                    print(f"   Source: {row['source_page']} | License: {row['license_url']}")
            print(f'{count} candidates meet format filter. Format is not a sound-quality ranking.')
            if count == 0: print('No matching recordings; no download performed.')
            return 0
        if not args.confirm_rights:
            raise ValueError('Review the original source and license first; --confirm-rights is required')
        if not 1 <= args.import_index <= len(rows):
            raise ValueError('Invalid report row index')
        row = rows[args.import_index - 1]
        if not eligible(row, args.min_bits, args.min_rate):
            raise ValueError('Selected recording does not meet format filter')
        root = args.music.expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError('Music path is not a folder')
        print('Rechecking source license and header, downloading and verifying full audio...', flush=True)
        dest, quality = import_track(row, root)
        print(f'PASS: Full decode | {quality["measurement"]["bit_depth"]}-bit {quality["measurement"]["sample_rate_hz"]/1000:g} kHz')
        print(f'SHA-256: {quality["sha256"]}')
        print(f'Imported: {dest}')
        print('Restart EVA Master Source to index this file. Studio provenance remains unknown.')
        return 0
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
