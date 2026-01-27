# Claude Code 自己学習テンプレート

Claude Codeがプロジェクト内で知見を蓄積し「育つ」仕組みを持つテンプレート。

## 特徴

- **自己学習**: `/remember` コマンドとHooksで知見を蓄積
- **TDD駆動**: テスト→実装→リファクタリングのサイクル
- **品質保証**: 静的検証→E2E検証のパイプライン
- **汎用性**: 言語・フレームワーク非依存

## セットアップ

1. このテンプレートをコピー
2. `CLAUDE.md` を編集（プロジェクト情報を入力）
3. 必要に応じて `.claude/rules/` にルールを追加

## 使い方

### 基本的な開発フロー

```
「○○を実装して」と依頼
        ↓
planner → implementer → verifier → e2e-tester
        ↓
/commit でコミット
```

### 知見の蓄積

```
/remember ○○というパターンがうまくいった
```

内容に応じて自動的に適切なファイルに記録:
- 失敗から学んだこと → `lessons-learned.md`
- 成功パターン → `patterns.md`
- 注意点 → `gotchas.md`

## ディレクトリ構成

```
.claude/
├── orchestrator.md      # オーケストレーター指示
├── agents/              # サブエージェント定義
├── skills/              # スキル（ワークフロー）
├── knowledge/           # 蓄積された知見
├── rules/               # コーディングルール
├── hooks/               # Hookスクリプト
└── settings.json        # Hooks設定
```

## サブエージェント

| エージェント | 役割 | ツール |
|------------|------|--------|
| explorer | コードベース探索 | Read, Glob, Grep |
| planner | 計画立案 + テスト設計 | Read, Glob, Grep |
| implementer | テスト→実装 | Read, Write, Edit, Bash |
| verifier | 静的検証 | Read, Bash |
| e2e-tester | E2E検証 | Read, Bash, playwright_* |

## スキル

- `/remember` - 知見を記録
- `/commit` - コミットワークフロー
- `/create-skill` - 新しいスキルを作成

## ライセンス

MIT
