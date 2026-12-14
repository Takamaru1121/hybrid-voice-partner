# システム仕様設計書：データ機密度別クラウド/ローカル境界 ＆ 動的ホットスワップ型 AI基盤（v4）

- **対象プロジェクト**：`hybrid-voice-partner` 拡張設計（v4 完全版）
- **ターゲット環境**：単一GPU（VRAM 16GB / RX 9070 XT・ROCm）＋ Google Cloud

## 1. 背景と設計目的
既存の `hybrid-voice-partner`（Gemini API ＋ ローカルLLM ＋ Firestore DR）の土台を活かしながら、単一GPU（VRAM 16GB / RX 9070 XT・ROCm環境）の制約下で、**「日常の低遅延音声対話・最新知識の活用」**と**「業務の機密コードや本番エラーログを外部クラウドへ一切送信せずに解析・壁打ちできるサイレント開発支援」**を1つの統合基盤で両立させるアーキテクチャを定義する。

### 設計上のコア原則
1. **データ機密度に応じたクラウド/ローカル境界（Data Governance）**：非機密な日常会話・最新検索はクラウドの **Gemini API** を活用してローカルGPUを温存し、外部送信厳禁の業務コード・エラーログ解析（`coding` モード）時は**外部通信をシステムレベルで遮断して完全ローカル閉域で推論**する。
2. **エンドポイント抽象化と排他ホットスワップ**：ローカル推論エンジン（Ollama / `llama-server`）を OpenAI 互換 API（`/v1/chat/completions`）で統一し、Docker Engine API 経由で未使用コンテナを停止して VRAM を完全解放する。
3. **人間工学（UX）と計算資源の最適配分**：コーディング解析時は音声合成（TTS）を完全にバイパス（サイレント化）し、人間の集中力維持と GPU リソースの推論全振りを実現する。
4. **Human-in-the-Loop（提案特化・自動実行の排除）**：AI の誤推論による破壊的変更（Blast Radius）を防ぐため、自動実行サンドボックスは設けず、**「原因解析と修正コードの提案（Read-Only）」までを AI が担い、最終レビューと実行は人間が行う**境界線を徹底する。

## 2. システムアーキテクチャ構成図（v4 完全版）

```mermaid
graph TD
    User[ユーザー / Web UI<br>CLS防止・固定枠UI + ワンクリックCopy] -->|入力 / モード切替| App[1. voice-app<br>UI + データ境界ルーター / FastAPI + Docker SDK]

    subgraph CloudZone ["クラウド・ハイブリッド領域 (非機密対話)"]
        Gemini[Google Gemini API + Firestore DR<br>Voice通常時：最新知識・GPU消費0MB]
    end

    subgraph LocalZone ["完全ローカル閉域ゾーン (16GB VRAM 排他制御)"]
        Ollama[2. ollama-qwen3<br>Qwen3:14B Dense / 思考OFF<br>API障害時ローカル音声DR]
        Llama[3. llama-qwen4<br>Qwen4-35B-A3B MoE / 思考ON<br>Coding専用：外部送信ゼロ・高速解析]
    end

    TTS[VOICEVOX Engine<br>Voice時のみ発話 / Coding時は停止]

    App -->|Voice通常時: 非機密対話| Gemini
    App -.->|Voice障害時: 自動DR起動| Ollama
    App -->|Coding時: 外部遮断・閉域推論| Llama
    App -->|Voice時のみ発話| TTS
    Llama -->|Markdown提案のみ（Read-Only）| Review[人間がレビュー・Copyして実行]
```

## 3. 動作モードとデータ境界・リソース仕様（SLI / SLO）

