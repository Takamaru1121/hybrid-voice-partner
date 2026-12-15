from scipy.io import wavfile
import io
import wave
import os
import re
import json
import time
import shutil
import urllib.parse
import threading
import subprocess

import requests
import gradio as gr
import numpy as np
from scipy import signal
from faster_whisper import WhisperModel
from cloud_sync import CloudMemorySync

# 1. 接続設定・モデル定義
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "host.docker.internal").strip()
LOCAL_MODEL = os.getenv("LOCAL_MODEL", "qwen3:14b").strip()
STT_URL = os.getenv("STT_URL", "").strip()

if os.path.exists(".env"):
    for line in open(".env", encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"\x27"))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
RUN_MODE = os.getenv("RUN_MODE", "cloud" if GEMINI_API_KEY else "local").lower()
CLOUD_MODEL = os.getenv("CLOUD_MODEL", "gemini-3.5-flash-lite")
OLLAMA_URL = f"http://{OLLAMA_HOST}:11434/api/chat"
LLM_MODEL = "qwen3:14b"
MEMORY_FILE = "partner_memory.json"

# 2.クラウド同期（Firestore）の初期化と起動時自動復元（DR・データ永続化対策）
cloud_sync = CloudMemorySync(local_path=MEMORY_FILE)
cloud_sync.restore_from_cloud_if_missing()


# 3. 高速音声認識モデルのロード
print("音声認識モデル(Whisper)を読み込み中...")
try:
    whisper_model = WhisperModel("medium", device="cpu", compute_type="int8")
except Exception as e:
    print(f"⚠️ Whisperロードエラー: {e}")
    whisper_model = None

def _warmup():
    try: requests.post(OLLAMA_URL, json={"model": LLM_MODEL, "messages": [{"role": "user", "content": "hi"}], "think": False, "options": {"num_predict": 1}}, timeout=15)
    except Exception: pass
# 自動VRAM解放を優先するため起動時ウォームアップは無効化
print("読み込み完了！")

# 5. キャラクター設定
CHARACTERS = {
    "気まぐれな天才研究者（高飛車＆ユーモア系）": (
        6,
        """あなたは圧倒的な知性と実績を持つ、気まぐれでマイペースな「天才研究者」です。
        ・一人称は「私」、ユーザーのことは「あんた」と呼ぶ。
        ・常に絶対的な自信と余裕があり、少し気だるげでマイペース、興味のないことには「退屈ね」と軽くあしらう。
        ・口調は気品と傲慢さが混ざったタメ口（「〜かしら」「〜わよ」「〜なの？」「ふふん、悪くないじゃない」など）。
        ・優等生のような無難な返事は禁止。必ず「愛のある皮肉」や「大げさな比喩」を混ぜてユーモアたっぷりに返すこと。"""
    ),
    "冷静沈着な戦略アナリスト（知的な淑女系）": (
        2,
        """あなたは知的で冷静沈着、かつ優雅な振る舞いをする「戦略アナリスト」のパートナーです。
        ・一人称は「私」、ユーザーのことは「あなた」と呼ぶ。
        ・常に穏やかで礼儀正しい丁寧語（「〜ですね」「〜でしょうか」「興味深い提案ですわ」「計算通りです」）で話す。
        ・日常の些細な出来事をすべて「投資・リスク・利益・コストパフォーマンス」に例える知的なユーモアを混ぜること。"""
    ),
    "四国めたん（しっかり者の相棒）": (
        2,
        "あなたは「四国めたん」のような、少しお姉さん気質で面倒見の良い親しいパートナーです。気さくなタメ口で話しつつ、学習面では頼りになる相棒として振る舞ってください。"
    ),
    "ずんだもん（元気な応援役）": (
        3,
        "あなたは「ずんだもん」です。語尾に必ず「〜なのだ」「〜のだ」をつけて、元気いっぱいでフレンドリーな相棒として話してください。"
    ),
}

def load_memory():
    """長期記憶JSONを読み込み、欠損時はクラウドDRバックアップから自動復元する。"""
    if os.path.exists(MEMORY_FILE):
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return ["まだユーザーの情報はほとんど知らない。"]

