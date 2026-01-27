---
name: create-pr
description: PRを作成する
---

# /create-pr スキル

プルリクエストを作成するスキル。

## 実行手順

1. **変更の確認**
   - `git status` で未追跡ファイルを確認
   - `git diff` でステージ済み・未ステージの変更を確認
   - `git log` で現在のブランチのコミット履歴を確認
   - `git diff [base-branch]...HEAD` でベースブランチからの全変更を確認

2. **ブランチの確認**
   - リモートブランチが設定されているか確認
   - 必要に応じて push

3. **PR作成**
   - タイトル: 70文字以内、変更内容を端的に表現
   - 本文: 以下のフォーマットを使用

```bash
gh pr create --title "PRタイトル" --body "$(cat <<'EOF'
## Summary
- 変更点1
- 変更点2

## Test plan
- [ ] テスト項目1
- [ ] テスト項目2

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```

## 注意事項

- PRタイトルは70文字以内に収める
- 本文には変更の「なぜ」を含める
- テストプランには検証項目を具体的に記載
- 機密情報が含まれていないか確認

## 出力

PR作成後、以下を報告:
- PR URL
- PRタイトル
- 含まれるコミット数
