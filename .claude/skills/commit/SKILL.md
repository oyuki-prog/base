---
name: commit
description: 変更をコミットする
---

# /commit スキル

現在の変更をコミットします。

## 実行フロー

1. `git status` で変更を確認
2. `git diff` で差分を確認
3. 変更内容を分析
4. コミットメッセージを生成
5. ファイルをステージング
6. コミット実行

## コミットメッセージ形式

```
<type>: <subject>

<body>

Co-Authored-By: Claude <noreply@anthropic.com>
```

### type

- feat: 新機能
- fix: バグ修正
- refactor: リファクタリング
- docs: ドキュメント
- test: テスト
- chore: その他

## 注意事項

- `.env` など機密ファイルはコミットしない
- 大きな変更は分割を提案
- push は明示的に指示されない限り行わない
