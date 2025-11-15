import sys
import os
import unittest
from unittest.mock import patch

# Add project root to sys.path for module imports
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
WP_DIR = os.path.join(PROJECT_ROOT, 'wp')
for path in (PROJECT_ROOT, WP_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

from wp import api_server


class DummyService:
    def __init__(self, status=None):
        self.status = status or {"state": "idle"}

    def get_transfer_status(self):
        return self.status


class AccountConfigTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "API_SECRET_KEY": "super-secret",
            "ACCOUNT_MAIN_COOKIE": "BDUSS=example-cookie",
            "DEFAULT_ACCOUNT": "main",
        }
        settings = api_server.load_accounts_config(self.env)
        api_server.configure_accounts(settings)

    def tearDown(self):
        api_server.services.clear()

    def test_load_accounts_config_sets_default(self):
        settings = api_server.load_accounts_config(self.env)
        self.assertEqual(settings.default_account, "main")
        self.assertIn("main", settings.accounts)
        self.assertEqual(settings.api_secret_key, "super-secret")

    def test_load_accounts_config_missing_account_raises(self):
        invalid_env = {"API_SECRET_KEY": "x", "DEFAULT_ACCOUNT": "ghost"}
        with self.assertRaises(api_server.AccountConfigError):
            api_server.load_accounts_config(invalid_env)

    def test_decorator_requires_api_key(self):
        client = api_server.app.test_client()
        response = client.get("/api/transfer/status")
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertFalse(data["success"])  # type: ignore[index]

    def test_decorator_rejects_unknown_account(self):
        client = api_server.app.test_client()
        headers = {"X-API-Key": "super-secret"}
        response = client.get("/api/transfer/status?account=ghost", headers=headers)
        self.assertEqual(response.status_code, 401)
        data = response.get_json()
        self.assertIn("Unknown account", data["error"])  # type: ignore[index]

    def test_decorator_allows_valid_account(self):
        client = api_server.app.test_client()
        headers = {"X-API-Key": "super-secret"}
        with patch.object(api_server, "get_service", return_value=DummyService()):
            response = client.get("/api/transfer/status?account=main", headers=headers)
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["success"])  # type: ignore[index]
        self.assertIn("data", data)  # type: ignore[index]


if __name__ == "__main__":
    unittest.main()
