"""Compatibility fixtures for legacy tests predating Firebase HTTP auth."""
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def mock_firebase_owner_verifier_for_legacy_tests(request):
    """Keep unrelated legacy route tests focused on their existing behavior.

    Firebase HTTP-header enforcement is covered explicitly in test_security.py.
    """
    if request.module.__name__.endswith("test_security"):
        yield
        return
    with patch("app.security.verify_firebase_id_token", return_value={"uid": "test-owner"}):
        yield
