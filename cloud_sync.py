import os
import json
import threading
from google.cloud import firestore

class CloudMemorySync:
    def __init__(self, local_path="partner_memory.json", collection_name="voice_partner_memory", doc_id="default_user"):
        self.local_path = local_path
        self.collection_name = collection_name
        self.doc_id = doc_id
        self.enabled = bool(os.getenv("GOOGLE_APPLICATION_CREDENTIALS"))
        self.db = firestore.Client() if self.enabled else None

    def restore_from_cloud_if_missing(self):
        """起動時にローカルの partner_memory.json が無い場合、Firestoreから自動復元（DR対策）"""
        if not self.enabled or os.path.exists(self.local_path):
            return
        try:
            doc = self.db.collection(self.collection_name).document(self.doc_id).get()
            if doc.exists:
                with open(self.local_path, "w", encoding="utf-8") as f:
                    json.dump(doc.to_dict().get("memories", []), f, ensure_ascii=False, indent=2)
                print("[CloudSync] Firestoreから partner_memory.json を復元しました。")
        except Exception as e:
            print(f"[CloudSync] 復元スキップ（ローカルモード継続）: {e}")

    def sync_to_cloud_async(self, memory_data: list):
        """会話更新時にバックグラウンドスレッドでFirestoreへ非同期バックアップ"""
        if not self.enabled:
            return
        threading.Thread(target=self._upload, args=(memory_data,), daemon=True).start()

    def _upload(self, memory_data: list):
        try:
            self.db.collection(self.collection_name).document(self.doc_id).set({"memories": memory_data})
        except Exception as e:
            print(f"[CloudSync] クラウド同期エラー（ローカル保存は完了済）: {e}")

