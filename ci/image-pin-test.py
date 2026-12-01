#!/usr/bin/env python3
"""The Linux leg's container, fixed by a base digest and a dated package snapshot.

    ci/image-pin-test.py [--offline]

ci/Containerfile took `ubuntu:24.04` by tag and ran a live `apt-get update &&
install`, so each image build installed whatever the archive held that day
(the clang, lld and libc the pinned wolf links with). It now starts from a
base image by digest and installs from Ubuntu's snapshot archive at one date,
as hoard's oracle image does. Each row prints PASS or FAIL by name:

- image-base-by-digest: FROM carries an @sha256 digest.
- image-no-live-archive: every apt-get update and install names the snapshot;
  no apt line reads the live archive.
- image-snapshot-one-date: one 14-character snapshot date, the same everywhere.
- image-ca-bootstrap-pinned: the base has no CA bundle, so the bundle comes from a
  committed .deb held to a sha256 the Containerfile checks twice, and that
  file's sha256 is the one named.
- image-tag-covers-context: the image tag tools/in-container computes covers every
  file the Containerfile copies in, so a changed pin builds a new image.
- apt-retry-*: ci/apt-retry retries a failing apt command, then names the failure
  `FETCH-FAILURE package mirror: ...` and exits 75; a command that succeeds on
  a retry exits 0.
- image-pin-real: the only row that sees the registries. The base digest exists
  in Docker Hub's ubuntu repository and the snapshot answers for the pinned date.
  With no network it prints `SKIP image-pin-real reason=no-network`: not
  measured, never a pass; the summary says pin-measured=no and the exit is 3,
  unless --offline asked for the offline rows alone (exit 0, still pin-measured=no).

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
RETRY = ROOT / 'ci' / 'apt-retry'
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


def row_no_live(work):
    bad = []
    body = joined(cf())
    for m in re.finditer(r'apt-get\b[^&;\n]*?\b(update|install)\b[^&;\n]*', body):
        if '--snapshot' not in m[0]:
            bad.append('live: ' + m[0].strip()[:70])
    if 'apt-get' not in body:
        bad.append('no apt-get at all')
    if re.search(r'archive\.ubuntu\.com|security\.ubuntu\.com', body):
        bad.append('names the live archive')
    return '; '.join(bad)


def row_one_date(work):
    dates = set(re.findall(r'--snapshot\s+(\S+)', joined(cf())))
    if not dates:
        return 'no snapshot date'
    if len(dates) != 1:
        return 'dates differ: ' + ', '.join(sorted(dates))
    return '' if re.fullmatch(r'\d{8}T\d{6}Z', dates.pop()) else 'not a snapshot timestamp'


def row_ca(work):
    body = joined(cf())
    m = re.search(r'COPY\s+bootstrap/(\S+\.deb)\s+/pins/ca\.deb', body)
    if not m:
        return 'no pinned CA bundle COPY'
    deb = ROOT / 'ci' / 'bootstrap' / m[1]
    if not deb.exists():
        return '%s does not exist' % deb.name
    want = re.findall(r"printf '%s  %s\\n' ([0-9a-f]{64}) /pins/ca\.deb", cf())
    if not want:
        return 'the Containerfile does not check the bundle by sha256'
    if cf().count('sha256sum -c') < 2 and 'for pass in 1 2' not in cf():
        return 'the bundle is read once, not twice'
    have = hashlib.sha256(deb.read_bytes()).hexdigest()
    return '' if have == want[0] else 'deb sha256 %s, Containerfile wants %s' % (have, want[0])


def row_tag(work):
    src = INC.read_text()
    copied = re.findall(r'^COPY\s+(\S+)', cf(), re.M)
    if not copied:
        return 'the Containerfile copies nothing in, so there is nothing to cover'
    miss = [c for c in copied if c.split('/')[0] not in src]
    return ('the tag does not cover: ' + ', '.join(miss)) if miss else ''


def apt_retry(args, env):
    if not RETRY.exists():
        return 127, '', 'ci/apt-retry does not exist'
    d = subprocess.run(['sh', str(RETRY)] + args, capture_output=True, text=True, env=dict(os.environ, **env), timeout=60)
    return d.returncode, d.stdout, d.stderr


def row_retry_names(work):
    code, out, err = apt_retry(['2', 'sh', '-c', 'exit 100'], {'APT_RETRY_DELAY': '0'})
    if code != 75:
        return 'exit %d, wanted 75: %s' % (code, err.strip())
    return '' if re.search(r'^FETCH-FAILURE package mirror: .* failed 2 times', err, re.M) else 'no named line: %r' % err.strip()


def row_retry_recovers(work):
    flag = Path(work) / 'once'
    cmd = 'if [ -e %s ]; then exit 0; else : > %s; exit 100; fi' % (flag, flag)
    code, out, err = apt_retry(['3', 'sh', '-c', cmd], {'APT_RETRY_DELAY': '0'})
    return '' if code == 0 else 'exit %d: %s' % (code, err.strip())


class Skip(Exception):
    pass


def row_real(work):
    m = re.search(r'^FROM\s+docker\.io/library/ubuntu:[^@\s]+@(sha256:[0-9a-f]{64})', cf(), re.M)
    d = re.search(r'--snapshot\s+(\d{8}T\d{6}Z)', joined(cf()))
    if not m or not d:
        return 'no digest or snapshot date to check'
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
        try:
            urllib.request.urlopen('https://snapshot.ubuntu.com/ubuntu/%s/dists/noble/InRelease' % d[1], timeout=30)
        except urllib.error.HTTPError as e:
            return 'the snapshot %s does not answer (HTTP %d)' % (d[1], e.code)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        if isinstance(e, urllib.error.HTTPError):
            return 'registry answered HTTP %d' % e.code
        raise Skip('no-network')
    return ('', 'digest %s…, snapshot %s' % (m[1][7:19], d[1]))


OFFLINE = [('image-base-by-digest', row_digest), ('image-no-live-archive', row_no_live),
           ('image-snapshot-one-date', row_one_date), ('image-ca-bootstrap-pinned', row_ca),
           ('image-tag-covers-context', row_tag), ('apt-retry-names-failure', row_retry_names),
           ('apt-retry-recovers', row_retry_recovers)]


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
