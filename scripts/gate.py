"""PreToolUse hook: inspect what Claude's `git commit` is about to commit.

Prints a deny or ask decision as JSON, or nothing when the commit looks fine.
Any crash exits 1, which Claude Code treats as a non-blocking hook error, so a
broken gate never stops commits.
"""
import fnmatch
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys

PROTECTED_BRANCHES = {"main", "master"}

SECRET_FILES = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx",
    "id_rsa", "id_ed25519", "credentials.json",
]
ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template")

# Only formats with a recognisable prefix: these block outright, so they must not misfire.
KEY_PATTERNS = [
    ("AWS access key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("GitHub token", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"),
    ("Anthropic API key", r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    ("OpenAI API key", r"\bsk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}|\bsk-[A-Za-z0-9]{32,}"),
    ("Google API key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("Slack token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    ("Hugging Face token", r"\bhf_[A-Za-z0-9]{30,}\b"),
    ("Groq API key", r"\bgsk_[A-Za-z0-9]{40,}\b"),
    ("private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
KEY_PATTERNS = [(label, re.compile(pattern)) for label, pattern in KEY_PATTERNS]

# A quoted literal assigned to a secret-looking name. Too loose to block on, so it only asks.
ASSIGNMENT = re.compile(
    r"""(?i)(?:password|passwd|secret|api[_-]?key|token)\w*["']?\s*[:=]\s*["'][^"'\s]{8,}["']"""
)

SEPARATORS = "();<>|&\n"
MAX_FINDINGS = 20


def tokenize(command, powershell):
    lex = shlex.shlex(command, posix=True, punctuation_chars=SEPARATORS)
    lex.whitespace_split = True
    lex.whitespace = " \t\r"
    # A '#' comment would swallow the newline that separates it from the next command.
    lex.commenters = ""
    if powershell:
        lex.escape = ""  # backslash is a path separator there, not an escape
    try:
        return list(lex)
    except ValueError:  # unbalanced quotes
        return re.findall(r"[();<>|&\n]+|[^\s();<>|&]+", command)


def git_calls(tokens):
    """Yield (subcommand, args, -C directory) for each git call, in order."""
    segment = []
    for token in tokens + [";"]:
        if not token or token.strip(SEPARATORS):
            segment.append(token)
            continue
        names = [t.replace("\\", "/").rsplit("/", 1)[-1].lower() for t in segment]
        start = next((i for i, n in enumerate(names) if n in ("git", "git.exe")), None)
        if start is not None:
            rest, directory = segment[start + 1:], "."
            while rest and rest[0].startswith("-"):
                if rest[0] in ("-C", "-c") and len(rest) > 1:
                    if rest[0] == "-C":
                        directory = rest[1]
                    rest = rest[2:]
                else:
                    rest = rest[1:]
            if rest:
                yield rest[0], rest[1:], directory
        segment = []


def commit_flags(args):
    """Return which of 'no_verify' and 'all' the commit arguments turn on."""
    flags, skip = set(), False
    for arg in args:
        if skip:
            skip = False
        elif arg == "--":
            break
        elif arg == "--no-verify":
            flags.add("no_verify")
        elif arg == "--all":
            flags.add("all")
        elif arg.startswith("-") and not arg.startswith("--"):
            for i, letter in enumerate(arg[1:], 1):
                if letter == "n":
                    flags.add("no_verify")
                elif letter == "a":
                    flags.add("all")
                elif letter in "mFCct":  # takes a value: the rest of this word, or the next one
                    skip = i == len(arg) - 1
                    break
                elif letter in "Su":  # optional value attached to the flag
                    break
    return flags


def find_commit(command, powershell):
    """Return (flags, stages_late, directory) for the commit in a command, or None."""
    commit, added = None, False
    for subcommand, args, directory in git_calls(tokenize(command, powershell)):
        if subcommand == "add":
            added = True
        elif subcommand == "commit":
            flags = commit_flags(args)
            if commit is None:
                commit = [set(), False, directory]
            commit[0] |= flags
            commit[1] |= added or "all" in flags
    return commit


def git(repo, *args):
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=repo, capture_output=True, encoding="utf-8", errors="replace",
    )
    return proc.stdout if proc.returncode == 0 else None


def is_secret_file(path):
    name = posixpath.basename(path)
    if name.startswith(".env.") and name.endswith(ENV_TEMPLATE_SUFFIXES):
        return False
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in SECRET_FILES)


def staged_additions(repo):
    """Yield (path, line number, text) for every line the commit would add."""
    diff = git(repo, "diff", "--cached", "--unified=0", "--no-color", "--no-ext-diff") or ""
    path, number, in_hunk = None, 0, False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, in_hunk = None, False
        elif not in_hunk and line.startswith("+++ "):
            # git appends a tab after names that contain spaces
            path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            number, in_hunk = int(re.match(r"@@ -\S+ \+(\d+)", line).group(1)), True
        elif in_hunk and line.startswith("+") and path:
            yield path, number, line[1:]
            number += 1


def inspect(repo):
    """Return (deny reasons, ask reasons) for the staged changes in a repository."""
    deny, ask = [], []
    names = git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR") or ""
    for path in names.splitlines():
        if is_secret_file(path):
            deny.append(f"{path}: secret file must not be committed")
    for path, number, text in staged_additions(repo):
        label = next((label for label, pattern in KEY_PATTERNS if pattern.search(text)), None)
        if label:
            deny.append(f"{path}:{number}: looks like a real {label}")
        elif ASSIGNMENT.search(text):
            ask.append(f"{path}:{number}: literal value assigned to a secret-looking name")
    branch = (git(repo, "branch", "--show-current") or "").strip()
    if branch in PROTECTED_BRANCHES:
        ask.append(f"this commits directly to the '{branch}' branch")
    return deny, ask


def emit(decision, intro, reasons):
    shown = reasons[:MAX_FINDINGS]
    if len(reasons) > MAX_FINDINGS:
        shown.append(f"... and {len(reasons) - MAX_FINDINGS} more")
    reason = "commit-gate: " + intro + "\n" + "\n".join(f"- {r}" for r in shown)
    json.dump({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}, sys.stdout)


def main():
    event = json.load(sys.stdin.buffer)
    commit = find_commit(event["tool_input"]["command"], event["tool_name"] == "PowerShell")
    if commit is None:
        return
    flags, stages_late, directory = commit

    deny, ask = [], []
    if "no_verify" in flags:
        deny.append("--no-verify skips the repository's git hooks; commit without it "
                    "and fix whatever the hooks report")
    if stages_late:
        deny.append("staging and committing in one command (git add ... && git commit, "
                    "or commit -a) leaves nothing to inspect; run git add as its own "
                    "command first, then git commit")

    repo = os.path.join(event["cwd"], directory)
    if os.path.isdir(repo) and git(repo, "rev-parse", "--is-inside-work-tree"):
        found_deny, found_ask = inspect(repo)
        deny += found_deny
        ask += found_ask

    if deny:
        emit("deny", "commit blocked. Fix these, then commit again. Do not work around "
             "this check; if the user really intends this commit, they can run git "
             "commit themselves in a terminal.", deny)
    elif ask:
        emit("ask", "please confirm this commit.", ask)


if __name__ == "__main__":
    main()