| 設計項目 | 🎙️ 音声対話モード (`mode: "voice"`) | 💻 サイレント・コード解析モード (`mode: "coding"`) |
| :--- | :--- | :--- |
| **扱うデータの機密度** | **非機密データ**（日常会話、一般的な技術調査、最新情報の壁打ち） | **機密・業務データ**（社外秘ソースコード、本番エラーログ、構成ファイル） |
| **推論バックエンド構成** | **プライマリ**：Google Gemini API（クラウド）<br>**DR予備**：`Qwen3:14B`（`ollama-qwen3`） | **完全ローカル閉域**：`Qwen4-35B-A3B-ja-clean`（`llama-qwen4`）<br>※外部API（Gemini）への通信はシステム側で遮断 |
| **推論設定（Reasoning）** | 思考モード OFF（初回応答時間 TTFT 最優先） | 思考モード ON（スタックトレース・設計推論精度を優先） |
| **音声合成（TTS / VOICEVOX）** | **有効（ON）**：句読点単位のストリーミング発話 | **無効（OFF / バイパス）**：完全無音・集中力維持・VRAM 節約 |
| **VRAM 予算配分（16GB枠）** | Gemini稼働時は **VRAM 0MB（省電力・静音）**<br>DR発動時のみ `Qwen3:14B`（約 10GB）＋ TTS（約 3GB） | `Qwen4-35B-A3B`（約 12.1GB）＋ Q8 KV キャッシュ（約 2GB）＝ **計 14.1GB 以内**（`ollama-qwen3` は停止=0MB） |

## 4. サブシステム詳細設計

### 4.1 機密度別ルーティング ＆ 動的ホットスワップ制御
* **クラウド／ローカル境界の強制**：`voice` モード時は Gemini API を優先利用してローカル GPU を温存し、API レート制限やネットワーク断が発生した際のみ `ollama-qwen3` を自動起動して災害復旧（DR）を行う。一方、`coding` モード選択時は **Gemini API へのフォールバックを禁止**し、必ずローカル閉域の `llama-qwen4` のみへルーティングする。
* **Docker SDK による排他制御**：`voice-app` に `/var/run/docker.sock` をマウントし、`ollama-qwen3` と `llama-qwen4` が同時に起動して 16GB VRAM で OOM を起こす事態を排他停止（`stop(timeout=5)`）で確実に防止する。

### 4.2 `llama-server`（ROCm / RDNA 4）最適化パラメータ仕様
* `HSA_OVERRIDE_GFX_VERSION=12.0.1`：RDNA 4 アーキテクチャの ROCm 認識を固定。
* `--n-gpu-layers 99`：計算用エキスパート重みをすべて VRAM にオフロード。
* `--flash-attn on` ＋ `--cache-type-k q8_0 --cache-type-v q8_0`：KV キャッシュのメモリフットプリントを半減し、16GB 枠内での長文コンテキスト（16k〜32k）を確保。
* `--no-mmap`：PLE（n-gram 埋め込みテーブル）の SSD/RAM 階層化アクセス時のページフォルト I/O 遅延を防止。

### 4.3 フロントエンド UI 仕様（CLS 防止・レイアウト固定設計）
* **固定枠の先行確保**：リクエスト送信と同時に高さ・余白が確定したカードコンテナ（`.msg-card`）を DOM に挿入し、`scrollbar-gutter: stable` および `overflow-anchor: none` により縦横のスクロール揺れを遮断する。
* **二段階レンダリングパイプライン**：生成中（SSE ストリーミング中）は枠内の `<pre>` 要素へ `textContent` の追記のみを行い、生成完了時（`[DONE]` 受信後）に 1 回だけ `marked.parse()` による Markdown 変換とコードブロック右上のワンクリック `Copy` ボタン付与を実行する。

### 4.4 セキュリティ・ガバナンス方針（Human-in-the-Loop 提案特化設計）
* **自動実行の排除（Blast Radius の局所化）**：AI によるコード自動実行・ファイル書き換え機能（サンドボックス実行環境）はあえて実装せず、**「原因解析と修正コードの提案（Read-Only）」**までに役割を限定する。最終的なコードレビューおよび適用・実行は必ず人間が行うことで、誤推論によるシステム破壊事故を防止する。
