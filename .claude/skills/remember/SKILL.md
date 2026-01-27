---
name: remember
description: 知見を適切なファイルに記録する
---

# /remember スキル

ユーザーが「覚えて」と言った内容を適切なファイルに追記します。

## 入力

$ARGUMENTS

## 記録先の判断

内容を分析して、以下のいずれかに記録:

| 内容 | 記録先 |
|------|--------|
| 失敗から学んだこと | `.claude/knowledge/lessons-learned.md` |
| うまくいったパターン | `.claude/knowledge/patterns.md` |
| 注意点・落とし穴 | `.claude/knowledge/gotchas.md` |
| 新しいルール | `.claude/rules/` に新規ファイル |

## 記録形式

### lessons-learned.md

```markdown
## [日付] [タイトル]

**問題**: 何が起きたか
**原因**: なぜ起きたか
**対策**: どう防ぐか
```

### patterns.md

```markdown
## [パターン名]

**状況**: いつ使うか
**方法**: どうやるか
**例**: 具体例
```

### gotchas.md

```markdown
## [タイトル]

[注意点の説明]
```

## 実行

1. 内容を分析
2. 適切なファイルを選択
3. 形式に従って追記
4. 「記録しました: [ファイル名]」と報告
