# 🎙 Hybrid Voice Partner AI（Docker＆クラウドDR対応・ハイブリッド音声対話AI基盤）

日常の対話や学習支援をハンズフリー音声で行う、長期記憶機能付きのパーソナルAIシステムです。
ローカル推論とクラウドLLMの切り替え構成に加え、Dockerコンテナ化およびGoogle Cloud Firestoreによる非同期バックアップ・災害復旧（DR）を実装しています。

## 🏗 システムアーキテクチャ

システム概要やハードウェアスペック、インフラ面での工夫（1〜6）を含む完全版のコードおよびファイル構成は、リポジトリ上の `README.md` をご確認ください。

## 🐳 Dockerでの起動方法（推奨）

```bash
# 1. .env と gcp-credentials.json を配置（.env.example を参照）
# 2. コンテナのビルドとバックグラウンド起動
docker compose up -d --build
```

## 🚀 セットアップ・起動方法（ローカル直接実行）

```bash
# 1. 依存パッケージのインストール
pip install -r requirements.txt

# 2. ローカルモードで起動
./run.sh local

# 3. クラウドモードで起動
./run.sh cloud
```
