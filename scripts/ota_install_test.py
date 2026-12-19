import contextlib
import importlib.util
import io
import json
import os
import plistlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('ota_install', Path(__file__).with_name('ota-install.py'))


def load():
    module = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(module)
    return module


def make_ipa(path, name='Example & Co'):
    info = plistlib.dumps({'CFBundleIdentifier': 'com.example.app', 'CFBundleShortVersionString': '1.0',
                           'CFBundleVersion': '7', 'CFBundleDisplayName': name})
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('Payload/Example.app/Info.plist', info)
    return path


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.ota = load()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ipa = make_ipa(Path(tmp.name) / 'App.ipa')
        self.sent = []

    def fake_urlopen(self, req, timeout):
        self.sent.append(req)
        body = {'title': 'Example & Co', 'version': '1.0', 'expires': 1_900_000_000_000,
                'page': 'https://page.example/'}
        return Response(json.dumps(body).encode())

    def run_main(self, *argv, env=None):
        env = env if env is not None else {'OTA_ACCESS_CLIENT_ID': 'id', 'OTA_ACCESS_CLIENT_SECRET': 'secret',
                      'OTA_URL': 'https://page.example/'}
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=True), patch('urllib.request.urlopen', self.fake_urlopen), \
                contextlib.redirect_stdout(out):
            self.ota.main(['ota-install', *argv])
        return out.getvalue()

    def test_publish_sends_metadata_and_access_token(self):
        out = self.run_main(str(self.ipa), '--retain-until', '2027-01-01T00:00:00+00:00')
        req = self.sent[0]
        self.assertEqual((req.method, req.full_url), ('POST', 'https://page.example/api/builds'))
        h = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(h['x-bundle'], 'com.example.app')
        self.assertEqual(h['x-build'], '7')
        self.assertEqual(h['x-title'], 'Example%20%26%20Co')
        self.assertEqual(h['x-expires'], '2027-01-01T00:00:00+00:00')
        self.assertEqual((h['cf-access-client-id'], h['cf-access-client-secret']), ('id', 'secret'))
        self.assertEqual(req.data, self.ipa.read_bytes())
        self.assertIn('install page: https://page.example/', out)

    def test_access_command_supplies_the_token(self):
        self.run_main('--withdraw', 'com.example.app',
                      env={'OTA_ACCESS_COMMAND': "printf 'cid\\ncsecret\\n'"})
        req = self.sent[0]
        self.assertEqual((req.method, req.full_url),
                         ('DELETE', 'https://install-page.nqipomyrjb.workers.dev/api/builds/com.example.app'))
        self.assertEqual(req.get_header('Cf-access-client-secret'), 'csecret')

    def test_refuses_without_token_or_with_bad_input(self):
        with self.assertRaises(SystemExit):
            self.run_main(str(self.ipa), env={})
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_main('--withdraw', '../x')
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_main(str(self.ipa), '--retain-until', '2027-01-01')
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
