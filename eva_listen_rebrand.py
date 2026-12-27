#!/usr/bin/env python3
"""EVA Listen: conservative Android identity migration. Python 3.9+.
Run from the root of sahith-spark/Echoryn. Dry run by default.
Does not rename Kotlin/JNI namespaces, alter audio engines or remove licenses.
"""
import argparse
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

BRAND = 'EVA Listen'
OWNER = 'Sahith Kasukurthi'
REPO = 'sahith-spark/Echoryn'
APP_ID = 'com.sahith.eva.listen'


def prepare(root):
    changes = {}
    def read(rel):
        p = root / rel
        if not p.is_file():
            raise RuntimeError(f'Missing required file: {rel}')
        return changes.get(p, p.read_text(encoding='utf-8'))
    def set_text(rel, value):
        p = root / rel
        if p.read_text(encoding='utf-8') != value:
            changes[p] = value
    def replace(rel, old, new):
        content = read(rel)
        if old not in content:
            if new in content:
                return
            raise RuntimeError(f'Expected anchor missing in {rel}: {old}')
        if content.count(old) != 1:
            raise RuntimeError(f'Ambiguous anchor in {rel}: {old}')
        set_text(rel, content.replace(old, new, 1))
    if not (root/'LICENSE').is_file() or 'GNU GENERAL PUBLIC LICENSE' not in (root/'LICENSE').read_text(encoding='utf-8'):
        raise RuntimeError('Expected original GPL license missing; stopping.')
    replace('settings.gradle.kts', 'rootProject.name = "BitChord"', 'rootProject.name = "EVA Listen"')
    gradle = 'app/build.gradle.kts'
    replace(gradle, 'applicationId = "com.music.bitchord"', f'applicationId = "{APP_ID}"')
    replace(gradle, 'applicationId = "com.dev.bitchord"', f'applicationId = "{APP_ID}.dev"')
    replace(gradle, 'resValue("string", "app_name", "BitChord Dev")', 'resValue("string", "app_name", "EVA Listen Dev")')
    replace(gradle, 'buildConfigField("String", "UPDATE_APK_PREFIX", "\\\"BitChord-\\\"")', 'buildConfigField("String", "UPDATE_APK_PREFIX", "\\\"EVAListen-\\\"")')
    replace('app/src/main/java/com/music/bitchord/data/AppUpdateChecker.kt', 'private val RELEASE_REPOS = listOf("TeamBitChord/BitChord", "kushagrasinghx/BitChord")', f'private val RELEASE_REPOS = listOf("{REPO}")')
    # App display labels only. Preserve upstream service identities and notices.
    found = False
    for p in sorted((root/'app/src/main/res').glob('values*/strings.xml')):
        content = p.read_text(encoding='utf-8')
        updated, n = re.subn(r'(<string\b[^>]*\bname="app_name"[^>]*>)[^<]*(</string>)', lambda m:m[1]+BRAND+m[2], content)
        if n:
            found = True
        if updated != content:
            ET.fromstring(updated)
            changes[p] = updated
    if not found:
        raise RuntimeError('No Android app_name resource found.')
    # Keep documentation and licensing intact. Add a clear derivative notice.
    p = root/'EVA_LISTEN.md'
    notice = f'''# {BRAND}\n\nMusic component of EVA AI.\n\nProject maintainer: {OWNER}.\n\nThis project is derived from BitChord (https://github.com/kushagrasinghx/BitChord). Original authorship, license and third-party notices remain applicable. New EVA-specific modifications are distinct from upstream contributions.\n\nAndroid application ID: `{APP_ID}`. The Kotlin namespace is intentionally retained for compatibility.\n\nUpdate repository: https://github.com/{REPO}. Future phone release assets must use `EVAListen-` as their filename prefix.\n\nThis is an identity migration, not a completed Stem Mix integration. Re-register package/signing-dependent account integrations before release; inspect shared phone/TV/watch update logic and rebuild all affected modules.\n'''
    if not p.exists():
        changes[p] = notice
    elif p.read_text(encoding='utf-8') != notice:
        raise RuntimeError('EVA_LISTEN.md already exists with different content; stopping.')
    return changes


def audit(root, changes):
    # Report only filenames, line numbers and kinds, not possible secrets.
    try:
        files = subprocess.check_output(['git','ls-files','-z'], cwd=root).decode('utf-8').split('\0')
    except (OSError, subprocess.CalledProcessError):
        files = [str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and '.git' not in p.parts]
    checks = {'brand':r'\bBitChord\b', 'old_package':r'com\.(?:music|dev)\.bitchord', 'service_or_deeplink':r'bitchord://|api\.bitchord\.|bitchord\.kushagrasingh\.in|TeamBitChord/BitChord|kushagrasinghx/BitChord'}
    rows = []
    for rel in files:
        p = root/rel
        if not rel or not p.is_file() or p.suffix not in {'.kt','.kts','.xml','.java','.yml','.yaml','.json','.md','.properties','.cpp','.h','.swift','.ts','.js'} or p.stat().st_size > 2_000_000:
            continue
        try: content = changes.get(p, p.read_text(encoding='utf-8'))
        except UnicodeError: continue
        for n,line in enumerate(content.splitlines(),1):
            kinds = [k for k,pattern in checks.items() if re.search(pattern,line)]
            if kinds: rows.append(f'{rel}:{n}\t{",".join(kinds)}')
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path.cwd())
    parser.add_argument('--apply',action='store_true',help='Write the planned identity changes')
    args=parser.parse_args()
    root=args.root.resolve()
    changes=prepare(root)
    print(f'{BRAND} | {"APPLY" if args.apply else "DRY RUN"}')
    for p in changes: print(p.relative_to(root))
    rows=audit(root,changes)
    if args.apply:
        for p,content in changes.items(): p.write_text(content,encoding='utf-8')
        (root/'eva-brand-audit.txt').write_text('\n'.join(rows)+'\n',encoding='utf-8')
        print('Identity changes written. Inspect git diff and eva-brand-audit.txt before committing.')
    else:
        print('No files modified. Use --apply after reviewing the planned files.')
    print(f'{len(rows)} remaining reference locations for manual audit (including intentional namespace and credits).')
    print('No Android build, streaming, OAuth, watch/TV, Stem Mix or playback verification has been performed.')

if __name__=='__main__':
    main()