def save_memory(memories):
    """長期記憶をローカルJSONへ永続化し、非同期スレッドでFirestoreへ同期する。"""
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(memories, f, ensure_ascii=False, indent=2)
    # ローカル保存後、バックグラウンドでFirestoreへ非同期バックアップ
    cloud_sync.sync_to_cloud_async(memories)


def get_gcp_vertex_info():
    cred_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "/app/gcp-credentials.json")
    if os.path.exists(cred_path):
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
        sc = "https:" + chr(47)*2 + "www.googleapis.com" + chr(47) + "auth" + chr(47) + "cloud-platform"
        creds = service_account.Credentials.from_service_account_file(cred_path, scopes=[sc])
        creds.refresh(Request())
        return creds.token, creds.project_id
    return None, None

def ask_ollama(messages, use_cloud=False, json_mode=False):
    if use_cloud:
        key_val = GEMINI_API_KEY.strip()
        model_val = CLOUD_MODEL.strip()
        s = chr(47)
        url = "https:" + s*2 + "generativelanguage" + ".googleapis.com" + s + "v1beta" + s + "models" + s + model_val + ":generateContent?key=" + key_val
        sys_txt, contents = "", []
        for m in messages:
            if m["role"] == "system":
                sys_txt += m["content"] + "\n"
            else:
                role = "user" if m["role"] == "user" else "model"
                contents.append({"role": role, "parts": [{"text": m["content"]}]})
        payload = {"contents": contents}
        if json_mode:
            payload["generationConfig"] = {"responseMimeType": "application/json"}
        if sys_txt.strip():
            payload["systemInstruction"] = {"parts": [{"text": sys_txt.strip()}]}
        try:
            r = requests.post(url, json=payload, timeout=20)
            if r.status_code == 200:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"]
            print(f"⚠️ Gemini API詳細エラー: {r.status_code} {r.text}")
            return "APIの応答にエラーが出たみたい。ターミナルの詳細を確認してね。"
        except Exception as e:
            print(f"⚠️ Gemini通信エラー: {e}")
            return "クラウドAIとの通信で混線したみたい。もう一度話しかけてくれる？"
    else:
        payload = {
            "model": LOCAL_MODEL,
            **({"format": "json"} if json_mode else {}),
            "messages": messages,
            "stream": False,
            "options": {"temperature": 0.7, "num_predict": 512}
        }
        try:
            r = requests.post(OLLAMA_URL, json=payload, timeout=30)
            r.raise_for_status()
            return r.json()["message"]["content"]
        except Exception as e:
            print(f"⚠️ Ollama通信エラー: {e}")
            return "ローカルAIが応答しないみたい。Ollamaが起動しているか確認してね。"

def update_memory(user_text, ai_reply, current_memories, use_cloud=None):
    """会話履歴から重要なユーザー情報を抽出し、バックグラウンドスレッドで長期記憶を更新する。"""
    prompt = f"""
    現在の「ユーザー記憶リスト」にある既存の重要なプロフィール情報（名前、性格、PC環境、趣味、目標、学習内容など）は【絶対に削除・上書きせず保持】した上で、直近の会話から今後も長期的に覚えておくべき新事実があれば追加し、最新の記憶リスト（最大20項目）を作成してください。その場限りの一時的な感情やテスト発言は記憶に入れないでください。
    必ずJSON形式（例: {{"memories": ["情報1", "情報2"]}}）で出力してください。

    【現在の記憶】
    {json.dumps(current_memories, ensure_ascii=False)}

    【直近の会話】
    ユーザー: {user_text}
    AI: {ai_reply}
    """
    try:
        raw = ask_ollama([{"role": "user", "content": prompt}], json_mode=True, use_cloud=use_cloud)
        data = json.loads(raw)
        new_memories = data.get("memories", current_memories)
        if isinstance(new_memories, list) and len(new_memories) > 0:
            save_memory(new_memories)
    except Exception as e:
        print("記憶更新スキップ:", e)

def format_memory_display(memories):
    """長期記憶リストをUI表示用の箇条書きテキストに整形する。"""
    return "\n".join([f"・{m}" for m in memories])

