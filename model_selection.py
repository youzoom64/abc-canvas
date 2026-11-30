"""Account-provided model catalog and bounded selection; no hard-coded model names."""
from __future__ import annotations

import threading
import time


class AvailableModels:
    def __init__(self, fetch, ttl=60):
        self.fetch = fetch
        self.ttl = ttl
        self.lock = threading.RLock()
        self.models = []
        self.loaded_at = 0
        self.rejected = set()

    def catalog(self, refresh=False):
        with self.lock:
            if refresh or not self.models or time.monotonic() - self.loaded_at >= self.ttl:
                result = self.fetch()
                rows = result.get('models', [])
                models = []
                for row in rows:
                    identifier = str(row.get('model') or row.get('id') or '').strip()
                    if identifier and not row.get('hidden') and not row.get('isHidden') and row.get('available') is not False:
                        models.append({**row, 'id': identifier})
                if not models:
                    raise RuntimeError('利用可能なモデルを取得できません。Codexの導入とログインを確認してください。')
                self.models = models
                self.loaded_at = time.monotonic()
            return [m for m in self.models if m['id'] not in self.rejected]

    def choose(self, requested=''):
        rows = self.catalog()
        for row in rows:
            if row['id'] == requested:
                return row['id']
        if not rows:
            raise RuntimeError('使用できるモデルがありません。Codexの契約・認証状態を確認してください。')
        return next((r['id'] for r in rows if r.get('isDefault')), rows[0]['id'])

    def reject(self, model):
        with self.lock:
            self.rejected.add(model)

    def reasoning(self, model, requested=''):
        row = next((r for r in self.catalog() if r['id'] == model), {})
        levels = [str(r.get('reasoningEffort') or '') for r in row.get('supportedReasoningEfforts', [])]
        if not levels:
            return requested
        return requested if requested in levels else str(row.get('defaultReasoningEffort') or levels[0])


def unsupported_model(result):
    if not result.returncode:
        return False
    detail = (str(result.stderr or '') + '\n' + str(result.stdout or '')).lower()
    return ('model' in detail and any(word in detail for word in ('not supported', 'does not exist', 'do not have access', 'model_not_found', 'unsupported_model')))
