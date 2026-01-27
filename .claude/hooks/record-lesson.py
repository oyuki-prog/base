#!/usr/bin/env python3
"""
セッション終了時に教訓を記録する機会を提供するHook。
"""

import json
import sys
from datetime import datetime

def main():
    # 標準入力からHookデータを読み取る
    try:
        hook_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        # JSONでない場合はスキップ
        return

    # 終了メッセージを出力
    # （実際の記録はClaude Codeが行う）
    print(json.dumps({
        "continue": True,
        "message": "セッション終了。学んだことがあれば /remember で記録してください。"
    }))

if __name__ == "__main__":
    main()
