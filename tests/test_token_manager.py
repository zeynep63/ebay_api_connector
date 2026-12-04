import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests
import logging
import sys

logging.basicConfig(
    stream=sys.stdout,
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

logger = logging.getLogger(__name__)

from ebay_connector.config import EbayConfig, cache_path as default_cache_path
from ebay_connector.token_manager import EbayTokenManager, EbayTokenError


def make_config(**kw):
	params = dict(
		client_id="client-SBX-1",
		client_secret="SBX-secret",
		redirect_uri="x",
		environment="SANDBOX",
	)
	params.update(kw)
	return EbayConfig(**params)


def make_response(status=200, payload=None, text=None):
	resp = mock.Mock(spec=requests.Response)
	resp.status_code = status
	resp.ok = status < 400
	if payload is None and text is not None:
		resp.json.side_effect = ValueError("no json")
		resp.text = text
	else:
		resp.json.return_value = payload
		resp.text = json.dumps(payload)
	return resp


class TokenManagerTests(unittest.TestCase):
	def setUp(self):
		self._tmp = tempfile.TemporaryDirectory()
		self.addCleanup(self._tmp.cleanup)
		self.cache = Path(self._tmp.name) / "sub" / "cache.json"
		self.session = mock.Mock(spec=requests.Session)
		self.session.post.return_value = make_response(payload={"access_token": "tok1", "expires_in": 7200})

	def manager(self, config=None):
		return EbayTokenManager(config or make_config(), cache_path=self.cache, session=self.session)

	def test_default_cache_path_is_absolute(self):
		self.assertTrue(default_cache_path.is_absolute())

	def test_relative_cache_path_rejected(self):
		with self.assertRaises(ValueError):
			EbayTokenManager(make_config(), cache_path="relative/cache.json", session=self.session)

	def test_fetch_and_cache_reuse(self):
		m = self.manager()
		self.assertEqual(m.get_valid_token(), "tok1")
		self.assertEqual(m.get_valid_token(), "tok1")
		self.assertEqual(self.session.post.call_count, 1)
		self.assertIsNotNone(m.token_expiry.tzinfo)
		m2 = self.manager()
		self.assertEqual(m2.get_valid_token(), "tok1")
		self.assertEqual(self.session.post.call_count, 1)

	def test_force_refresh_and_invalidate(self):
		m = self.manager()
		m.get_valid_token()
		self.session.post.return_value = make_response(payload={"access_token": "tok2", "expires_in": 7200})
		self.assertEqual(m.get_valid_token(force_refresh=True), "tok2")
		m.invalidate()
		self.assertIsNone(m.access_token)
		self.assertFalse(self.cache.exists())
		self.assertEqual(m.get_valid_token(), "tok2")
		self.assertEqual(self.session.post.call_count, 3)

	def test_cache_bound_to_environment_and_client(self):
		self.manager().get_valid_token()
		other_client = make_config(client_id="other-SBX")
		self.assertIsNone(self.manager(other_client).access_token)
		other_env = make_config(client_secret="PRD-secret", environment="PRODUCTION")
		self.assertIsNone(self.manager(other_env).access_token)
		self.assertEqual(self.manager().access_token, "tok1")

	def test_corrupt_and_wrong_type_cache(self):
		self.cache.parent.mkdir(parents=True)
		for content in ("{not json", "[1, 2]", "", '{"access_token": "x"}'):
			self.cache.write_text(content, encoding="utf-8")
			self.assertIsNone(self.manager().access_token, content)

	def test_naive_timestamp_in_cache_rejected(self):
		m = self.manager()
		m.get_valid_token()
		data = json.loads(self.cache.read_text(encoding="utf-8"))
		data["token_expiry"] = (datetime.now() + timedelta(hours=1)).isoformat()
		self.cache.write_text(json.dumps(data), encoding="utf-8")
		self.assertIsNone(self.manager().access_token)

	def test_expired_token_is_refreshed(self):
		m = self.manager()
		m.get_valid_token()
		m._token_expiry = datetime.now(timezone.utc) + timedelta(seconds=10)
		self.session.post.return_value = make_response(payload={"access_token": "tok2", "expires_in": 7200})
		self.assertEqual(m.get_valid_token(), "tok2")

	def test_errors_are_unified(self):
		cases = {
			"connection": requests.exceptions.ConnectionError("boom"),
			"timeout": requests.exceptions.Timeout("slow"),
			"http": make_response(401, {"error": "invalid_client", "error_description": "bad creds"}),
			"html": make_response(200, text="<html>gateway</html>"),
			"no token": make_response(200, {"foo": "bar"}),
			"empty token": make_response(200, {"access_token": "  ", "expires_in": 10}),
			"expires str": make_response(200, {"access_token": "a", "expires_in": "abc"}),
			"expires zero": make_response(200, {"access_token": "a", "expires_in": 0}),
			"expires neg": make_response(200, {"access_token": "a", "expires_in": -5}),
			"expires none": make_response(200, {"access_token": "a", "expires_in": None}),
		}
		for name, outcome in cases.items():
			with self.subTest(name):
				if isinstance(outcome, Exception):
					self.session.post.side_effect = outcome
				else:
					self.session.post.side_effect = None
					self.session.post.return_value = outcome
				m = self.manager()
				m.invalidate()
				with self.assertRaises(EbayTokenError):
					m.get_valid_token()
				self.assertIsNone(m.access_token)

	def test_numeric_string_expires_in_accepted(self):
		self.session.post.return_value = make_response(payload={"access_token": "a", "expires_in": "3600"})
		self.assertEqual(self.manager().get_valid_token(), "a")

	def test_http_error_message_has_no_token_material(self):
		self.session.post.return_value = make_response(
			400, {"error": "invalid_scope", "access_token": "SECRET"}
		)
		m = self.manager()
		with self.assertRaises(EbayTokenError) as ctx:
			m.get_valid_token()
		self.assertIn("invalid_scope", str(ctx.exception))
		self.assertNotIn("SECRET", str(ctx.exception))

	def test_empty_credentials_rejected(self):
		m = self.manager(make_config(client_id="  "))
		with self.assertRaises(EbayTokenError):
			m.get_valid_token()
		self.session.post.assert_not_called()

	def test_concurrent_calls_fetch_once(self):
		m = self.manager()
		results = []
		threads = [threading.Thread(target=lambda: results.append(m.get_valid_token())) for _ in range(20)]
		for t in threads:
			t.start()
		for t in threads:
			t.join()
		self.assertEqual(results, ["tok1"] * 20)
		self.assertEqual(self.session.post.call_count, 1)

	def test_retry_configuration(self):
		session = EbayTokenManager._build_session(3, 1.0)
		retry = session.get_adapter("https://api.ebay.com").max_retries
		self.assertEqual(retry.total, 3)
		self.assertIn("POST", retry.allowed_methods)
		self.assertIn(503, retry.status_forcelist)

	def test_save_failure_keeps_token_in_memory(self):
		m = self.manager()
		with mock.patch("ebay_connector.token_manager.os.replace", side_effect=OSError("disk")):
			self.assertEqual(m.get_valid_token(), "tok1")
		self.assertEqual([p.name for p in self.cache.parent.glob(".*tmp")], [])

	def test_config_optional_redirect_uri(self):
		cfg = EbayConfig(client_id="cid", client_secret="csec", environment="SANDBOX")
		self.assertIsNone(cfg.redirect_uri)


if __name__ == "__main__":
	unittest.main()
