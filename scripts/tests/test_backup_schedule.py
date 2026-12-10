"""Backup-owned schedule validation and fail-closed entrypoint admission."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


RUNNER = Path(__file__).resolve().parents[2] / 'deploy/hrms/backup-runner'
BASH = os.environ.get('GIT_BASH', r'C:\Program Files\Git\bin\bash.exe' if os.name == 'nt' else shutil.which('bash') or '')


class BackupScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.zones = self.root / 'zoneinfo'
        # A real, fixed-offset TZif v1 file; no system timezone dependency.
        tzif = b'TZif\0' + b'\0' * 15 + struct.pack('>6l', 0, 0, 0, 0, 1, 4) + struct.pack('>lbb', 0, 0, 0) + b'UTC\0'
        for name in ('UTC', 'Asia/Kolkata', 'Etc/GMT+5'):
            path = self.zones / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(tzif)

    def module(self):
        spec = importlib.util.spec_from_file_location('backup_schedule', RUNNER / 'backup_schedule.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_accepts_bounded_numeric_lists_ranges_and_steps(self):
        validate = self.module().validate_cron
        for text in ('0 2 * * *', '0,15,30,45 0-23/2 1-31/2 1,6,12 0,7', '*/59 */23 */31 */12 */7', '0 0 29 2 *'):
            with self.subTest(text=text):
                validate(text)

    def test_rejects_invalid_bounds_steps_and_structure(self):
        validate = self.module().validate_cron
        invalid = ('', ' 0 2 * * *', '0  2 * * *', '0 2 * * * ',
                   '60 2 * * *', '0 24 * * *', '0 0 0 * *', '0 0 1 13 *', '0 0 * * 8',
                   '*/0 * * * *', '*/61 * * * *', '0/2 * * * *', '1-0 * * * *',
                   '0,,1 * * * *', '1-2-3 * * * *', '@daily', '* * * * * *',
                   '0\t2 * * *', '0 2 * * *\n', '٠ 2 * * *', '0 ' * 130)
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate(text)

    def test_calendar_checks_follow_cron_dom_dow_or_and_star_prefix(self):
        validate = self.module().validate_cron
        for text in ('0 0 31 2 *', '0 0 31 4 *', '0 0 31 2 */2', '0 0 31 2 *,1'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate(text)
        # Both restricted fields use OR; Sunday aliases both allow February Sundays.
        for text in ('0 0 31 2 0', '0 0 31 2 7', '0 0 31 2 1,*', '0 0 29 2 *'):
            with self.subTest(text=text):
                validate(text)

    def test_defaults_and_review_gate_are_explicit(self):
        validate = self.module().validate_environment
        self.assertEqual(validate({}, self.zones), {
            'cron': '0 2 * * *', 'timezone': 'Asia/Kolkata',
            'enabled': False, 'reviewed': False, 'runOnStartup': False})
        with self.assertRaises(ValueError):
            validate({'BACKUP_SCHEDULE_ENABLED': 'true'}, self.zones)
        validate({'BACKUP_SCHEDULE_ENABLED': 'true', 'BACKUP_SCHEDULE_REVIEWED': 'true',
                  'BACKUP_RUN_ON_STARTUP': 'true'}, self.zones)

    def test_all_boolean_switches_require_literal_true_or_false(self):
        validate = self.module().validate_environment
        for name in ('BACKUP_SCHEDULE_ENABLED', 'BACKUP_SCHEDULE_REVIEWED', 'BACKUP_RUN_ON_STARTUP'):
            for value in ('True', 'FALSE', '1', 'yes', '', ' true'):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    validate({name: value}, self.zones)

    def test_timezone_requires_contained_existing_iana_tzif(self):
        validate = self.module().validate_environment
        for timezone in ('UTC', 'Asia/Kolkata', 'Etc/GMT+5'):
            with self.subTest(timezone=timezone):
                validate({'BACKUP_TIMEZONE': timezone}, self.zones)
        (self.zones / 'Broken').write_text('not a timezone')
        for timezone in ('Missing/Zone', '../UTC', '/UTC', 'Asia//Kolkata', 'Broken', ''):
            with self.subTest(timezone=timezone), self.assertRaises(ValueError):
                validate({'BACKUP_TIMEZONE': timezone}, self.zones)

    def test_cli_returns_failure_for_invalid_configuration(self):
        main = self.module().main
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(main({'BACKUP_CRON': '60 * * * *'}, self.zones), 1)
            self.assertEqual(main({}, self.zones), 0)
        self.assertIn('ERROR:', errors.getvalue())

    @unittest.skipUnless(BASH and Path(BASH).is_file(), 'native Bash unavailable')
    def test_entrypoint_validates_before_any_initialization_write(self):
        bootstrap = self.root / 'bash-env.sh'
        bootstrap.write_text('''mkdir() { echo "INITIALIZATION_REACHED:${TZ-unset}" >&2; exit 77; }
python3() {
  [ "$1" = /usr/local/lib/hrms-backup/backup_schedule.py ] || exit 78
  "$TEST_PYTHON" -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); import backup_schedule; raise SystemExit(backup_schedule.main(zoneinfo_root=Path(sys.argv[2])))' "$TEST_RUNNER" "$TEST_ZONES"
}
''', encoding='utf-8')
        base = {k: v for k, v in os.environ.items() if not k.startswith('BACKUP_')}
        base.update(BASH_ENV=bootstrap.as_posix(), TEST_PYTHON=Path(sys.executable).as_posix(),
                    TEST_RUNNER=RUNNER.as_posix(), TEST_ZONES=self.zones.as_posix(), MSYS_NO_PATHCONV='1', TZ='UTC')
        cases = [({'BACKUP_CRON': ''}, 1), ({'BACKUP_CRON': '60 * * * *'}, 1), ({'BACKUP_CRON': '0 0 31 2 *'}, 1),
                 ({'BACKUP_TIMEZONE': 'Missing/Zone'}, 1), ({'BACKUP_SCHEDULE_ENABLED': 'yes'}, 1),
                 ({'BACKUP_SCHEDULE_REVIEWED': 'TRUE'}, 1), ({'BACKUP_RUN_ON_STARTUP': '1'}, 1),
                 ({'BACKUP_SCHEDULE_ENABLED': 'true'}, 1), ({}, 77)]
        for configuration, expected in cases:
            with self.subTest(configuration=configuration):
                result = subprocess.run([BASH, '--noprofile', '--norc', str(RUNNER / 'backup-entrypoint.sh')],
                                        env={**base, **configuration}, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 1:
                    self.assertNotIn('INITIALIZATION_REACHED', result.stderr)
                else:
                    self.assertIn('INITIALIZATION_REACHED:Asia/Kolkata', result.stderr)


if __name__ == '__main__':
    unittest.main()
