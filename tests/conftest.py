"""Unit tests use a model catalog fixture instead of a developer's credentials."""
import pytest


@pytest.fixture(autouse=True)
def isolated_account_model_catalog(monkeypatch):
    import app
    from model_selection import AvailableModels
    monkeypatch.setattr(app, 'AVAILABLE_MODELS', AvailableModels(lambda: {'models':[
        {'id':'test-default','isDefault':True}, {'id':'gpt-configured'},
    ]}))
