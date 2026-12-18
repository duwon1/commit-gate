import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
GATE = PLUGIN / "scripts" / "gate.py"

# Assembled at runtime so this file never contains a string the gate would block.
FAKE_KEYS = {
    "AWS": "AKIA" + "ABCDEFGHIJKLMNOP",
    "GitHub": "ghp_" + "a1B2c3D4e5" * 4,
    "GitHub fine-grained": "github_pat_" + "a1B2c3D4e5" * 3,
    "Anthropic": "sk-ant-" + "api03-" + "a1B2c3D4e5" * 3,
    "OpenAI": "sk-" + "a1B2c3D4e5" * 5,
    "OpenAI project": "sk-proj-" + "a1B2_c3D4-e5" * 3,
    "Google": "AIza" + "a1B2c3D4e5" * 3 + "abcde",
    "Slack": "xoxb-" + "1234567890-abcdefghij",
    "Hugging Face": "hf_" + "a1B2c3D4e5" * 4,
    "Groq": "gsk_" + "a1B2c3D4e5" * 5,
    "private key": "-----BEGIN " + "RSA PRIVATE KEY-----",
}
AWS_KEY = FAKE_KEYS["AWS"]


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class GateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "feature")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "config", "user.name", "Test")

    def stage(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        git(self.repo, "add", "--", name)

    def event(self, command, tool="Bash", cwd=None):
        return json.dumps({
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": {"command": command},
            "cwd": str(cwd or self.repo),
        }).encode()

    def run_gate(self, command, tool="Bash", cwd=None):
        return subprocess.run(
            [sys.executable, str(GATE)],
            input=self.event(command, tool, cwd),
            capture_output=True,
        )

    def gate(self, command, tool="Bash", cwd=None):
        """Return (decision, reason); decision is None when the gate stays silent."""
        proc = self.run_gate(command, tool, cwd)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        if not proc.stdout.strip():
            return None, ""
        out = json.loads(proc.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        return out["permissionDecision"], out["permissionDecisionReason"]

    def test_ignores_commands_that_are_not_commits(self):
        self.stage("config.py", f'key = "{AWS_KEY}"\n')
        for command in [
            "git status",
            "git log --grep commit",
            "git commit-graph write",
            'echo "git commit -m x"',
        ]:
            with self.subTest(command=command):
                self.assertEqual(self.gate(command)[0], None)

    def test_clean_commit_on_feature_branch_passes(self):
        self.stage("app.py", "print('hello')\n")
        self.assertEqual(self.gate('git commit -m "add app"')[0], None)

    def test_blocks_known_key_and_hides_its_value(self):
        self.stage("config.py", f'region = "us-east-1"\nkey = "{AWS_KEY}"\n')
        decision, reason = self.gate("git commit -m x")
        self.assertEqual(decision, "deny")
        self.assertIn("config.py:2", reason)
        self.assertNotIn(AWS_KEY, reason)

    def test_blocks_every_known_key_family(self):
        for family, key in FAKE_KEYS.items():
            with self.subTest(family=family):
                self.stage("config.txt", f"value: {key}\n")
                self.assertEqual(self.gate("git commit -m x")[0], "deny")

    def test_blocks_secret_files_but_not_templates(self):
        self.stage(".env.example", "API_URL=\n")
        self.assertEqual(self.gate("git commit -m x")[0], None)
        for name in [".env", "deploy/.env.local", "certs/server.pem", "id_rsa"]:
            with self.subTest(name=name):
                self.stage(name, "placeholder\n")
                decision, reason = self.gate("git commit -m x")
                self.assertEqual(decision, "deny")
                self.assertIn(name, reason)
                git(self.repo, "rm", "-q", "--cached", "--", name)

    def test_blocks_no_verify(self):
        self.stage("app.py", "print('hello')\n")
        for command in [
            "git commit --no-verify -m x",
            "git commit -n -m x",
            "git commit -nm x",
        ]:
            with self.subTest(command=command):
                decision, reason = self.gate(command)
                self.assertEqual(decision, "deny")
                self.assertIn("--no-verify", reason)

    def test_blocks_staging_inside_the_commit_command(self):
        self.stage("app.py", "print('hello')\n")
        for command in [
            "git add . && git commit -m x",
            "git add .; git commit -m x",
            "git add .\ngit commit -m x",
            "git commit -am x",
            "git commit --all -m x",
        ]:
            with self.subTest(command=command):
                decision, reason = self.gate(command)
                self.assertEqual(decision, "deny")
                self.assertIn("git add", reason)

    def test_message_text_is_not_read_as_flags_or_commands(self):
        self.stage("app.py", "print('hello')\n")
        heredoc = (
            "git commit -m \"$(cat <<'EOF'\n"
            'Document "git add" and the -n flag\n'
            "\n"
            "git add -A is explained; --no-verify stays blocked.\n"
            "EOF\n"
            ')"'
        )
        for command in ['git commit -m "-a"', "git commit -m x && git add later.txt", heredoc]:
            with self.subTest(command=command):
                self.assertEqual(self.gate(command)[0], None)

    def test_asks_about_suspicious_assignment(self):
        self.stage("settings.py", 'DB_PASSWORD = "' + "hunter2" * 2 + '"\n')
        decision, reason = self.gate("git commit -m x")
        self.assertEqual(decision, "ask")
        self.assertIn("settings.py:1", reason)
        self.assertNotIn("hunter2", reason)

    def test_asks_before_committing_to_main_or_master(self):
        self.stage("app.py", "print('hello')\n")
        for branch in ["main", "master"]:
            with self.subTest(branch=branch):
                git(self.repo, "branch", "-m", branch)
                decision, reason = self.gate("git commit -m x")
                self.assertEqual(decision, "ask")
                self.assertIn(branch, reason)

    def test_deny_wins_over_ask(self):
        git(self.repo, "branch", "-m", "main")
        self.stage("config.py", f'key = "{AWS_KEY}"\n')
        self.assertEqual(self.gate("git commit -m x")[0], "deny")

    def test_removing_a_key_passes(self):
        self.stage("config.py", f'key = "{AWS_KEY}"\n')
        git(self.repo, "commit", "-q", "-m", "history")
        self.stage("config.py", 'key = ""\n')
        self.assertEqual(self.gate("git commit -m x")[0], None)

    def test_outside_a_repository_passes(self):
        self.assertEqual(self.gate("git commit -m x", cwd=self.root)[0], None)

    def test_powershell_tool_gets_the_same_checks(self):
        self.stage("config.py", f'key = "{AWS_KEY}"\n')
        self.assertEqual(self.gate("git commit -m x", tool="PowerShell")[0], "deny")
        decision, reason = self.gate("git add .; git commit -m x", tool="PowerShell")
        self.assertEqual(decision, "deny")
        self.assertIn("git add", reason)

    def test_follows_git_dash_C_to_the_repository(self):
        self.stage("config.py", f'key = "{AWS_KEY}"\n')
        self.assertEqual(self.gate("git -C repo commit -m x", cwd=self.root)[0], "deny")
        native = f'git -C "{self.repo}" commit -m x'
        self.assertEqual(self.gate(native, tool="PowerShell", cwd=self.root)[0], "deny")

    def test_non_ascii_path_is_reported_in_ascii_json(self):
        self.stage("설정.py", f'key = "{AWS_KEY}"\n')
        proc = self.run_gate("git commit -m x")
        self.assertTrue(proc.stdout.isascii())
        reason = json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("설정.py:1", reason)

    @unittest.skipUnless(shutil.which("sh"), "the hook command needs sh")
    def test_hook_command_finds_python_and_runs_the_gate(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        commands = {
            handler["command"]
            for group in hooks["hooks"]["PreToolUse"]
            for handler in group["hooks"]
        }
        self.assertEqual(len(commands), 1, "Bash and PowerShell handlers must run the same command")
        # Claude Code substitutes this placeholder before handing the command to the shell.
        command = commands.pop().replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN))
        self.stage("config.py", f'key = "{AWS_KEY}"\n')
        proc = subprocess.run(
            [shutil.which("sh"), "-c", command],
            input=self.event("git commit -m x"),
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        decision = json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"]
        self.assertEqual(decision, "deny")

    def test_broken_input_fails_open(self):
        proc = subprocess.run([sys.executable, str(GATE)], input=b"not json", capture_output=True)
        # Exit 1 is a non-blocking hook error; exit 2 would block the commit.
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, b"")


if __name__ == "__main__":
    unittest.main()
