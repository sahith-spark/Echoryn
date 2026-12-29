#!/usr/bin/env python3
"""EVA Cloud V1: private, reviewed online FLAC catalogue; no local audio hosting."""
import os
import re
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import quote, urlsplit
import eva_online_engine as online
from eva_source_selector import finder


class CloudHandler(online.OnlineHandler):
    def route(self, head):
        if urlsplit(self.path).path == '/health':
            return self.reply(200, {'status': 'ok', 'catalogue_ready': self.server.ready}, head)
        return super().route(head)


class CloudServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, token, approved):
        self.token = token
        self.tracks = {}
        self.quality = {}
        self.skipped = 0
        self.online = {}
        self.ready = False
        self.approved = approved
        super().__init__(address, CloudHandler)

    def signature(self, ident, expiry):
        # Inherited local-audio route must never serve anything in cloud mode.
        import hmac, hashlib
        return hmac.new(self.token.encode('ascii'), f'eva-flac-v1:{ident}:{expiry}'.encode('ascii'), hashlib.sha256).hexdigest()

    def load_catalogue(self):
        catalogue = {}
        for ident in self.approved:
            try:
                doc = finder.get_json(f'{finder.BASE}/metadata/{quote(ident, safe="")}')
                for row in finder.candidates(ident, doc)[:20]:
                    try:
                        row.update(finder.flac_header(finder.fetch(row['file_url'], 42, header_only=True)))
                        if row['bit_depth'] >= 16 and row['sample_rate_hz'] >= 44100:
                            catalogue[online.online_id(row)] = row
                    except Exception:
                        print('Online FLAC probe failed', flush=True)
            except Exception:
                print('Approved item metadata unavailable', flush=True)
        self.online = catalogue
        self.ready = True
        print(f'Cloud catalogue: {len(catalogue)} header-checked tracks', flush=True)


def main():
    token = os.environ.get('EVA_TOKEN', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', token):
        raise SystemExit('Set EVA_TOKEN to a securely generated URL-safe secret (43–128 characters).')
    approved = set(os.environ.get('EVA_APPROVED_ITEMS', '').split(','))
    approved = {x.strip() for x in approved if x.strip()}
    if not approved or len(approved) > 10 or any(not re.fullmatch(r'[A-Za-z0-9_.-]+', x) or x in ('.', '..') for x in approved):
        raise SystemExit('Set EVA_APPROVED_ITEMS to reviewed archive item identifiers (maximum 10).')
    with CloudServer(('0.0.0.0', int(os.environ.get('PORT', '10000'))), token, sorted(approved)) as server:
        threading.Thread(target=server.load_catalogue, daemon=True).start()
        print('EVA Cloud listening', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
