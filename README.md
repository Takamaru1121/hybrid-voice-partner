# 🎙 Hybrid Voice Partner AI（Docker＆クラウドDR対応・ハイブリッド音声対話AI基盤）

日常の対話や学習支援をハンズフリー音声で行う、長期記憶機能付きのパーソナルAIシステムです。Dockerコンテナ化および Google Cloud Firestore による非同期バックアップ・災害復旧（DR）を実装しています。


### 6. Dockerコンテナ化とGoogle Cloud FirestoreによるクラウドDR（災害復旧）設計

- **コンテナのステートレス化と再現性確保（Docker / Docker Compose）**：`python:3.11-slim` ベースで環境をコンテナ化し、ローカルの記憶ファイル（`partner_memory.json`）や認証キー（`gcp-credentials.json`）を外部ボリュームマウント（認証キーは読み取り専用 `:ro`）へ分離することで、コンテナ再作成時もデータが失われない設計としました。
- **マネージドNoSQL（Firestore）への非同期バックアップと自動復元**：ローカルでの会話更新と並行し、バックグラウンドスレッドで Google Cloud Firestore（東京リージョン `asia-northeast1`）へ記憶データを非同期同期します。起動時にローカルファイルが欠損している場合はクラウドから自動復元（DR対策）し、オフライン時やクラウド障害時はローカルのみで動作継続するフォールトトレランスを備えています。
- **最小権限の原則（IAM）に基づくセキュリティ設計**：クラウド連携には専用サービスアカウントを作成し、対象データの読み書きのみを許可する `roles/datastore.user`（Cloud Datastore ユーザー）のみを付与しました。

## 🐳 Dockerでの起動方法

```bash
# 1. 環境変数ファイル(.env)とGCPサービスアカウントキー(gcp-credentials.json)を配置
# 2. コンテナのビルドとバックグラウンド起動
docker compose up -d --build
```
