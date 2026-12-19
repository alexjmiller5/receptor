#!/usr/bin/env python3
"""Publish a signed .ipa to the cloud install page, or withdraw an app from it.

`ota-install.py <App.ipa>` uploads the app and prints the page URL: open it in
Safari on the phone (any network) and tap Install. Every app shares the page:
a newer build of an app replaces its entry, and entries expire after 48 h
unless --retain-until names a verified signing expiry. `--withdraw BUNDLE`
removes an app.

The page sits behind Cloudflare Access; this client authenticates with an
Access service token minted for its caller: OTA_ACCESS_CLIENT_ID and
OTA_ACCESS_CLIENT_SECRET, or OTA_ACCESS_COMMAND, a shell command printing the
client id and secret on two lines. OTA_URL selects another deployment.
"""

import argparse
import json
import os
import plistlib
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

DEFAULT_URL = 'https://install-page.nqipomyrjb.workers.dev'


def read_ipa(ipa):
    try:
        with zipfile.ZipFile(ipa) as z:
            name = next(n for n in z.namelist()
                        if n.startswith('Payload/') and n.endswith('.app/Info.plist') and n.count('/') == 2)
            info = plistlib.loads(z.read(name))
    except (zipfile.BadZipFile, StopIteration):
        raise SystemExit(f'not an .ipa: no Payload/<App>.app/Info.plist inside {ipa}')
    return {'bundle': info['CFBundleIdentifier'],
            'version': info.get('CFBundleShortVersionString', ''),
            'build': info.get('CFBundleVersion', ''),
            'title': info.get('CFBundleDisplayName') or info.get('CFBundleName') or info['CFBundleIdentifier']}


def retain_until(value):
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        parsed = None
    if parsed is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError('expected signing expiry as an ISO 8601 date and time with timezone')
    return parsed


def access_token():
    if os.environ.get('OTA_ACCESS_CLIENT_ID') and os.environ.get('OTA_ACCESS_CLIENT_SECRET'):
        return os.environ['OTA_ACCESS_CLIENT_ID'], os.environ['OTA_ACCESS_CLIENT_SECRET']
    command = os.environ.get('OTA_ACCESS_COMMAND')
    if not command:
        raise SystemExit('set OTA_ACCESS_CLIENT_ID and OTA_ACCESS_CLIENT_SECRET, or OTA_ACCESS_COMMAND '
                         '(the Access service token for this caller)')
    lines = subprocess.run(command, shell=True, check=True, capture_output=True, text=True).stdout.split()
    if len(lines) != 2:
        raise SystemExit('OTA_ACCESS_COMMAND must print the client id and secret on two lines')
    return lines[0], lines[1]


def request(method, path, *, body=None, headers=None):
    base = os.environ.get('OTA_URL', DEFAULT_URL).rstrip('/')
    client_id, secret = access_token()
    auth = {'CF-Access-Client-Id': client_id, 'CF-Access-Client-Secret': secret}
    req = urllib.request.Request(base + path, data=body, method=method,
                                 headers={'User-Agent': 'ota-install/1', **auth, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f'install page refused {method} {path}: HTTP {e.code} {e.read()[:300]!r}')


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('ipa', type=Path, nargs='?')
    parser.add_argument('--retain-until', type=retain_until, metavar='SIGNING-EXPIRY')
    parser.add_argument('--withdraw', metavar='BUNDLE')
    args = parser.parse_args(argv[1:])
    if args.withdraw:
        if args.ipa or args.retain_until:
            parser.error('--withdraw cannot be combined with publication')
        if not re.fullmatch(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*', args.withdraw):
            parser.error('invalid bundle identifier')
        request('DELETE', f'/api/builds/{args.withdraw}')
        return
    if args.ipa is None:
        parser.error('an IPA path is required for publication')
    if not args.ipa.is_file():
        raise SystemExit(f'no such file: {args.ipa}')
    meta = read_ipa(args.ipa)
    headers = {'Content-Type': 'application/octet-stream', 'X-Bundle': meta['bundle'],
               'X-Version': meta['version'], 'X-Build': meta['build'],
               'X-Title': urllib.parse.quote(meta['title'])}
    if args.retain_until:
        headers['X-Expires'] = args.retain_until.isoformat()
    entry = json.loads(request('POST', '/api/builds', body=args.ipa.read_bytes(), headers=headers))
    until = datetime.fromtimestamp(entry['expires'] / 1000).astimezone()
    print(f"install page: {entry['page']}")
    print(f"open it in Safari on the phone and tap Install - {entry['title']} {entry['version']}, "
          f"listed until {until:%Y-%m-%d %H:%M %Z}")


if __name__ == '__main__':
    main(sys.argv)