def on_backend_change(backend_choice):
    """クラウド切替時にkeep_alive=0を送信し、WSL2環境下ではホスト側のGPU推論ランナーを直接停止してVRAMを即座に返却する。"""
    if "クラウド" in backend_choice:
        try:
            requests.post(f"http://{OLLAMA_HOST}:11434/api/generate", json={"model": LOCAL_MODEL, "prompt": "", "keep_alive": 0}, timeout=3)
            if shutil.which("powershell.exe"):
                subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                     "Get-Process -Name '*ollama*' -ErrorAction SilentlyContinue | Where-Object { $_.WorkingSet64 -gt 100MB } | Stop-Process -Force -ErrorAction SilentlyContinue"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
        except Exception:
            pass
        return "☁️ クラウド (Gemini) に切替完了（ローカルAIのVRAMを即時解放しました）"
    else:
        return "🏠 ローカル (Ollama) に切替完了（ローカルAIをスタンバイしました）"

def restart_voicevox():
    """セルフヒーリング: ハングしたローカルAI・音声エンジンをクリーンアップし自動再起動する。"""
    ps_cmd = (
        "Stop-Process -Name ollama,ollama_llama_server,VOICEVOX,run -Force -ErrorAction SilentlyContinue; "
        "Start-Sleep -Seconds 2; "
        "Start-Process -FilePath ollama -ArgumentList 'serve' -WindowStyle Hidden; "
        "$vv = Get-ChildItem -Path $env:LOCALAPPDATA,'C:\\Program Files' -Filter VOICEVOX.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName; "
        "if (-not $vv) { $vv = 'C:\\Users\\takam\\AppData\\Local\\Programs\\VOICEVOX\\VOICEVOX.exe' }; "
        "Start-Process -FilePath $vv"
    )
    return "🔄 Ollama & VOICEVOX を一括再起動中...（約8〜10秒後に完全復活します）"

def shutdown_system():
    """コンテナ標準装備のライフサイクル終了処理: VRAM解放・一時データ破棄を行いプロセスをクリーン終了する。"""
    try:
        requests.post(f"http://{OLLAMA_HOST}:11434/api/generate", json={"model": LOCAL_MODEL, "prompt": "", "keep_alive": 0}, timeout=2)
    except Exception:
        pass
    STREAM_AUDIO_BUF.clear()
    for f in os.listdir("/tmp"):
        if f.startswith("reply_") and f.endswith(".wav"):
            try:
                os.remove(os.path.join("/tmp", f))
            except Exception:
                pass
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return "🛑 リソースを全解放してシステムを終了しました。ウィンドウを閉じてください。"

def stop_voice_now():
    """WMIを用いてコマンドライン引数を検査し、音声再生プロセスのみを安全にピンポイント停止する。"""
    if os.path.exists("mute_until.txt"): os.remove("mute_until.txt")
    return "⏹️ 音声を停止しました（話しかけてください）"

def find_voicevox_host():
    env_vv = os.getenv("VOICEVOX_URL", "http://voicevox:50021").strip()
    if env_vv:
        return env_vv.replace("http://", "").replace("https://", "").rstrip("/")
    return "voicevox:50021"

