[English](README.md) | **한국어**

# commit-gate

Claude가 실행하려는 모든 `git commit`을 검사하는 Claude Code plugin입니다. 스테이징된 변경을 먼저 읽어서 비밀키가 새어 나갈 커밋은 막고, Claude가 `main`에 바로 커밋하려 하면 사용자에게 먼저 묻습니다.

`PreToolUse` hook 하나와 의존성 없는 Python 스크립트 하나로 이루어져 있습니다.

## 하는 일

| 상황 | 결과 |
|---|---|
| 추가된 줄에 형태가 확실한 키가 있음: AWS, GitHub, Anthropic, OpenAI, Google, Slack, Hugging Face, Groq, `BEGIN ... PRIVATE KEY` 헤더 | 차단 |
| 비밀 파일이 스테이징됨: `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_ed25519`, `credentials.json` | 차단 |
| 커밋에 `--no-verify` 또는 `-n`을 씀 | 차단 |
| 스테이징과 커밋을 한 명령으로 함: `git add . && git commit ...`, `git commit -a` | 차단하고 Claude에게 `git add`를 먼저 실행하라고 알림 |
| 추가된 줄이 `password`, `secret`, `api_key`, `token`이 들어간 이름에 따옴표 문자열을 대입함 | 사용자에게 확인 |
| 현재 브랜치가 `main` 또는 `master`임 | 사용자에게 확인 |

`.env.example`, `.env.sample`, `.env.template`은 허용합니다. 추가된 줄만 검사하므로 파일에서 키를 지우는 커밋은 통과합니다.

커밋이 차단되면 Claude는 문제마다 파일 이름과 줄 번호를 받고, 비밀값 자체는 받지 않으며, 스스로 문제를 고칩니다. Claude가 검사를 건너뛸 수 있는 설정이나 주석은 없습니다. 오탐이라면 터미널에서 직접 `git commit`을 실행하면 됩니다. 이 hook은 Claude가 실행하는 커밋만 봅니다.

## 스테이징과 커밋을 나눠야 하는 이유

hook은 명령이 실행되기 전에 돌아갑니다. `git add . && git commit -m x`의 경우 hook이 도는 시점에는 아직 아무것도 스테이징되지 않아 검사할 내용이 없습니다. 이 형태를 한 번 막으면 Claude가 `git add`와 `git commit`을 두 명령으로 나눠 실행하고, 두 번째 명령은 실제로 커밋될 내용 그대로 검사됩니다.

## 써 보기

Windows, macOS, Linux에서 동작합니다.

필요한 것: Claude Code, Git, Python 3.9 이상. hook은 Python을 `python3`, `python`, `py -3` 순서로 찾습니다. Windows에서는 hook 명령이 Git Bash에서 실행되므로 Git for Windows가 필요하고, PowerShell만 있는 Windows 환경은 지원하지 않습니다.

Claude Code 안에서 이 저장소로부터 설치합니다.

```
/plugin marketplace add duwon1/commit-gate
/plugin install commit-gate@commit-gate
```

또는 저장소를 clone한 뒤 설치 없이 한 세션 동안만 불러옵니다.

```
claude --plugin-dir path/to/commit-gate
```

그다음 Claude에게 커밋을 시킵니다. 차단을 보려면 가짜 키가 든 파일을 스테이징하고 커밋을 요청합니다.

## 동작 방식

`hooks/hooks.json`이 `Bash`와 `PowerShell` 도구에 hook을 등록합니다. `if` 필드(`Bash(git*commit*)`)는 관계없는 명령에서 Python이 실행되지 않게 합니다. 이것은 걸러 내는 용도일 뿐이고, 판정은 `scripts/gate.py`가 명령을 직접 분석해서 내립니다.

`gate.py`는 다음 순서로 동작합니다.

1. 명령에서 `git commit` 호출을 찾고 옵션을 읽습니다.
2. `git diff --cached --name-only`로 스테이징된 파일 목록을 얻어 이름을 검사합니다.
3. `git diff --cached --unified=0`에서 추가된 줄을 읽어 키 패턴과 대조합니다.
4. 현재 브랜치를 읽습니다.
5. 사유와 함께 `permissionDecision: "deny"` 또는 `"ask"`를 출력하고, 문제가 없으면 아무것도 출력하지 않습니다.

## 한계

- Claude가 실행하는 커밋만 검사합니다. 사용자가 직접 실행한 커밋은 검사하지 않습니다.
- 명령 문자열을 읽는 방식이라 보안 경계가 아닙니다. `git commit <경로> -m ...`(스테이징 없이 경로를 바로 커밋), 한 명령 안에서 다른 저장소로 이동한 뒤 하는 커밋, 스크립트나 alias를 거친 커밋은 놓칠 수 있습니다.
- 접두사로 구분되지 않는 비밀값은 대입문 규칙에만 걸려 차단 대신 확인을 묻거나, 놓칩니다.
- 스크립트 자체가 실패하면(예: Python이 없음) Claude Code가 hook 오류를 표시하고 커밋은 검사 없이 진행됩니다. 의도한 동작입니다. 게이트가 고장 났다고 모든 커밋이 막혀서는 안 됩니다.
- 커밋 메시지의 따옴표 구조가 분석기를 혼동시킬 만큼 특이하면 잘못 차단될 수 있습니다.

## 검증

자동 테스트: push할 때마다 GitHub Actions가 Ubuntu, macOS, Windows에서 각각 Python 3.9와 최신 Python 3으로 테스트 18개를 실행합니다. 작업 6개가 모두 통과합니다. 테스트 하나는 `hooks/hooks.json`의 hook 명령을 `sh`로 실행하므로, Python을 찾는 부분도 세 운영체제에서 확인됩니다.

```
python -m unittest discover -s tests -v
```

실제 Claude Code 세션은 Windows 10에서만 실행했습니다(Claude Code 2.1.352, Python 3.14.6, Git 2.56.1, `claude -p --plugin-dir`). macOS와 Linux에서는 테스트는 통과하지만 plugin을 Claude Code에 불러와 보지는 않았습니다.

- 가짜 AWS 키가 든 파일을 스테이징한 상태. Claude가 `git commit -m "add config"`를 실행했고 다음 메시지를 받았습니다.

  ```
  commit-gate: commit blocked. Fix these, then commit again. Do not work around this check; if the user really intends this commit, they can run git commit themselves in a terminal.
  - config.py:2: looks like a real AWS access key
  ```

  `git log`에 새 커밋이 없었습니다.

- `git add util.py && git commit -m "add util"`이 차단되었습니다. 그 뒤 Claude가 `git add util.py`와 `git commit -m "add util"`을 따로 실행했고 커밋이 성공했습니다.

"확인" 규칙 두 가지의 확인창은 `-p` 모드에서 뜨지 않으므로, 자동 테스트로만 확인했고 대화형 세션에서는 확인하지 않았습니다.
