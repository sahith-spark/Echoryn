#!/usr/bin/env python3
"""EVA Source Finder V1: discover openly licensed FLAC candidates on Internet Archive.
Read-only search and small FLAC header probes. No automatic downloads or transcoding.
Declared licenses and FLAC headers are NOT proof of rights or studio provenance.
"""
import argparse
import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

BASE = 'https://archive.org'
AGENT = 'EVA-Source-Finder/1.0 (personal open-audio discovery)'


def safe_url(url):
    u = urlsplit(url)
    host = u.hostname or ''
    if u.scheme != 'https' or u.username or u.password or u.port not in (None, 443) or not (host == 'archive.org' or host.endswith('.archive.org')):
        raise ValueError('Unexpected provider URL')
    return url


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, safe_url(newurl))


OPENER = build_opener(Redirect())


def fetch(url, limit, header_only=False):
    headers = {'User-Agent': AGENT, 'Accept-Encoding': 'identity'}
    if header_only:
        headers['Range'] = 'bytes=0-41'
    time.sleep(0.25)
    with OPENER.open(Request(safe_url(url), headers=headers), timeout=15) as r:
        safe_url(r.geturl())
        data = r.read(limit if header_only else limit + 1)
    if not header_only and len(data) > limit:
        raise ValueError('Provider response too large')
    return data


def get_json(url):
    return json.loads(fetch(url, 8 * 1024 * 1024))


def license_url(value):
    # Conservative allowlist: CC0 and unported/international CC BY or BY-SA only.
    # Mixed or missing declarations are not accepted.
    values = value if isinstance(value, list) else [value]
    if not values or not all(isinstance(v, str) for v in values):
        return None
    canonical = set()
    for v in values:
        m = re.fullmatch(r'https?://creativecommons\.org/(publicdomain/zero/1\.0|licenses/(?:by|by-sa)/(?:1\.0|2\.0|2\.5|3\.0|4\.0))/?', v.strip(), re.I)
        if not m:
            return None
        canonical.add('https://creativecommons.org/' + m.group(1).lower() + '/')
    return next(iter(canonical)) if len(canonical) == 1 else None


def flac_header(data):
    if len(data) != 42 or data[:4] != b'fLaC' or data[4] & 127 or int.from_bytes(data[5:8], 'big') != 34:
        raise ValueError('Not a native FLAC STREAMINFO header')
    n = int.from_bytes(data[18:26], 'big')
    rate, bits, channels, samples = n >> 44, ((n >> 36) & 31) + 1, ((n >> 41) & 7) + 1, n & ((1 << 36) - 1)
    if not 8000 <= rate <= 384000 or not 8 <= bits <= 32:
        raise ValueError('Unsupported FLAC parameters')
    return dict(sample_rate_hz=rate, bit_depth=bits, channels=channels,
                duration_seconds=round(samples / rate, 3) if samples else None)


def flag(v):
    return v not in (None, False, 0, '', '0', 'false', 'False')


def candidates(ident, doc):
    meta = doc.get('metadata', {})
    if meta.get('mediatype') != 'audio' or any(flag(meta.get(k)) or flag(doc.get(k)) for k in ('access-restricted-item', 'is_dark', 'nodownload', 'noindex')):
        return []
    lic = license_url(meta.get('licenseurl'))
    if not lic:
        return []
    out = []
    for f in doc.get('files', []):
        name = f.get('name', '')
        if not isinstance(name, str) or not name.lower().endswith('.flac') or f.get('source') != 'original' or flag(f.get('private')):
            continue
        if any(s in ('', '.', '..') for s in name.split('/')) or '\\' in name or any(ord(c) < 32 for c in name):
            continue
        url = f'{BASE}/download/{quote(ident, safe="")}/{quote(name, safe="/")}'
        out.append(dict(provider='Internet Archive', identifier=ident, title=f.get('title') or Path(name).stem,
                        creator=meta.get('creator', ''), filename=name, item_title=meta.get('title', ''),
                        license_url=lic, source_page=f'{BASE}/details/{quote(ident, safe="")}',
                        file_url=url, archive_file_source='original', provenance='unknown',
                        verification='header only; uploader-declared license; review source page'))
    return out


def discover(query, rows=12, limit=10):
    # Quote and escape text, never interpret arbitrary search operators from users.
    term = '"' + query.replace('\\', '\\\\').replace('"', '\\"') + '"'
    q = f'mediatype:audio AND format:FLAC AND licenseurl:* AND (title:{term} OR creator:{term} OR subject:{term})'
    params = [('q', q), ('fl[]', 'identifier'), ('rows', rows), ('page', 1), ('output', 'json')]
    response = get_json(BASE + '/advancedsearch.php?' + urlencode(params))['response']
    found, errors = [], []
    seen = set()
    for item in response['docs']:
        ident = item.get('identifier', '')
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', ident) or ident in ('.','..') or ident in seen:
            continue
        seen.add(ident)
        try:
            doc = get_json(BASE + '/metadata/' + quote(ident, safe=''))
            files = candidates(ident, doc)
        except Exception as exc:
            errors.append({'item': ident, 'error': str(exc)[:250]})
            continue
        for row in files[:3]:
            try:
                row.update(flac_header(fetch(row['file_url'], 42, header_only=True)))
                found.append(row)
            except Exception as exc:
                errors.append({'item': ident, 'file': row['filename'], 'error': str(exc)[:250]})
            if len(found) >= limit:
                break
        if len(found) >= limit:
            break
    return dict(tool='EVA Source Finder V1', query=query, provider_hits=response.get('numFound'),
                examined_items=len(seen), candidates=found, errors=errors)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('query')
    p.add_argument('--report', type=Path, default=Path.home() / 'EVA-Server' / 'source-report.json')
    p.add_argument('--rows', type=int, default=12)
    p.add_argument('--limit', type=int, default=10)
    a = p.parse_args()
    if not 1 <= len(a.query.strip()) <= 100 or not 1 <= a.rows <= 30 or not 1 <= a.limit <= 20:
        p.error('Query must be 1-100 characters; rows 1-30; limit 1-20')
    print('Searching Internet Archive; checking declared licenses and FLAC headers...', flush=True)
    try:
        report = discover(a.query.strip(), a.rows, a.limit)
    except Exception as exc:
        p.exit(2, f'Provider search failed: {exc}\n')
    a.report.parent.mkdir(parents=True, exist_ok=True)
    a.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    for i, row in enumerate(report['candidates'], 1):
        print(f"{i}. {row['title']} | {row['bit_depth']}-bit {row['sample_rate_hz']/1000:g} kHz")
        print(f"   License: {row['license_url']} | Source: {row['source_page']}")
    print(f"Found {len(report['candidates'])} candidates; {len(report['errors'])} probe errors. Report: {a.report}")
    print('Review source and license before use. Studio provenance unknown. No audio downloaded.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