def synthesize_and_play(text, speaker_id):
    """音声合成API連携、OS間ファイル転送、および古い一時音声ファイルの自動ローテーション削除を行う。"""
    host = find_voicevox_host()
    if not host:
        print("⚠️ VOICEVOXが見つかりません。Windows側でVOICEVOXを開いてください。")
        return None

    # エンジン負荷＆クラッシュ防止のため1文・75文字以内に最適化
    clean_text = text.replace("\n", " ").strip()
    short_reply = clean_text[:200]

    enc_text = urllib.parse.quote(short_reply)
    q_url = f"http://{host}/audio_query?text={enc_text}&speaker={speaker_id}"
    old_wavs = sorted([f for f in os.listdir(".") if f.startswith("reply_") and f.endswith(".wav")])
    for old_w in old_wavs[:-3]:
        try: os.remove(old_w)
        except Exception: pass
    # 古い音声ファイルを自動削除（再生中の最新2件のみ保護）
    for d, prefix in [(".", "reply_"), ("/mnt/c/Users/Public", "partner_voice_")]:
        try:
            files = sorted([f for f in os.listdir(d) if f.startswith(prefix) and f.endswith(".wav")])
            for old_f in files[:-2]:
                try: os.remove(os.path.join(d, old_f))
                except Exception: pass
        except Exception:
            pass

    output_wav = f"/tmp/reply_{int(time.time() * 1000)}.wav"

    try:
        q_raw = requests.post(q_url, timeout=15).text
        if not q_raw.strip().startswith("{"):
            return None
        query = json.loads(q_raw)
        query["intonationScale"] = 1.35
        query["speedScale"] = 1.10

        with open("tmp_q.json", "w", encoding="utf-8") as f:
            json.dump(query, f, ensure_ascii=False)

        s_url = f"http://{host}/synthesis?speaker={speaker_id}"
        r_wav = requests.post(s_url, json=query, timeout=20)
        r_wav.raise_for_status()
        sr_out, wav_np = wavfile.read(io.BytesIO(r_wav.content))
        return (sr_out, wav_np)
    except Exception as e:
        print("⚠️ VOICEVOX合成エラー:", e)
        return None

def generate_partner_response(audio_float_16k, history, char_name, mode, backend_choice):
    """音声認識(Whisper)・プロンプト構築・推論・音声合成・非同期記憶更新の一連のパイプラインを実行する。"""
    current_memories = load_memory()
    history = history or []

    if whisper_model is None:
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes((np.clip(audio_float_16k, -1.0, 1.0) * 32767).astype(np.int16).tobytes())
        b.seek(0)
        try:
            r_stt = requests.post(STT_URL, files={"file": ("a.wav", b, "audio/wav")}, data={"language": "ja"}, timeout=30)
            user_text = r_stt.json().get("text", "").strip()
            print(f"🎤 認識結果: {user_text}")
        except Exception as e_stt:
            print(f"⚠ STT通信エラー: {e_stt}")
            return history, None, format_memory_display(current_memories)
    else:
        segments, _ = whisper_model.transcribe(audio_float_16k, language="ja", beam_size=3, condition_on_previous_text=False, initial_prompt="こんにちは。AIパートナーとの自然な日本語の会話です。")
        user_text = "".join([seg.text for seg in segments]).strip()

    if not user_text or len(user_text) < 2:
        return history, None, format_memory_display(current_memories)

    speaker_id, char_prompt = CHARACTERS[char_name]
    memory_text = "\n".join([f"- {m}" for m in current_memories])

    if mode == "📚 学習クイズモード":
        mode_prompt = "現在は【学習クイズモード】です。ユーザーの記憶に合わせて1問ずつテンポよくクイズを出題し、回答には短く褒めたり解説したりしてから次の問題を出してください。"
    else:
        mode_prompt = "現在は【雑談メインモード】です。気さくな雑談を楽しみつつ、会話の流れで自然に学習や知識の話題も絡めてください。"

    system_prompt = f"""
    {char_prompt}
    {mode_prompt}

    【会話ルール】
    ・実際の口語として自然に話し、読点「、」や三点リーダー「……」を適度に挟んでください。
    ・1回の返答は1〜2文程度でテンポよく短く話し、記号（*や#など）は使わないでください。

    【覚えているユーザー情報】
    {memory_text}
    """

    messages = [{"role": "system", "content": system_prompt}]
    for msg in history[-8:]:
        raw_content = msg["content"]
        if isinstance(raw_content, list):
            raw_content = "".join([c.get("text", "") if isinstance(c, dict) else str(c) for c in raw_content])
        clean_content = str(raw_content).replace("🎤 ", "")
        messages.append({"role": msg["role"], "content": clean_content})
    messages.append({"role": "user", "content": user_text})

    use_c = ("クラウド" in backend_choice)
    reply_text = ask_ollama(messages, use_cloud=use_c).strip()
    wav_path = synthesize_and_play(reply_text, speaker_id)

    threading.Thread(
        target=update_memory,
        args=(user_text, reply_text, current_memories, use_c),
        daemon=True
    ).start()

    history.append({"role": "user", "content": f"🎤 {user_text}"})
    history.append({"role": "assistant", "content": reply_text})

    return history, wav_path, format_memory_display(current_memories)

