import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

source = Path(__file__).resolve().parents[1] / 'deploy/recovery/check.py'
spec = importlib.util.spec_from_file_location('recovery', source)
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class GatewayRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'status.json'
        self.outcome = self.mock('health', 'unreachable')
        self.ready = self.mock('database_ready', True)
        self.mock('ensure_containers', None)
        self.service = self.mock('unit_state', 'active')
        self.cli = self.mock('command', Mock(returncode=0, stdout='1\n'))
        self.action = self.mock('subprocess.run', None)

    def mock(self, name, value):
        action = patch(__name__ + '.recovery.' + name, return_value=value)
        self.addCleanup(action.stop)
        return action.start()

    def check(self, times=1):
        for _ in range(times):
            recovery.check(self.path)

    def test_intermittent_failure_resets(self):
        self.check(2)
        self.outcome.return_value = 'ok'
        self.check()
        self.assertEqual(json.loads(self.path.read_text())['failures'], 0)
        self.action.assert_not_called()

    def test_dead_gateway_restarted_once(self):
        self.check(4)
        self.action.assert_called_once_with(['systemctl', '--no-block', 'restart', recovery.GATEWAY], check=True)

    def test_does_not_restart_during_database_recovery_or_shutdown(self):
        self.outcome.return_value = 'database'
        self.ready.return_value = False
        self.check(3)
        self.ready.return_value = True
        self.cli.return_value = Mock(returncode=1, stdout='')
        self.check()
        self.cli.return_value = Mock(returncode=0, stdout='1')
        self.service.return_value = 'deactivating'
        self.check()
        self.action.assert_not_called()

    def test_stopped_frontend_recovers_through_its_own_service(self):
        self.outcome.return_value = 'ok'
        self.service.return_value = 'inactive'
        self.check(2)
        self.action.assert_not_called()
        self.check()
        self.action.assert_called_once_with(['systemctl', '--no-block', 'start', 'nginx.service'], check=True)

    def test_start_wait_rechecks_after_wal_replay(self):
        self.ready.side_effect = [False, False, True]
        with patch.object(recovery.time, 'sleep') as sleep:
            recovery.wait_database()
        self.assertEqual(sleep.call_count, 2)


if __name__ == '__main__':
    unittest.main()
