#!/usr/bin/env python3
"""Select an installed iPhone runtime for the CI unit suite from simctl JSON."""
import json
import re
import sys


def main():
    candidates = []
    for runtime, devices in json.load(sys.stdin).get('devices', {}).items():
        match = re.fullmatch(r'com\.apple\.CoreSimulator\.SimRuntime\.iOS-(\d+)(?:-(\d+))?(?:-(\d+))?', runtime)
        if not match:
            continue
        version = tuple(int(part or 0) for part in match.groups())
        if version[0] < 18:  # The app's declared minimum deployment target.
            continue
        for device in devices:
            udid = device.get('udid', '')
            if (device.get('isAvailable') is True and device.get('name', '').startswith('iPhone ')
                    and re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', udid)):
                candidates.append((version, device['name'], udid))
    if not candidates:
        print('No supported available iPhone simulator; inspect simctl runtimes for the selected Xcode.', file=sys.stderr)
        return 1
    print('IOS_TEST_DESTINATION=platform=iOS Simulator,id=' + max(candidates)[2])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
