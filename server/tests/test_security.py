"""Tests for owner-only authentication and persistent Emergency Lock."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import security


class OwnerSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "security.sqlite3")
        self.env = patch.dict(os.environ, {
            "CRICFY_DB_PATH": self.db_path,
            "CRICFY_OWNER_TOKEN": "owner-secret",
            "CRICFY_ADMIN_TOKEN": "legacy-secret",
        }, clear=False)
        self.env.start()
        security.set_emergency_lock(False)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_only_owner_credential_is_accepted(self):
        security.verify_owner("Bearer owner-secret")
        with self.assertRaises(HTTPException) as caught:
            security.verify_owner("Bearer legacy-secret")
        self.assertEqual(caught.exception.status_code, 401)

    def test_emergency_lock_blocks_privileged_operations(self):
        security.require_owner_access("Bearer owner-secret")
        security.set_emergency_lock(True)
        self.assertTrue(security.emergency_lock_status())
        with self.assertRaises(HTTPException) as caught:
            security.require_owner_access("Bearer owner-secret")
        self.assertEqual(caught.exception.status_code, 423)

    def test_owner_can_authenticate_to_recover_during_lock(self):
        security.set_emergency_lock(True)
        security.verify_owner("Bearer owner-secret")
        security.set_emergency_lock(False)
        security.require_owner_access("Bearer owner-secret")
        self.assertFalse(security.emergency_lock_status())

    def test_lock_state_persists_in_database(self):
        security.set_emergency_lock(True)
        self.assertTrue(security.emergency_lock_status())


if __name__ == "__main__":
    unittest.main()
