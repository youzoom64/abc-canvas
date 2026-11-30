from types import SimpleNamespace
import app
from model_selection import AvailableModels


def test_model_and_reasoning_preferences_are_saved_together_without_editing_document(tmp_path,monkeypatch):
    monkeypatch.setattr(app,'SETTING_ROOT',tmp_path)
    monkeypatch.setattr(app,'SETTINGS_PATH',tmp_path/'settings.json')
    monkeypatch.setattr(app,'STORE',SimpleNamespace(load_document=lambda *args:{'nodes':[{'id':'n'}]},safe_project_name=lambda p:p,safe_powan_name=lambda f:f))
    monkeypatch.setattr(app,'AVAILABLE_MODELS',AvailableModels(lambda:{'models':[{'id':'allowed','isDefault':True,'defaultReasoningEffort':'low','supportedReasoningEfforts':[{'reasoningEffort':'low'},{'reasoningEffort':'high'}]}]}))
    for effort in ['high','low']:
        result=app.save_conversation_model_preference(app.ConversationModelPreferenceRequest(project='p',nodeId='n',model='allowed',reasoningEffort=effort))
        assert result=={'model':'allowed','reasoningEffort':effort}
    saved=app.load_app_settings()['conversationModelPreferences']
    assert saved[app.conversation_model_key('p','project.powan','n')]['reasoningEffort']=='low'
