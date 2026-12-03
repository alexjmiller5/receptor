import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SIGN_SCRIPT = ROOT / 'scripts/sign-ios-ci.sh'


class BuildNumberTests(unittest.TestCase):
    def test_invalid_build_numbers_fail_before_signing(self):
        # Stop at the first external command for a valid number, before touching any keychain.
        harness = '''
mktemp() { printf 'reached signing setup\\n' >&2; return 19; }
source "$1"
'''
        for number in ('42', '', '0', '042', '-1', '1.2', '４２'):
            with self.subTest(number=number):
                result = subprocess.run(
                    ['/bin/bash', '-c', harness, 'test', str(SIGN_SCRIPT)],
                    env={'BUILD_NUMBER': number},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if number == '42':
                    self.assertEqual((result.returncode, result.stderr), (19, 'reached signing setup\n'))
                else:
                    self.assertEqual((result.returncode, result.stderr), (1, 'BUILD_NUMBER must be a positive integer\n'))

    def test_workflow_passes_build_number_to_all_ios_targets(self):
        workflow = (ROOT / '.github/workflows/release-ios.yml').read_text()
        self.assertIn('BUILD_NUMBER: ${{ github.run_number }}', workflow)
        self.assertIn('CURRENT_PROJECT_VERSION="$BUILD_NUMBER"', SIGN_SCRIPT.read_text())
        project = (ROOT / 'project.yml').read_text()
        self.assertEqual(project.count('CFBundleVersion: $(CURRENT_PROJECT_VERSION)'), 4)


if __name__ == '__main__':
    unittest.main()