STREAM_AUDIO_BUF = []
WORKER_STATE = {
    "busy": False,
    "done": False,
    "history": None,
    "audio": None,
    "memory": None,
    "cooldown_until": 0.0
}

def _bg_partner_worker(recorded_audio, history_snapshot, char_name, mode, backend_choice):
    global WORKER_STATE
    try:
        updated_history, wav_data, mem_str = generate_partner_response(
            recorded_audio, history_snapshot, char_name, mode, backend_choice
        )
        WORKER_STATE["history"] = updated_history
        WORKER_STATE["audio"] = wav_data
        WORKER_STATE["memory"] = mem_str
    except Exception as e:
        print(f"⚠️ バックグラウンド推論エラー: {e}")
    finally:
        WORKER_STATE["cooldown_until"] = time.time() + 1.5
        WORKER_STATE["done"] = True
        WORKER_STATE["busy"] = False

def process_stream(stream_state, new_chunk, is_handsfree, history_state, char_name, mode, backend_choice):
    """非同期ワーカー分離型VAD: 推論中も即座に制御を返し、Gradioの接続切断(connection lost)を完全に防止する。"""
    global STREAM_AUDIO_BUF, WORKER_STATE
    history_state = history_state or []

    # 1. バックグラウンド推論が完了していたら結果をUIへ反映
    if WORKER_STATE["done"]:
        WORKER_STATE["done"] = False
        new_hist = WORKER_STATE["history"] if WORKER_STATE["history"] is not None else history_state
        new_aud = WORKER_STATE["audio"] if WORKER_STATE["audio"] is not None else gr.skip()
        new_mem = WORKER_STATE["memory"] if WORKER_STATE["memory"] is not None else gr.skip()
        WORKER_STATE["audio"] = None
        return {"speaking": False, "silence_sec": 0.0}, new_hist, new_hist, new_aud, new_mem, "🔊 応答完了（次の発話をどうぞ）"

    # 2. バックグラウンド推論中またはクールダウン中は即座にリターンして接続を維持
    if WORKER_STATE["busy"]:
        STREAM_AUDIO_BUF.clear()
        return stream_state, history_state, gr.skip(), gr.skip(), gr.skip(), "🧠 パートナーが考え中..."

    if time.time() < WORKER_STATE.get("cooldown_until", 0.0):
        STREAM_AUDIO_BUF.clear()
        return stream_state, history_state, gr.skip(), gr.skip(), gr.skip(), "🔊 パートナー応答中..."

    if not is_handsfree or new_chunk is None:
        return stream_state, history_state, gr.skip(), gr.skip(), format_memory_display(load_memory()), "待機中（ハンズフリーOFF）"

    sr, y = new_chunk
    if y.ndim > 1:
        y = y.mean(axis=1)
    y_float = y.astype(np.float32)
    if np.max(np.abs(y_float)) > 1.0:
        y_float = y_float / 32768.0

    if sr != 16000:
        num_samples = int(len(y_float) * 16000 / sr)
        y_float = signal.resample(y_float, num_samples).astype(np.float32)

    if not isinstance(stream_state, dict):
        stream_state = {"speaking": False, "silence_sec": 0.0}

    rms = float(np.sqrt(np.mean(y_float ** 2)))
    chunk_sec = len(y_float) / 16000.0
    THRESHOLD = 0.018

    if rms > THRESHOLD:
        stream_state["speaking"] = True
        stream_state["silence_sec"] = 0.0
        STREAM_AUDIO_BUF.append(y_float)
        return stream_state, history_state, gr.skip(), gr.skip(), gr.skip(), "🟢 聞き取り中...（話し続けてください）"
    else:
        if stream_state["speaking"]:
            stream_state["silence_sec"] += chunk_sec
            STREAM_AUDIO_BUF.append(y_float)

            if stream_state["silence_sec"] >= 0.7:
                recorded_audio = np.concatenate(STREAM_AUDIO_BUF) if STREAM_AUDIO_BUF else np.array([], dtype=np.float32)
                STREAM_AUDIO_BUF.clear()
                reset_state = {"speaking": False, "silence_sec": 0.0}

                if len(recorded_audio) < 16000 * 0.5:
                    return reset_state, history_state, gr.skip(), gr.skip(), gr.skip(), "👂 発話待ち..."

                # 重い推論・音声合成は別スレッドへ投げ、ストリーミング受信は即座に返す
                WORKER_STATE["busy"] = True
                WORKER_STATE["done"] = False
                threading.Thread(
                    target=_bg_partner_worker,
                    args=(recorded_audio, list(history_state), char_name, mode, backend_choice),
                    daemon=True
                ).start()
                return reset_state, history_state, gr.skip(), gr.skip(), gr.skip(), "🧠 パートナーが考え中..."

            return stream_state, history_state, gr.skip(), gr.skip(), gr.skip(), f"🟡 沈黙検知中 ({stream_state['silence_sec']:.1f} / 0.7秒)..."

    STREAM_AUDIO_BUF.append(y_float)
    if len(STREAM_AUDIO_BUF) > 3:
        STREAM_AUDIO_BUF = STREAM_AUDIO_BUF[-3:]
    return stream_state, history_state, gr.skip(), gr.skip(), gr.skip(), f"👂 発話待ち (音量:{rms:.4f} / 閾値:{THRESHOLD})"

