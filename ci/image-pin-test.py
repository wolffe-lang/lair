#!/usr/bin/env python3
"""The Linux leg's container, fixed by a base digest and a dated package snapshot.

    ci/image-pin-test.py [--offline]

ci/Containerfile took `ubuntu:24.04` by tag and ran a live `apt-get update &&
install`, so each image build installed whatever the archive held that day
(the clang, lld and libc the pinned wolf links with). It starts from a base
image by digest, and installs exactly the .deb files ci/image-inputs.lock
names, each by its size and SHA512 from Ubuntu's signed package indexes as
the snapshot archive stood at one date; the image is built with no network
(tools/in-container). Each row prints PASS or FAIL by name:

- image-base-by-digest: FROM carries an @sha256 digest.
- image-no-network: the Containerfile runs no apt-get update and names no
  archive; it installs the locked files alone, and tools/in-container builds
  with no network.
- image-snapshot-one-date: every locked file is the snapshot's at one date.
- image-inputs-locked: every line of the lock names a file by its size and
  SHA512, and the Containerfile copies in those files.
- image-tag-covers-context: the image tag tools/in-container computes covers the
  Containerfile and the lock, so a changed pin builds a new image.
- image-pin-real: the only row that sees the network. The base digest exists in
  Docker Hub's ubuntu repository, and the lock's first file is given at its size
  and SHA512 by one of ci/image-inputs's sources. With no network it prints
  `SKIP image-pin-real reason=no-network`: not measured, never a pass; the
  summary says pin-measured=no and the exit is 3, unless --offline asked for the
  offline rows alone (exit 0, still pin-measured=no).

Ends with IMAGE-PIN-ROWS rows=N failed=M skipped=K pin-measured=yes|no.
Exit 0 all measured and green; 1 any FAIL; 3 a SKIP without --offline.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CF = ROOT / 'ci' / 'Containerfile'
LOCK = ROOT / 'ci' / 'image-inputs.lock'
FETCH = ROOT / 'ci' / 'image-inputs'
INC = ROOT / 'tools' / 'in-container'


def cf():
    return CF.read_text()


def joined(text):
    """The Containerfile with line continuations folded, comments dropped."""
    text = re.sub(r'\\\n', ' ', text)
    return '\n'.join(l for l in text.splitlines() if not l.lstrip().startswith('#'))


def row_digest(work):
    m = re.search(r'^FROM\s+\S+@sha256:([0-9a-f]{64})\s*$', cf(), re.M)
    return '' if m else 'FROM has no @sha256 digest'


def lock_rows():
    return [l.split() for l in LOCK.read_text().splitlines() if l.strip() and not l.startswith('#')] if LOCK.exists() else []


def row_no_network(work):
    bad = []
    body = joined(cf())
    if re.search(r'apt-get\b[^&;\n]*\bupdate\b', body):
        bad.append('it runs apt-get update')
    if re.search(r'https?://|--snapshot|apt-retry', body):
        bad.append('it names an archive or the fetch ladder')
    if '/pins/debs/*.deb' not in body:
        bad.append('it does not install the locked files')
    if '--network=none' not in INC.read_text():
        bad.append('tools/in-container builds with a network')
    return '; '.join(bad)


def row_one_date(work):
    dates = set(re.findall(r'/ubuntu/(\d{8}T\d{6}Z)/pool/', LOCK.read_text())) if LOCK.exists() else set()
    if not dates:
        return 'no locked file names a snapshot date'
    return '' if len(dates) == 1 else 'dates differ: ' + ', '.join(sorted(dates))


def row_locked(work):
    rows = lock_rows()
    if not rows:
        return 'ci/image-inputs.lock is missing or empty'
    bad = [r[2] if len(r) > 2 else ' '.join(r) for r in rows
           if len(r) != 5 or not r[3].isdigit() or not re.fullmatch(r'SHA512:[0-9a-f]{128}', r[4])]
    if bad:
        return 'lines without a size and a SHA512: ' + ', '.join(bad[:5])
    return '' if re.search(r'^COPY\s+inputs/debs/\s', cf(), re.M) else 'the Containerfile does not copy the locked files in'


def row_tag(work):
    src = INC.read_text()
    miss = [n for n in ('ci/Containerfile', 'ci/image-inputs.lock') if n not in src]
    return ('the tag does not cover: ' + ', '.join(miss)) if miss else ''


class Skip(Exception):
    pass


def row_real(work):
    m = re.search(r'^FROM\s+docker\.io/library/ubuntu:[^@\s]+@(sha256:[0-9a-f]{64})', cf(), re.M)
    rows = lock_rows()
    if not m or not rows:
        return 'no digest or locked file to check'
    accept = ', '.join(['application/vnd.oci.image.index.v1+json', 'application/vnd.docker.distribution.manifest.list.v2+json',
                        'application/vnd.oci.image.manifest.v1+json', 'application/vnd.docker.distribution.manifest.v2+json'])
    try:
        tok = json.load(urllib.request.urlopen(
            'https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/ubuntu:pull', timeout=30))['token']
        req = urllib.request.Request('https://registry-1.docker.io/v2/library/ubuntu/manifests/' + m[1], method='HEAD',
                                     headers={'Authorization': 'Bearer ' + tok, 'Accept': accept})
        try:
            urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as e:
            return 'the base digest %s is not in the registry (HTTP %d)' % (m[1], e.code)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        if isinstance(e, urllib.error.HTTPError):
            return 'registry answered HTTP %d' % e.code
        raise Skip('no-network')
    one = Path(work) / 'one.lock'
    one.write_text(' '.join(rows[0]) + '\n')
    got = subprocess.run([sys.executable, '-I', str(FETCH), 'fetch', '--lock', str(one), '--set', rows[0][0],
                          '--out', str(Path(work) / 'out'), '--budget', '600'], capture_output=True, text=True)
    if got.returncode != 0:
        return 'no source gave %s at its locked digest: %s' % (rows[0][2], (got.stdout + got.stderr).strip()[-200:])
    served = re.search(r'source=(\S+)', got.stdout)
    return ('', 'digest %s…, %s from %s' % (m[1][7:19], rows[0][2], served[1] if served else 'the cache'))


OFFLINE = [('image-base-by-digest', row_digest), ('image-no-network', row_no_network),
           ('image-snapshot-one-date', row_one_date), ('image-inputs-locked', row_locked),
           ('image-tag-covers-context', row_tag)]


def main():
    offline = '--offline' in sys.argv[1:]
    rows = OFFLINE + [('image-pin-real', row_real)]
    failed = skipped = 0
    measured = False
    for name, row in rows:
        if offline and name == 'image-pin-real':
            skipped += 1
            print('SKIP %s reason=offline-requested' % name, flush=True)
            continue
        with tempfile.TemporaryDirectory() as work:
            try:
                got = row(work)
            except Skip as e:
                skipped += 1
                print('SKIP %s reason=%s' % (name, e), flush=True)
                continue
            except Exception as e:
                got = '%s: %s' % (type(e).__name__, e)
        why, note = got if isinstance(got, tuple) else (got, '')
        if why:
            failed += 1
            print('FAIL %s %s' % (name, why), flush=True)
        else:
            if name == 'image-pin-real':
                measured = True
            print(('PASS %s %s' % (name, note)).rstrip(), flush=True)
    print('IMAGE-PIN-ROWS rows=%d failed=%d skipped=%d pin-measured=%s' % (len(rows), failed, skipped, 'yes' if measured else 'no'),
          flush=True)
    if failed:
        return 1
    return 0 if (measured or offline) else 3


if __name__ == '__main__':
    sys.exit(main())
