// Account-provided choices shared by Canvas conversations and Settings.
var conversationModelRequest = 0;
var conversationAvailableModels = [];
var conversationPreferenceSave = Promise.resolve();
var conversationPreferenceRevision = 0;

function fillConversationReasoning(modelId, preferred = '') {
  const select = document.getElementById('conversationReasoningSelect');
  if (!select) return;
  const model = conversationAvailableModels.find(row => row.id === modelId) || {};
  select.replaceChildren();
  const labels = {none:'なし',minimal:'最小',low:'低',medium:'中',high:'高',xhigh:'非常に高い',max:'最大',ultra:'最高'};
  for (const row of model.supportedReasoningEfforts || []) {
    const level = row.reasoningEffort;
    select.append(new Option(`${labels[level] || level} (${level})`,level));
  }
  const levels = Array.from(select.options).map(option => option.value);
  select.value = levels.includes(preferred) ? preferred : model.defaultReasoningEffort || levels[0] || '';
  select.disabled = !select.value;
}

function fillAvailableModelOptions(select, data) {
  select.replaceChildren();
  for (const model of data.models || []) {
    const option = document.createElement('option');
    option.value = model.id;
    option.textContent = model.displayName && model.displayName !== model.id
      ? `${model.displayName} (${model.id})` : model.id;
    select.append(option);
  }
  select.value = data.selectedModel;
}

function showConversationUsedModel(model, reasoning = '', state = 'completed') {
  const status = document.getElementById('conversationModelStatus');
  const label = state === 'disconnected' ? '接続切れ' : state === 'running' ? '実行中' : state === 'stalled' ? '停滞' : state === 'completed' ? '使用モデル' : '実行停止';
  if (status && model) status.textContent = `${label}: ${model}${reasoning ? ` / 推論: ${reasoning}` : ''}`;
}

async function refreshConversationModelPicker(nodeId) {
  const select = document.getElementById('conversationModelSelect');
  const status = document.getElementById('conversationModelStatus');
  if (!select || !nodeId) return;
  const serial = ++conversationModelRequest;
  const node = nodeById(nodeId);
  select.disabled = true;
  status.textContent = '利用可能モデルを確認中';
  try {
    const query = new URLSearchParams({requested: node?.model || '', reasoningEffort: node?.reasoningEffort || '', project: projectName, file: documentName, nodeId});
    const response = await fetch(`/api/codex/models?${query}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    if (serial !== conversationModelRequest) return;
    fillAvailableModelOptions(select, data);
    conversationAvailableModels = data.models || [];
    fillConversationReasoning(data.selectedModel, data.selectedReasoningEffort);
    select.disabled = !select.value;
    status.textContent = data.runningModel ? `実行中: ${data.runningModel}`
      : data.lastUsedModel ? `前回使用モデル: ${data.lastUsedModel}` : `次回使用モデル: ${data.selectedModel}`;
    if (data.autoChanged && data.configuredModel) {
      status.textContent += `（${data.configuredModel} は使用不可のため自動切替）`;
    }
  } catch (error) {
    if (serial !== conversationModelRequest) return;
    select.replaceChildren(new Option('取得できません', ''));
    status.textContent = error.message;
  }
}

async function saveConversationModelSelection() {
  const select = document.getElementById('conversationModelSelect');
  const status = document.getElementById('conversationModelStatus');
  const node = nodeById(conversationNodeId);
  if (!node || !select.value) return;
  const effort = document.getElementById('conversationReasoningSelect');
  const revision = ++conversationPreferenceRevision;
  const body = {project:projectName,file:documentName,nodeId:node.id,model:select.value,reasoningEffort:effort?.value || ''};
  status.textContent = 'モデル・推論設定を保存中';
  conversationPreferenceSave = conversationPreferenceSave.catch(() => {}).then(async () => {
    const response = await fetch('/api/codex/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    if (revision === conversationPreferenceRevision) status.textContent = `次回使用モデル: ${data.model} / 推論: ${data.reasoningEffort || '既定'}`;
  }).catch(error => {
    if (revision === conversationPreferenceRevision) status.textContent = `モデル・推論設定の保存失敗: ${error.message}`;
    throw error;
  });
  try { await conversationPreferenceSave; } catch (_) { /* Failure remains visible. */ }
}

document.getElementById('conversationModelSelect')?.addEventListener('change', () => {
  fillConversationReasoning(document.getElementById('conversationModelSelect').value, document.getElementById('conversationReasoningSelect')?.value);
  saveConversationModelSelection();
});
document.getElementById('conversationReasoningSelect')?.addEventListener('change', saveConversationModelSelection);
document.getElementById('conversationModelRefresh')?.addEventListener('click', () => refreshConversationModelPicker(conversationNodeId));

async function refreshSettingsModelPicker() {
  const select = document.getElementById('codexModelInput');
  if (!select) return;
  select.disabled = true;
  try {
    const response = await fetch('/api/codex/models');
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
    fillAvailableModelOptions(select, data);
  } catch (error) {
    select.replaceChildren(new Option('モデル取得失敗', ''));
    document.getElementById('settingsStatus').textContent = error.message;
  } finally {
    select.disabled = select.options.length === 0 || !select.value;
  }
}
