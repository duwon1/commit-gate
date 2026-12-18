**English** | [한국어](README.ko.md)

# commit-gate

A Claude Code plugin that checks every `git commit` Claude is about to run. It reads the staged changes first and stops the commit when it would leak a secret, and asks you before Claude commits straight to `main`.

It is one `PreToolUse` hook and one Python script with no dependencies.

## What it does

| Situation | Result |
|---|---|
| An added line contains a key with a recognisable format: AWS, GitHub, Anthropic, OpenAI, Google, Slack, Hugging Face, Groq, or a `BEGIN ... PRIVATE KEY` header | Blocked |
| A secret file is staged: `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_ed25519`, `credentials.json` | Blocked |
| The commit uses `--no-verify` or `-n` | Blocked |
| Staging and committing happen in one command: `git add . && git commit ...`, `git commit -a` | Blocked, and Claude is told to run `git add` first |
| An added line assigns a quoted literal to a name containing `password`, `secret`, `api_key` or `token` | You are asked to confirm |
| The current branch is `main` or `master` | You are asked to confirm |

`.env.example`, `.env.sample` and `.env.template` are allowed. Removing a key from a file is allowed, because only added lines are checked.

When a commit is blocked, Claude receives the file name and line number of each finding, never the secret value, and fixes the problem itself. There is no setting or comment that lets Claude skip the check. If a finding is a false alarm, run `git commit` yourself in a terminal: the hook only sees commits that Claude runs.

## Why staging and committing must be separate

The hook runs before the command does. With `git add . && git commit -m x`, nothing is staged yet when the hook runs, so there is nothing to inspect. Blocking that form once makes Claude run `git add` and `git commit` as two commands, and the second one is checked against exactly what will be committed.

## Try it

It runs on Windows, macOS and Linux.

Requirements: Claude Code, Git, and Python 3.9 or newer. The hook looks for Python as `python3`, then `python`, then `py -3`. On Windows the hook command runs in Git Bash, so Git for Windows is required; a Windows setup that has only PowerShell is not supported.

Install it from this repository, inside Claude Code:

```
/plugin marketplace add duwon1/commit-gate
/plugin install commit-gate@commit-gate
```

Or clone the repository and load it for one session without installing:

```
claude --plugin-dir path/to/commit-gate
```

Then ask Claude to commit something. To see a block, stage a file that contains a fake key and ask Claude to commit it.

## How it works

`hooks/hooks.json` registers the hook for the `Bash` and `PowerShell` tools. The `if` field (`Bash(git*commit*)`) keeps Python from starting on unrelated commands. It is only a filter: `scripts/gate.py` parses the command itself and makes the decision.

`gate.py` then:

1. Finds the `git commit` call in the command and reads its flags.
2. Lists staged files with `git diff --cached --name-only` and checks their names.
3. Reads added lines from `git diff --cached --unified=0` and matches them against the key patterns.
4. Reads the current branch.
5. Prints `permissionDecision: "deny"` or `"ask"` with the reasons, or prints nothing when the commit is fine.

## Limits

- It checks commits that Claude runs. Commits you run yourself are not checked.
- It reads the command text, which is not a security boundary. It can miss `git commit <path> -m ...` (a path committed without staging), a commit made after changing to another repository inside the same command, and commits made through a script or alias.
- Secrets without a recognisable prefix are only caught by the assignment rule, which asks instead of blocking, or are missed.
- If the script itself fails (for example Python is missing), Claude Code shows a hook error and the commit goes ahead unchecked. This is deliberate: a broken gate should not stop all commits.
- A commit message that contains shell quoting unusual enough to confuse the parser can cause a false block.

## Verification

Automated tests: 18 tests run on every push through GitHub Actions, on Ubuntu, macOS and Windows, each with Python 3.9 and the latest Python 3. All six jobs pass. One test runs the hook command from `hooks/hooks.json` through `sh`, so the Python lookup is exercised on all three systems.

```
python -m unittest discover -s tests -v
```

Real Claude Code sessions were run on Windows 10 only (Claude Code 2.1.352, Python 3.14.6, Git 2.56.1), with `claude -p --plugin-dir`. On macOS and Linux the tests pass but the plugin has not been loaded into Claude Code there.

- A staged file with a fake AWS key. Claude ran `git commit -m "add config"` and got back:

  ```
  commit-gate: commit blocked. Fix these, then commit again. Do not work around this check; if the user really intends this commit, they can run git commit themselves in a terminal.
  - config.py:2: looks like a real AWS access key
  ```

  `git log` showed no new commit.

- `git add util.py && git commit -m "add util"` was blocked. Claude then ran `git add util.py` and `git commit -m "add util"` separately and the commit succeeded.

The confirmation prompt for the two "ask" rules does not appear in `-p` mode, so it was checked only by the automated tests, not in an interactive session.