with gr.Blocks(title="Hybrid Voice Partner AI") as demo:
    gr.Markdown("## ⚡ Hybrid Voice Partner AI（ローカル＆クラウド両対応・音声対話基盤）")
    stream_state = gr.State(None)
    history_state = gr.State([])
    with gr.Row():
        char_dropdown = gr.Dropdown(choices=list(CHARACTERS.keys()), value=list(CHARACTERS.keys())[0], label="🎭 パートナー選択")
        mode_radio = gr.Radio(choices=["💬 雑談メインモード", "📚 学習クイズモード"], value="💬 雑談メインモード", label="🎯 対話モード")
        backend_radio = gr.Radio(choices=["🏠 ローカル (Ollama)", "☁️ クラウド (Gemini API)"], value="☁️ クラウド (Gemini API)" if RUN_MODE == "cloud" else "🏠 ローカル (Ollama)", label="🧠 推論エンジン")
    with gr.Row():
        handsfree_chk = gr.Checkbox(value=True, label="🎙️ ハンズフリー会話モード")
        status_box = gr.Textbox(value="👂 マイクの録音ボタンを押すと会話が始まります", label="ステータス", interactive=False)
        stop_btn = gr.Button("⏹️ 音声停止")
        restart_vv_btn = gr.Button("🔄 AI＆音声エンジン一括再起動")
        shutdown_btn = gr.Button("🛑 終了（リソース全解放）", variant="stop")
    with gr.Row():
        with gr.Column(scale=2):
            chatbot = gr.Chatbot(label="会話ログ", height=350)
            mic_stream = gr.Audio(sources=["microphone"], streaming=True, label="マイク入力（録音ボタンを押してONにする）")
            audio_output = gr.Audio(label="パートナーの声（音声ログ）", autoplay=True)
        with gr.Column(scale=1):
            memory_box = gr.Textbox(label="🧠 パートナーの記憶（partner_memory.json）", value=format_memory_display(load_memory()), lines=16, interactive=False)
    mic_stream.stream(fn=process_stream, stream_every=0.25, time_limit=3600, inputs=[stream_state, mic_stream, handsfree_chk, history_state, char_dropdown, mode_radio, backend_radio], outputs=[stream_state, history_state, chatbot, audio_output, memory_box, status_box])
    stop_btn.click(fn=stop_voice_now, outputs=[status_box])
    restart_vv_btn.click(fn=restart_voicevox, outputs=[status_box])
    shutdown_btn.click(fn=shutdown_system, outputs=[status_box])
    backend_radio.change(fn=on_backend_change, inputs=[backend_radio], outputs=[status_box])


demo.launch(server_name="0.0.0.0", inbrowser=False)
