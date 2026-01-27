#!/usr/bin/env python3
"""
機密ファイルへの書き込みをブロックするHook。
PreToolUse (Write) で実行される。
"""

import json
import sys
import re
from pathlib import Path


# ブロックするファイルパターン
BLOCKED_PATTERNS = [
    r"\.env$",           # .env
    r"\.env\..+$",       # .env.local, .env.production など
    r"credentials\.json$",
    r"secrets\..+$",     # secrets.yaml, secrets.json など
    r".*\.pem$",         # *.pem
    r".*\.key$",         # *.key
]


def is_sensitive_file(file_path: str) -> bool:
    """ファイルパスが機密ファイルパターンに一致するか判定"""
    filename = Path(file_path).name

    for pattern in BLOCKED_PATTERNS:
        if re.match(pattern, filename, re.IGNORECASE):
            return True

    return False


def main():
    # 標準入力からHookデータを読み取る
    try:
        hook_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        # JSONでない場合は許可
        sys.exit(0)

    # tool_input から file_path を取得
    tool_input = hook_data.get("tool_input", {})
    file_path = tool_input.get("file_path", "")

    if not file_path:
        # file_path がない場合は許可
        sys.exit(0)

    if is_sensitive_file(file_path):
        # 機密ファイルへの書き込みをブロック
        print(json.dumps({
            "decision": "block",
            "reason": f"機密ファイル '{Path(file_path).name}' への書き込みはブロックされました。"
        }))
        sys.exit(2)

    # 通常ファイルは許可
    sys.exit(0)


if __name__ == "__main__":
    main()
