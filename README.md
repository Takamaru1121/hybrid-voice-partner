# 🎙 Hybrid Voice Partner AI（Docker＆クラウドDR対応・ハイブリッド音声対話AI基盤）

日常の対話や学習支援をハンズフリー音声で行う、長期記憶機能付きのパーソナルAIシステムです。
起動時の環境変数およびランタイム上の切り替えにより、**完全オフラインのローカル推論環境（Ollama / Qwen3 14B）** と **高速クラウドLLM環境（Google Gemini API / gemini-flash-lite-latest）** をコード変更なしで切り替えられるハイブリッド構成を採用しています。

## 💡 技術ハイライト（3行まとめ）

- **ハイブリッド推論＆資源制御**：ローカルLLM（`Qwen3 14B`）と `Gemini API` をランタイムで動的切替し、クラウド移行時はVRAMを即時解放。音声認識のホストAPI分離によりWSL2のDRAM消費を **5.6GB → 1.6GB（約71%削減）** に最適化。
- **クラウドDR（災害復旧）設計**：長期記憶（JSON）を Google Cloud Firestore（東京リージョン）へ非同期同期し、ローカルファイル欠損時は起動時に自動復元するフォールトトレランスを実装。
- **Infrastructure as Code (Terraform)**：Firestore DBおよび最小権限IAMサービスアカウント（`roles/datastore.user`）を HCL でコード化し、環境再現性を担保。

## 🏗 システムアーキテクチャ

```mermaid
flowchart LR
    User(["ユーザー音声入力"]) --> UI["Gradio UI / 音声検知"]
    subgraph Docker ["Docker コンテナ (WSL2 / Ubuntu)"]
        UI --> STT["音声認識 API連携 (ホスト分離 / フォールバック付)"]
        STT --> Router{"推論ルーティング & リソース制御"}
        Router -- "ローカルモード" --> Local["Ollama (Qwen3 14B)"]
        Router -- "クラウドモード (DRAM解放)" --> Cloud["Google Gemini API"]
        Local & Cloud --> Mem[("ローカル記憶ファイル")]
        Mem <--> Sync["非同期同期 & DR復元"]
    end
    Router -- "動的ゲートウェイ通信" --> TTS["VOICEVOX (Windows ホスト)"]
    TTS --> User
    subgraph GCP ["Google Cloud (Terraform管理)"]
        Sync <--> FS[("Firestore (東京リージョン)")]
    end
```

## 💻 検証環境・技術スタック
* **OS / 仮想環境**: Windows 11 / WSL2 (Ubuntu)
* **CPU**: AMD Ryzen 7 9800X3D
* **GPU / VRAM**: AMD Radeon RX 9070 XT（VRAM 16GB）※ローカルLLM（Qwen3 14B / オンデマンドVRAM自動解放）推論に使用
* **システムメモリ (DRAM)**: DDR5-32GB（`.wslconfig` によるWSL2メモリ上限制御を実施）
* **ミドルウェア / ランタイム**: Python / Ollama / Faster-Whisper / VOICEVOX Engine / Gradio

## 🛠️ インフラ・運用面で工夫した点（技術的課題と解決策）

### 1. ハードウェア制約下でのキャパシティプランニングと性能チューニング
限られたPCスペック（システムRAM＝DRAM と GPUメモリ＝VRAM のリソース配分）の中で、応答精度・レスポンス速度・システム安定性を両立させるため、実測値を基に段階的なチューニングを行いました。
* **推論精度とVRAM活用の攻め（`4B` → `14B` への引き上げ）**：初期は軽量な `4B` モデルで応答速度を優先しましたが、長期文脈の維持に課題が生じたため、空きVRAMを最大限に活用できる `qwen3:14b` へ引き上げ、対話の論理性と精度を確保しました。
- **音声認識（STT）の段階的最適化（暫定ダウングレード → ホストAPI分離）**：初期はコンテナ内で `medium` モデルを直接ロードしWSL2のDRAMが枯渇したため、暫定対応として `small`（`int8`）へダウングレードして安定化させました。その後、恒久対応としてWindowsホスト側へ高精度な `medium` モデルをFastAPIマイクロサービスとして切り出し（ホスト未起動時はコンテナ内 `small` へ自動フォールバック）、WSL2のDRAM大幅削減と高い認識精度・可用性の両立を達成しました。

### 2. オンデマンド・リソース管理と環境分離（Twelve-Factor App 準拠）
* APIキーなどの機密情報を `.env`（`.gitignore` 管理）へ分離し、起動スクリプト（`run.sh`）およびUI上のランタイム切替のみでローカル基盤とクラウド基盤を切り替えられる疎結合な設計としました。
* **動的プロセス制御によるメモリ解放**：重量級の `14B` モデルをローカル環境に保持しつつPC負荷を抑えるため、クラウドモード選択時には PowerShell 経由でローカル推論プロセス（`ollama`）を自動停止してDRAMを即座に解放し、ローカル復帰時に自動再起動するオンデマンド制御を実装しました。

### 3. 異種OS間（WSL2 ⇔ Windows）のネットワーク制御と可用性確保
* WSL2（Linux）からWindowsホスト上のエンジンへ通信する際、仮想ネットワークのIP変動に対応するため、ルーティングテーブルからデフォルトゲートウェイを動的に取得する仕組みを導入しました。
* 音声合成エンジンのポート競合（`50022` / `50021`）に対し、疎通確認（ヘルスチェック）によるポート自動フォールバックと、一意な一時ファイル名による排他制御を実装して連続リクエスト時の通信エラーを解消しました。

