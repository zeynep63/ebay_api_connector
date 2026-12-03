import base64
import hashlib
import json
import logging
import os
import re
import stat  # Used to verify that an existing cache target is a regular file before unlink/replace.
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple, Union
from urllib.parse import urlparse
from filelock import FileLock # for Multi-Process Safety

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)
logger = logging.getLogger(__name__)

from .config import EbayConfig, cache_path as config_cache_path, BASE_URLS, redact_proxy_credentials

DEFAULT_EXPIRES_IN = 7200
MAX_ERROR_BODY_CHARS = 500
RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
CACHE_VERSION = 1

class EbayTokenError(RuntimeError):
	"""Single error type for every failure while obtaining an eBay access token."""

class EbayTokenManager:
	"""
	Manages eBay OAuth client credentials access tokens with caching, expiration handling and thread-safe operations.

	The class fetches new tokens via the client credentials grant, loads/saves them from/to a JSON cache file and
	checks token validity with an optional buffer before expiration.

	The cache is bound to the environment, the client id and the scope: a cached token is only reused if all three
	match the current configuration.

	Concurrency: a single lock guards all state. It is deliberately held during the network request, so that
	concurrent callers wait for one fetch instead of each requesting their own token.

	All failures while fetching a token are raised as ``EbayTokenError`` (a ``RuntimeError`` subclass).
	Timestamps are timezone-aware UTC.
	"""

	def __init__(
		self,
		config: EbayConfig,
		cache_path: Union[str, Path] = config_cache_path,
		timeout: Tuple[float, float] = (3.05, 10),
		max_retries: int = 3,
		backoff_factor: float = 1.0,
		session: Optional[requests.Session] = None,
	):
		self.config = config
		path = Path(cache_path).expanduser()
		if not path.is_absolute():
			raise ValueError(f"Cache path must be absolute: {cache_path}")
		self.cache_path = path
		# Define a lock file path alongside the cache file
		self._file_lock_path = self.cache_path.with_suffix(self.cache_path.suffix + ".lock")
		self._file_lock = FileLock(str(self._file_lock_path), timeout=30)

		self.timeout = timeout
		try:
			self.cache_path.parent.mkdir(parents=True, exist_ok=True)
		except OSError as e:
			logger.warning(f"Could not create cache directory {self.cache_path.parent}: {e}")

		# TLS certificate verification: reject explicitly disabled sessions and enforce verify=True.
		if session is not None and getattr(session, "verify", None) is False:
			raise ValueError(
				"TLS certificate verification must be enabled on session (verify=False is not allowed)"
			)
		self._session = session or self._build_session(max_retries, backoff_factor)
		self._session.verify = True
		self._lock = threading.Lock()
		self._access_token: Optional[str] = None
		self._token_expiry: Optional[datetime] = None
		with self._lock:
			self._load_from_cache()

	# ------------------------------------------------------------------ helpers

	@staticmethod
	def _build_session(max_retries: int, backoff_factor: float) -> requests.Session:
		retry = Retry(
			total=max_retries,
			connect=max_retries,
			read=max_retries,
			status=max_retries,
			backoff_factor=backoff_factor,
			status_forcelist=RETRY_STATUS_CODES,
			allowed_methods=frozenset(["POST"]),  # POST is not retried by default
			respect_retry_after_header=True,
			raise_on_status=False,  # hand the final response back so the error body can be parsed
		)
		session = requests.Session()
		session.verify = True
		adapter = HTTPAdapter(max_retries=retry)
		session.mount("https://", adapter)
		session.mount("http://", adapter)
		return session

	@staticmethod
	def _utcnow() -> datetime:
		return datetime.now(timezone.utc)

	@property
	def access_token(self) -> Optional[str]:
		with self._lock:
			return self._access_token

	@property
	def token_expiry(self) -> Optional[datetime]:
		with self._lock:
			return self._token_expiry

	def _scope_value(self) -> str:
		"""Returns the OAuth scope string using self.config.environment as single source of truth."""
		# Intentionally ignored: environment comes from self.config.environment rather than url.
		env = (self.config.environment or "").strip().upper()
		raw_base = BASE_URLS.get(env)
		if not raw_base:
			raise ValueError(f"Unsupported environment: {self.config.environment!r}")
		parsed = urlparse(raw_base)
		if parsed.scheme not in {"http", "https"} or not parsed.netloc:
			raise ValueError(f"Scope base is not a valid url: {raw_base}")

		scope_base = f"{parsed.scheme}://{parsed.netloc}"
		configured_scopes = getattr(self.config, "scopes", None) or getattr(self.config, "scope", None)
		if isinstance(configured_scopes, (list, tuple, set)):
			scope_value = " ".join(
				str(s).strip() for s in configured_scopes if s and str(s).strip()
			)
			if scope_value:
				return scope_value
		elif isinstance(configured_scopes, str) and configured_scopes.strip():
			return configured_scopes.strip()
		return f"{scope_base}/oauth/api_scope"

	def _cache_binding(self) -> dict:
		"""
		Identifies the configuration a cached token belongs to (no secrets stored).

		Stores a SHA-256 hash of the client ID, environment, and scope so that if any
		of these parameters change (e.g. switching from Sandbox to Production or changing credentials),
		the stale cache file is automatically ignored rather than causing 401 Unauthorized errors.
		"""
		client_id = (self.config.client_id or "").strip()
		return {
			"environment": str(self.config.environment).strip().upper(),
			"client_id_hash": hashlib.sha256(client_id.encode("utf-8")).hexdigest(),
			"scope": self._scope_value(),
		}

	# ------------------------------------------------------------------ expiry

	def _is_expired_unlocked(self, sec_buffer: int = 60) -> bool:
		"""Checks if the token is expired (caller must hold self._lock)."""
		if not self._access_token or not self._token_expiry:
			return True
		return self._utcnow() >= (self._token_expiry - timedelta(seconds=sec_buffer))

	def is_token_expired(self, sec_buffer: int = 60) -> bool:
		"""
		Checks if the token is expired or will expire within the buffer time.

		Args:
			sec_buffer: Buffer time in seconds before actual expiration to consider token expired.
		"""
		with self._lock:
			return self._is_expired_unlocked(sec_buffer=sec_buffer)

	# ------------------------------------------------------------------ fetching

	def _fetch_unlocked(self) -> str:
		"""Requests a new access token from eBay (caller must hold self._lock)."""
		client_id = (self.config.client_id or "").strip()
		client_secret = (self.config.client_secret or "").strip()
		if not client_id or not client_secret:
			raise EbayTokenError("client_id and client_secret must not be empty")

		url = self.config.get_auth_url()
		if not url:
			raise ValueError("Auth URL not set")
		logger.debug(f"Requesting new token from eBay auth URL: {url}")
		self.config.assert_ebay_https_url(url, "Token endpoint URL")

		encoded_credentials = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
		headers = {
			"Content-Type": "application/x-www-form-urlencoded",
			"Authorization": f"Basic {encoded_credentials}",
		}
		data = {
			"grant_type": "client_credentials",
			"scope": self._scope_value(),
		}

		proxies = None
		if self.config.proxy_url:
			proxies = {"http": self.config.proxy_url, "https": self.config.proxy_url}

		try:
			# Guard the token endpoint call specifically: this request sends client
			# credentials, so TLS certificate verification must still be strictly True.
			if self._session.verify is not True:
				raise EbayTokenError("TLS certificate verification must remain enabled (verify=True)")
			response = self._session.post(
				url, headers=headers, data=data, proxies=proxies, timeout=self.timeout
			)
		except requests.exceptions.RequestException as e:
			# Exception texts of requests/urllib3 can contain the proxy URL including user:password.
			# Redact it and suppress the exception chain ("from None"), as the original exception
			# would show the unredacted text in tracebacks.
			safe_msg = redact_proxy_credentials(e, self.config.proxy_url)
			raise EbayTokenError(f"Request for eBay token failed: {safe_msg}") from None

		try:
			token_data = response.json()
		except ValueError:
			token_data = None

		if not response.ok:
			raise EbayTokenError(
				f"eBay token request failed with HTTP {response.status_code}: {self._describe_error(response, token_data)}"
			)
		if not isinstance(token_data, dict):
			raise EbayTokenError(
				f"eBay token response is not valid JSON: {self._truncate(response.text)}"
			)

		access_token = token_data.get("access_token")
		if not isinstance(access_token, str) or not access_token.strip():
			raise EbayTokenError("eBay token response contains no valid access_token")

		expires_in = self._parse_expires_in(token_data.get("expires_in", DEFAULT_EXPIRES_IN))

		self._access_token = access_token
		self._token_expiry = self._utcnow() + timedelta(seconds=expires_in)
		self._save_to_cache()
		logger.info(f"Successfully obtained new eBay access token. Expires in {expires_in} seconds.")
		return access_token

	@staticmethod
	def _parse_expires_in(value, max_seconds: int = DEFAULT_EXPIRES_IN) -> int:
		# Reject booleans explicitly because `isinstance(True, int)` is True in Python.
		if isinstance(value, bool):
			raise EbayTokenError(f"Invalid expires_in in eBay token response: {value!r}")
		try:
			seconds = int(value)
		except (TypeError, ValueError):
			raise EbayTokenError(f"Invalid expires_in in eBay token response: {value!r}") from None
		# Require a strictly positive lifetime and cap it so an abnormally large expiry cannot extend token validity excessively.
		if seconds <= 0:
			raise EbayTokenError(f"Invalid expires_in in eBay token response: {value!r}")
		return min(seconds, max_seconds)

	@staticmethod
	def _sanitize_error_text(text: str) -> str:
		# Strip Authorization / Proxy-Authorization headers or tokens before truncating fallback body text.
		cleaned = re.sub(
			r"(?i)\b((?:proxy-)?authorization)\s*:\s*[^\r\n<\"']+",
			r"\1: [REDACTED]",
			text or "",
		)
		cleaned = re.sub(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9\-._~+/]+=*", r"\1 [REDACTED]", cleaned)
		return cleaned.strip()

	@classmethod
	def _truncate(cls, text: str) -> str:
		# Keep only the sanitized @classmethod version so the duplicate staticmethod is removed.
		sanitized = cls._sanitize_error_text(text)
		return sanitized if len(sanitized) <= MAX_ERROR_BODY_CHARS else sanitized[:MAX_ERROR_BODY_CHARS] + "..."

	def _describe_error(self, response: requests.Response, token_data) -> str:
		"""Builds an error text from eBay's error fields or sanitized fallback text."""
		if isinstance(token_data, dict):
			parts = [str(token_data[k]) for k in ("error", "error_description") if token_data.get(k)]
			if parts:
				# Prefer structured OAuth error fields and sanitize them so no unexpected text leaks.
				return self._truncate(" - ".join(parts))
		# Fallback body (e.g. HTML error page from a proxy) is sanitized and truncated to avoid header leaks.
		return self._truncate(response.text)

	def fetch_client_credentials_token(self) -> str:
		"""Forces a new access token (client credentials grant) and returns it."""
		with self._lock:
			return self._fetch_unlocked()

	def get_valid_token(self, force_refresh: bool = False, sec_buffer: int = 60) -> str:
		"""
		Returns a valid access token and fetches a new one if necessary.

		Args:
			force_refresh: Always fetch a new token, ignoring any cached one.
			sec_buffer: Refresh if the token expires within this many seconds.

		Raises:
			EbayTokenError: If no token could be obtained.
		"""
		with self._lock:
			if force_refresh or self._is_expired_unlocked(sec_buffer=sec_buffer):
				return self._fetch_unlocked()
			if not self._access_token:
				return self._fetch_unlocked()
			logger.debug("Using cached token (still valid).")
			return self._access_token

	@staticmethod
	def _assert_safe_regular_file_target(path: Path) -> None:
		"""Ensures an existing target path is a regular file and not a symlink before unlink/replace."""
		if path.is_symlink():
			raise ValueError(f"Refusing to operate on symlink target: {path}")
		try:
			st = path.lstat()
		except FileNotFoundError:
			return
		if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
			raise ValueError(f"Refusing to operate on non-regular file target: {path}")

	def invalidate(self) -> None:
		"""Discards the current token from memory and removes the cache file."""
		with self._lock:
			self._access_token = None
			self._token_expiry = None
		try:
			with self._file_lock:
				# Verify target safety right before unlinking so symlinked/non-regular targets aren't removed.
				self._assert_safe_regular_file_target(self.cache_path)
				self.cache_path.unlink()
		except FileNotFoundError:
			pass
		except (OSError, ValueError) as e:
			logger.error(f"Failed to remove token cache file {self.cache_path}: {e}")

	# ------------ cache -------------

	def _load_from_cache(self) -> None:
		"""Loads the token from the cache if it belongs to this configuration (caller must hold self._lock)."""
		if not self.cache_path.exists():
			logger.warning(f"Token cache file not found at {self.cache_path}. Starting with empty cache.")
			return
		try:
			with self._file_lock:
				raw_text = self.cache_path.read_text(encoding="utf-8")
			data = json.loads(raw_text)
			if not isinstance(data, dict):
				raise ValueError("cache content is not a JSON object")

			binding = self._cache_binding()
			if any(data.get(k) != v for k, v in binding.items()):
				logger.info("Token cache belongs to a different environment, client or scope. Ignoring it.")
				return

			token = data.get("access_token")
			if not data.get("token_expiry"):
				raise ValueError("cache contains no token_expiry")
			expiry = datetime.fromisoformat(data["token_expiry"])
			if not isinstance(token, str) or not token:
				raise ValueError("cache contains no valid access_token")
			if expiry.tzinfo is None:
				raise ValueError("cached expiry has no timezone")

			expiry_utc = expiry.astimezone(timezone.utc)
			# Cap cached expiry against DEFAULT_EXPIRES_IN from now so a tampered cache file cannot set a multi-year expiry.
			max_allowed_expiry = self._utcnow() + timedelta(seconds=DEFAULT_EXPIRES_IN)
			if expiry_utc > max_allowed_expiry:
				logger.warning(
					f"Cached token expiry ({expiry_utc.isoformat()}) exceeds maximum allowed lifetime; capping to {max_allowed_expiry.isoformat()}."
				)
				expiry_utc = max_allowed_expiry

			self._access_token = token
			self._token_expiry = expiry_utc
			logger.debug(f"Loaded token from cache. Expires at {self._token_expiry}")
		except (OSError, ValueError, KeyError, TypeError) as e:
			logger.error(f"Failed to load token from cache: {e}")
			self._access_token = None
			self._token_expiry = None

	def _save_to_cache(self) -> None:
		"""Persists the token atomically (caller must hold self._lock). Failures only affect the cache."""
		if not self._access_token or not self._token_expiry:
			logger.warning("Cannot save to cache: missing token or expiry data.")
			return
		# Enforce the same maximum expiry ceiling when persisting to disk as defense in depth.
		max_allowed_expiry = self._utcnow() + timedelta(seconds=DEFAULT_EXPIRES_IN)
		effective_expiry = min(self._token_expiry, max_allowed_expiry)
		payload = {
			"version": CACHE_VERSION,
			"access_token": self._access_token,
			"token_expiry": effective_expiry.isoformat(),
			**self._cache_binding(),
		}
		tmp_name = None
		try:
			fd, tmp_name = tempfile.mkstemp(
				dir=self.cache_path.parent, prefix=f".{self.cache_path.name}.", suffix=".tmp"
			)
			with os.fdopen(fd, "w", encoding="utf-8") as f:
				json.dump(payload, f, indent=2)
				f.flush()
				os.fsync(f.fileno())
			try:
				# For shared Linux/Unix hosts
				os.chmod(tmp_name, 0o600)  # token is a secret; owner-only (no-op for most bits on Windows)
			except OSError:
				pass
			# Guard os.replace() so a symlink or non-regular file at cache_path is not clobbered.
			with self._file_lock:
				self._assert_safe_regular_file_target(self.cache_path)
				os.replace(tmp_name, self.cache_path)
			tmp_name = None
			logger.debug(f"Token saved to cache at {self.cache_path}. Expires at {effective_expiry}")
		except (OSError, ValueError, TypeError) as e:
			# ValueError can come from _assert_safe_regular_file_target; log and swallow so
			# 	cache errors stay non-fatal.
			logger.error(f"Failed to save token to cache: {e}")
		finally:
			if tmp_name:
				try:
					os.unlink(tmp_name)
				except OSError as cleanup_err:
					logger.debug(f"Failed to remove temporary cache file {tmp_name}: {cleanup_err}")
