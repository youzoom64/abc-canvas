from types import SimpleNamespace
from model_selection import AvailableModels, unsupported_model


def test_unavailable_saved_model_switches_to_account_default():
    models = AvailableModels(lambda: {'models':[{'id':'allowed-a'}, {'id':'allowed-b','isDefault':True}]})
    assert models.choose('retired-model') == 'allowed-b'
    assert models.choose('allowed-a') == 'allowed-a'


def test_rejected_and_hidden_models_cannot_be_selected():
    models = AvailableModels(lambda: {'models':[{'id':'hidden','hidden':True}, {'id':'denied','available':False}, {'id':'allowed-a'}, {'id':'allowed-b'}]})
    models.reject('allowed-a')
    assert models.choose('allowed-a') == 'allowed-b'
    assert [m['id'] for m in models.catalog()] == ['allowed-b']


def test_auth_failure_is_not_mistaken_for_unsupported_model():
    assert unsupported_model(SimpleNamespace(returncode=1,stderr="The model is not supported",stdout=''))
    assert not unsupported_model(SimpleNamespace(returncode=1,stderr='Authentication failed',stdout=''))


def test_catalog_failure_does_not_guess_a_model():
    import pytest
    models = AvailableModels(lambda: {'models':[]})
    with pytest.raises(RuntimeError):
        models.choose('unavailable')


def test_reasoning_is_limited_to_selected_model_capabilities():
    models = AvailableModels(lambda: {'models':[{'id':'allowed','defaultReasoningEffort':'low','supportedReasoningEfforts':[{'reasoningEffort':'low'},{'reasoningEffort':'high'}]}]})
    assert models.reasoning('allowed','high') == 'high'
    assert models.reasoning('allowed','ultra') == 'low'