### 4. WMIを用いた安全なプロセス管理とセルフヒーリング（MTTR短縮）
* 音声の割り込み停止機能では、`Get-CimInstance Win32_Process` でコマンドライン引数を検査し、音声再生プロセス（`SoundPlayer`）のみをピンポイントで特定・停止する安全なプロセス制御を実装しました。
* 推論・音声エンジンのハング時には、既存プロセスのクリーンアップと再起動を自動実行する復旧スクリプト（`run.sh` およびUI上の復旧トリガー）により、障害発生から数秒での自動復旧を実現しました。

### 5. 非同期処理によるレイテンシ最適化とストレージ保全
* 会話履歴からの長期記憶抽出（JSON更新）をバックグラウンドスレッド（非同期処理）へ分離し、ユーザーへの応答速度への影響をゼロに抑えました。
* 対話ごとに生成される音声バイナリ（`.wav`）によるディスク圧迫を防ぐため、再生中の最新ファイルのみを保護して古いファイルを自動パージするローテーション処理を実装しました。

### 6. Dockerコンテナ化とGoogle Cloud FirestoreによるクラウドDR（災害復旧）設計

- **コンテナのステートレス化と再現性確保（Docker / Docker Compose）**：`python:3.11-slim` ベースで環境をコンテナ化し、ローカルの記憶ファイル（`partner_memory.json`）や認証キー（`gcp-credentials.json`）を外部ボリュームマウント（認証キーは読み取り専用 `:ro`）へ分離することで、コンテナ再作成時もデータが失われない設計としました。
- **マネージドNoSQL（Firestore）への非同期バックアップと自動復元**：ローカルでの会話更新と並行し、バックグラウンドスレッドで Google Cloud Firestore（東京リージョン `asia-northeast1`）へ記憶データを非同期同期します。起動時にローカルファイルが欠損している場合はクラウドから自動復元（DR対策）し、オフライン時やクラウド障害時はローカルのみで動作継続するフォールトトレランスを備えています。
- **最小権限の原則（IAM）に基づくセキュリティ設計**：クラウド連携には専用サービスアカウントを作成し、対象データの読み書きのみを許可する `roles/datastore.user`（Cloud Datastore ユーザー）のみを付与しました。

### 7. Infrastructure as Code (Terraform) によるクラウド環境構築のコード化

- **宣言的なインフラ管理と再現性の確保**：Google Cloud 上のインフラリソース（Cloud Firestore API の有効化、Nativeモードの Firestore データベース作成、および `roles/datastore.user` のみを付与した最小権限サービスアカウント）は、`terraform/` ディレクトリ配下の HCL コードによって定義しています。
- **ステートファイルと秘匿情報の適切な除外管理**：手動構築による設定ドリフト（環境差異）を防ぐとともに、`.gitignore` にて `*.tfstate` や `*.tfvars` を管理対象外とすることで、IaC運用におけるセキュリティベストプラクティスを適用しています。

## 📄 アーキテクチャ設計・技術検証レポート

本システムと全二重版（[duplex-ego-partner](https://github.com)）のアーキテクチャ比較・キャパシティプランニング・実測データをまとめた検証レポート（自主研究まとめ）を公開しています。

* **タイトル**：コンシューマー向けGPU環境におけるハイブリッド型および全二重型音声対話AI基盤の設計とキャパシティプランニング
* **主な内容**：動的ルーティングとクラウドDR（システム1）、WebSocket即応バージインと自律的自我エンジン（システム2）、単一GPU実測比較と次期マルチGPU拡張構想

👉 **[技術検証レポートPDFを読む](./docs/2026_autonomous_graduation_thesis.pdf)**

## 🐳 起動・デプロイ方法

### Dockerでの起動（推奨）

```bash
# 1. .env と gcp-credentials.json を配置（.env.example を参照）
# 2. コンテナのビルドとバックグラウンド起動
docker compose up -d --build
```

### ローカル直接実行（開発・デバッグ用）
```bash
# 1. 依存パッケージのインストール
pip install -r requirements.txt

# 2. ローカルモードで起動（Ollama + VOICEVOX）
./run.sh local

# 3. クラウドモードで起動（.env に GEMINI_API_KEY を設定後）
./run.sh cloud
```

---

## 🚧 次期拡張設計（v4 Architecture Specification）
単一GPU（16GB VRAM / ROCm）制約下での業務利用・機密コード解析を見据えた拡張設計を策定しました。

- **データ機密度別クラウド/ローカル境界**：非機密な音声対話は Gemini API（DR時のみ `Qwen3:14B`）、機密コード・エラーログ解析（`coding` モード）は外部送信を遮断して完全ローカル閉域の `Qwen4-35B-A3B` で推論。
- **排他コンテナホットスワップ ＆ サイレント解析UI**：Docker SDK による推論コンテナの排他制御（VRAM解放）と、TTSバイパス・CLS防止固定枠UI（Markdown + ワンクリックCopy）を採用。
- **Human-in-the-Loop（提案特化）**：自動実行による破壊的変更を防ぐため、AIは原因解析と修正コードの提示（Read-Only）までに限定。

📄 **詳細仕様設計書**：[docs/architecture-spec-v4.md](docs/architecture-spec-v4.md)
