"""PreToolUse-хук: забороняє Claude Code читати й змінювати файл .env.

Блокує Read/Edit/Write/MultiEdit/NotebookEdit/Grep з шляхом до .env і Bash-команди,
що згадують .env. Файли на кшталт .env.example не зачіпаються.
Вихід з кодом 2 скасовує виклик інструмента, а stderr бачить Claude.
"""

import json
import os
import re
import sys

# `.env` як окремий токен шляху: не частина `.env.example`, `my.env`, `.envrc` тощо.
ENV_IN_COMMAND = re.compile(r"(^|[^\w.-])\.env($|[^\w.-])")


def is_env_path(path: str) -> bool:
    return os.path.basename(path.rstrip("/")) == ".env"


def main() -> int:
    payload = json.load(sys.stdin)
    tool = payload.get("tool_name", "")
    tool_input = payload.get("tool_input") or {}

    if tool == "Bash":
        blocked = bool(ENV_IN_COMMAND.search(tool_input.get("command", "")))
    else:
        paths = [tool_input.get(k) for k in ("file_path", "notebook_path", "path")]
        blocked = any(isinstance(p, str) and is_env_path(p) for p in paths)

    if blocked:
        print(
            "Доступ до .env заборонено хуком проєкту (.claude/hooks/protect_env.py). "
            "Не читай і не змінюй цей файл; для довідки використовуй .env.example.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
