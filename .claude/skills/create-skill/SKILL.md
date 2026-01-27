---
name: create-skill
description: 新しいスキルを作成する
---

# /create-skill スキル

新しいスキルを作成します。

## 使い方

```
/create-skill [スキル名] [説明]
```

## 実行内容

1. `.claude/skills/[スキル名]/SKILL.md` を作成
2. テンプレートに基づいて内容を生成
3. 必要に応じてサブファイルを作成

## テンプレート

@templates/basic.md を参照
