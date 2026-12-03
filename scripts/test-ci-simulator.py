import json
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPT = Path(__file__).with_name('ci-simulator.py')

class SimulatorSelectionTests(unittest.TestCase):
    def select(self, devices):
        return subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps({'devices': devices}), capture_output=True, text=True)

    def test_uses_an_available_iphone_without_assuming_a_model(self):
        result = self.select({'com.apple.CoreSimulator.SimRuntime.iOS-18-6': [
            {'name': 'iPhone 16', 'udid': '11111111-1111-4111-8111-111111111111', 'isAvailable': True},
            {'name': 'iPhone 17', 'udid': '22222222-2222-4222-8222-222222222222', 'isAvailable': False}]})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'IOS_TEST_DESTINATION=platform=iOS Simulator,id=11111111-1111-4111-8111-111111111111')

    def test_prefers_newest_supported_runtime_and_ignores_ipads(self):
        result = self.select({'com.apple.CoreSimulator.SimRuntime.iOS-18-0': [{'name': 'iPhone 16', 'udid': '11111111-1111-4111-8111-111111111111', 'isAvailable': True}],
                              'com.apple.CoreSimulator.SimRuntime.iOS-26-0': [{'name': 'iPad Pro', 'udid': '33333333-3333-4333-8333-333333333333', 'isAvailable': True}, {'name': 'iPhone 17 Pro', 'udid': '22222222-2222-4222-8222-222222222222', 'isAvailable': True}]})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('22222222-2222-4222-8222-222222222222', result.stdout)

    def test_fails_when_no_supported_phone_runtime_exists(self):
        result = self.select({'com.apple.CoreSimulator.SimRuntime.iOS-17-5': [{'name': 'iPhone 15', 'udid': '11111111-1111-4111-8111-111111111111', 'isAvailable': True}]})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('supported available iPhone', result.stderr)

if __name__ == '__main__':
    unittest.main()
