import os
import sys
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import resume

THREAD = "019a0000-0000-7000-8000-000000000001"
OLD = "019a0000-0000-7000-8000-000000000002"
NEW = "019a0000-0000-7000-8000-000000000003"


class Server:
    def __init__(self):
        self.account = "account-1"
        self.windows = [100, 70]
        self.turn = self.limited(OLD)
        self.sends = []
        self.failure = None
        self.events = [
            {"method": "turn/completed", "params": {"threadId": THREAD, "turn": {
                "id": NEW, "status": "completed",
            }}},
        ]
        self.thread = {
            "id": THREAD, "name": "Test chat", "path": "/tmp/thread.jsonl", "modelProvider": "openai",
        }

    @staticmethod
    def limited(identifier):
        return {"id": identifier, "status": "failed", "error": {"codexErrorInfo": "usageLimitExceeded"}}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def call(self, method, params=None, timeout=None):
        if method == "account/read":
            return {"userId": "fixture", "account": {"type": "chatgpt"}}
        if method == "account/rateLimits/read":
            return {"accountId": self.account, "rateLimits": {
                "limitId": "codex",
                "primary": {"usedPercent": self.windows[0]},
                "secondary": {"usedPercent": self.windows[1]},
            }}
        if method == "thread/list":
            return {"data": [self.thread]}
        if method == "thread/turns/list":
            return {"data": [self.turn]}
        if method == "thread/resume":
            if self.failure == "owner":
                raise resume.RPCError("thread already has an active writer")
            return {"thread": {**self.thread, "status": {"type": "idle"}}}
        if method == "turn/start":
            self.sends.append(params)
            if self.failure == "timeout":
                raise TimeoutError()
            return {"turn": {"id": NEW, "status": "inProgress"}}
        raise AssertionError(method)


class ResumeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = Server()
        self.enterContext(patch.object(resume, "AppServer", return_value=self.server))
        self.enterContext(patch.object(resume, "SUPPORT", Path(directory.name)))

    def state(self):
        return resume.read_state()["jobs"][THREAD]

    def test_waits_for_both_windows_then_resumes_same_chat_once(self):
        resume.arm(THREAD)
        resume.tick()
        self.assertEqual(self.state()["status"], "waiting")
        self.server.windows = [0, 100]
        resume.tick()
        self.assertFalse(self.server.sends)
        self.server.windows = [0, 80]
        resume.tick()
        resume.tick()
        self.assertEqual(self.state()["status"], "done")
        self.assertEqual(len(self.server.sends), 1)
        self.assertEqual(self.server.sends[0]["threadId"], THREAD)
        self.assertEqual(self.server.sends[0]["parentTurnId"], OLD)
        self.assertEqual(self.server.sends[0]["serviceTierForTurn"], "default")

    def test_active_turn_can_be_armed_before_quota_failure(self):
        self.server.turn = {"id": OLD, "status": "interrupted", "startedAt": 1790000000, "items": []}
        resume.arm(THREAD)
        self.server.windows = [0, 0]
        resume.tick()
        self.assertEqual(self.state()["status"], "armed")
        self.assertFalse(self.server.sends)
        self.server.turn = self.server.limited(OLD)
        resume.tick()
        self.assertEqual(self.state()["status"], "done")

    def test_quota_failure_with_final_output_is_not_eligible(self):
        self.server.turn["items"] = [{"type": "agentMessage", "phase": "final_answer"}]
        with self.assertRaises(resume.Problem):
            resume.arm(THREAD)
        self.assertFalse(self.server.sends)

    def test_manual_follow_up_prevents_duplicate(self):
        resume.arm(THREAD)
        self.server.turn = {"id": NEW, "status": "completed"}
        self.server.windows = [0, 0]
        resume.tick()
        self.assertEqual(self.state()["status"], "done")
        self.assertFalse(self.server.sends)

    def test_different_account_waits(self):
        resume.arm(THREAD)
        self.server.account = "account-2"
        self.server.windows = [0, 0]
        resume.tick()
        self.assertIn("ChatGPT account", self.state()["detail"])
        self.assertFalse(self.server.sends)

    def test_active_writer_then_releases(self):
        resume.arm(THREAD)
        self.server.windows = [0, 0]
        self.server.failure = "owner"
        resume.tick()
        self.assertIn("another Codex client", self.state()["detail"])
        self.assertFalse(self.server.sends)
        self.server.failure = None
        resume.tick()
        self.assertEqual(self.state()["status"], "done")

    def test_uncertain_send_is_never_replayed(self):
        resume.arm(THREAD)
        self.server.windows = [0, 0]
        self.server.failure = "timeout"
        resume.tick()
        self.assertEqual(self.state()["status"], "sending")
        resume.tick()
        self.assertEqual(self.state()["status"], "attention")
        with self.assertRaises(resume.Problem):
            resume.arm(THREAD)
        self.assertEqual(len(self.server.sends), 1)

    def test_new_quota_failure_arms_new_turn_with_backoff(self):
        resume.arm(THREAD)
        self.server.windows = [0, 0]
        self.server.events[0]["params"]["turn"] = self.server.limited(NEW)
        resume.tick()
        resume.tick()
        self.assertEqual(self.state()["turn"], NEW)
        self.assertEqual(self.state()["status"], "waiting")
        self.assertGreater(self.state()["retryAt"], time.time())
        self.assertEqual(len(self.server.sends), 1)

    def test_disarmed_chat_never_receives_follow_up(self):
        resume.arm(THREAD)
        resume.disarm(THREAD)
        self.server.windows = [0, 0]
        resume.tick()
        self.assertFalse(self.server.sends)

    def test_model_specific_quota(self):
        quota = self.server.call("account/rateLimits/read")
        quota["rateLimits"]["primary"]["usedPercent"] = 0
        quota["rateLimitsByLimitId"] = {
            "target": {"primary": {"usedPercent": 100}, "normalModelSlug": "test-model"},
        }
        self.assertFalse(resume.quota_gate(quota, "test-model")[0])
        self.assertTrue(resume.quota_gate(quota, "another-model")[0])


class CodexPathTests(unittest.TestCase):
    def test_cli_in_user_applications(self):
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory) / "Applications"
            executable = applications / "ChatGPT.app" / resume.CODEX_IN_BUNDLE
            executable.parent.mkdir(parents=True)
            executable.touch(mode=0o700)
            real_access = os.access
            with patch.object(Path, "home", return_value=Path(directory)), patch.object(
                resume.os, "access",
                side_effect=lambda path, mode: Path(path).is_relative_to(applications) and real_access(path, mode),
            ):
                self.assertEqual(resume.find_codex(), executable)


if __name__ == "__main__":
    unittest.main(verbosity=2)
