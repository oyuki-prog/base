# 株自動売買システム (trader)

米国株の日足自動売買システム（バックテスト → ペーパートレード → 実弾）。

## 環境

- **言語/フレームワーク**: Python 3.11+（pandas, numpy, alpaca-py, python-dotenv）
- **パッケージマネージャ**: pip + pyproject.toml（`pip install -e '.[dev]'`）
- **テストコマンド**: `pytest`
- **ビルドコマンド**: なし（`pip install -e '.[dev]'` で開発インストール）
- **実行**: `python -m trader ...`（または `trader ...`）

## プロジェクト固有ルール

<!-- Claudeが推測できない、このプロジェクト特有の決まりのみ記載 -->

- デフォルトは必ずペーパー。実弾は `ALPACA_PAPER=false` かつ `--live` の両方が揃った時だけ。
- シグナルは当日終値で確定し翌日始値で約定する前提。ルックアヘッドバイアス厳禁（`tests/test_strategy.py` で検証）。
- APIキーはコード・ログに出さない（`.env` から読む）。
- テストはネットワーク不要（合成データ）。alpaca-py の import は使用箇所の関数内に遅延させる。
- コメント・README・CLIメッセージは日本語。

## 自動読み込み

@.claude/orchestrator.md
@.claude/knowledge/lessons-learned.md
@.claude/knowledge/gotchas.md
