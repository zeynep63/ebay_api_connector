from dataclasses import dataclass, field  # Import `field` so sensitive
# attributes can customize dataclass behavior.
from typing import Optional, Literal
from urllib.parse import urljoin, urlparse, quote, unquote
import re
import requests
from pathlib import Path
import os
from types import MappingProxyType # Make values readonly
import logging

# logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)
logger = logging.getLogger(__name__)

# =============================================================================
# Configuration
# =============================================================================
# Overview:
#   1. Create an eBay Developer account (developer.ebay.com) and configure
#      application keysets for SANDBOX and/or PRODUCTION.
#   2. Select the active environment via EBAY_ENV (or pass `environment`
#      explicitly when instantiating EbayConfig).
#   3. Store credentials, token cache, and optional proxy settings outside the
#      repository root (or override them via the environment variables below).
#
# Directory layout note:
#   By default, paths are resolved relative to two levels above this file
#   (`parents[2]`, assuming `<workspace>/<project>/<package>/config.py`), with a
#   safe fallback if the file sits closer to the filesystem root.
# =============================================================================

import yaml

_resolved_file = Path(__file__).resolve()
_project_root = _resolved_file.parents[1] if len(_resolved_file.parents) > 1 else _resolved_file.parent
_cwd = Path.cwd().resolve()
_home = Path.home().resolve()

_config_yaml_path = os.environ.get("EBAY_CONFIG")
if _config_yaml_path:
	yaml_paths = [Path(_config_yaml_path).expanduser().resolve()]
else:
	# 1. Startverzeichnis des Skripts (cwd)
	# 2. Projekt-Root (_project_root)
	# 3. Benutzerverzeichnis (home)
	yaml_paths = [
		_cwd / "config.yaml",
		_cwd / "configuration" / "config.yaml",
		_project_root / "config.yaml",
		_project_root / "configuration" / "config.yaml",
		_home / ".ebay_api" / "config.yaml",
		_home / "config.yaml",
	]

# Search candidate paths in priority order so a single config.yaml acts as the
# primary source of truth unless explicitly overridden via EBAY_CONFIG.
logger.debug(
	"Resolving config.yaml (EBAY_CONFIG=%r, cwd=%s, project_root=%s, home=%s)",
	_config_yaml_path,
	_cwd,
	_project_root,
	_home,
)

yaml_data = {}
_loaded_yaml_path = None
for p in yaml_paths:
	logger.debug("Checking candidate config.yaml path: %s", p)
	if p.exists() and p.is_file():
		try:
			with open(p, "r", encoding="utf-8") as f:
				data = yaml.safe_load(f)
			if isinstance(data, dict):
				yaml_data = data
				_loaded_yaml_path = p.resolve()
				logger.info("Using config.yaml as configuration source of truth: %s", _loaded_yaml_path)
				break
			else:
				logger.warning("Configuration YAML file %s is invalid (root element must be a dictionary).", p)
		except Exception as e:
			logger.warning("Failed to load or parse configuration YAML file %s: %s", p, e)
	else:
		logger.debug("Candidate config.yaml not found: %s", p)

if _loaded_yaml_path is None:
	logger.info("No config.yaml found in candidate paths; falling back to defaults and environment variables.")

# Derive the base directory for relative paths from EBAY_PROJECT_ROOT or the
# resolved config.yaml location so .cred/ and .cache/ stay anchored consistently.
env_project_root = os.environ.get("EBAY_PROJECT_ROOT")
if env_project_root:
	_default_base_dir = Path(env_project_root).expanduser().resolve()
	logger.info("Resolved base directory from EBAY_PROJECT_ROOT: %s", _default_base_dir)
elif _loaded_yaml_path:
	if _loaded_yaml_path.parent.name == "configuration":
		_default_base_dir = _loaded_yaml_path.parent.parent.resolve()
	elif _loaded_yaml_path.parent == (_home / ".ebay_api"):
		_default_base_dir = _home
	else:
		_default_base_dir = _loaded_yaml_path.parent.resolve()
	logger.info("Resolved base directory from config.yaml location (%s): %s", _loaded_yaml_path, _default_base_dir)
else:
	_default_base_dir = _cwd
	logger.info("Resolved base directory from current working directory: %s", _default_base_dir)

env_from_yaml = yaml_data.get("environment") or yaml_data.get("ebay_env")
EBAY_ENV = env_from_yaml or os.environ.get("EBAY_ENV") or "SANDBOX"
if EBAY_ENV not in ("PRODUCTION", "SANDBOX"):
	logger.warning(f"Invalid EBAY_ENV '{EBAY_ENV}'. Defaulting to 'SANDBOX'.")
	EBAY_ENV = "SANDBOX"

# Synchronize os.environ so that the environment variable reflects config.yaml
os.environ["EBAY_ENV"] = EBAY_ENV

api_section = yaml_data.get("api", {}) if isinstance(yaml_data.get("api"), dict) else {}
yaml_base_urls = api_section.get("base_urls") or yaml_data.get("base_urls")
if isinstance(yaml_base_urls, dict):
	BASE_URLS = MappingProxyType({
		"PRODUCTION": yaml_base_urls.get("PRODUCTION", "https://api.ebay.com"),
		"SANDBOX": yaml_base_urls.get("SANDBOX", "https://api.sandbox.ebay.com"),
	})
else:
	BASE_URLS = MappingProxyType({
		"PRODUCTION": "https://api.ebay.com",
		"SANDBOX": "https://api.sandbox.ebay.com",
	})

DEFAULT_OAUTH_SCOPE = (
	api_section.get("default_oauth_scope")
	or yaml_data.get("default_oauth_scope")
	or "https://api.ebay.com/oauth/api_scope"
)

paths_section = yaml_data.get("paths", {}) if isinstance(yaml_data.get("paths"), dict) else {}

_default_cache_dir = (_default_base_dir / ".cache").resolve()
yaml_cache_path = paths_section.get("token_cache") or yaml_data.get("cache_path")
if yaml_cache_path:
	_default_cache_path = Path(yaml_cache_path)
	if not _default_cache_path.is_absolute():
		_default_cache_path = (_default_base_dir / _default_cache_path).resolve()
else:
	_default_cache_path = (_default_cache_dir / "ebay_token_cache.json").resolve()

_default_prd_env_path = _default_base_dir / ".cred" / ".env.production"
yaml_prd_path = paths_section.get("production_env") or yaml_data.get("prd_env_path")
if yaml_prd_path:
	_default_prd_env_path = Path(yaml_prd_path)
	if not _default_prd_env_path.is_absolute():
		_default_prd_env_path = (_default_base_dir / _default_prd_env_path).resolve()

prd_env_path = Path(
	os.environ.get("EBAY_PRD_ENV") or _default_prd_env_path
).expanduser().resolve()

_default_sbx_env_path = _default_base_dir / ".cred" / ".env.sandbox"
yaml_sbx_path = paths_section.get("sandbox_env") or yaml_data.get("sbx_env_path")
if yaml_sbx_path:
	_default_sbx_env_path = Path(yaml_sbx_path)
	if not _default_sbx_env_path.is_absolute():
		_default_sbx_env_path = (_default_base_dir / _default_sbx_env_path).resolve()

sbx_env_path = Path(
	os.environ.get("EBAY_SBX_ENV") or _default_sbx_env_path
).expanduser().resolve()

_default_proxy_env_path = _default_base_dir / ".cred" / ".env.proxy"
yaml_proxy_path = paths_section.get("proxy_env") or yaml_data.get("proxy_env_path")
if yaml_proxy_path:
	_default_proxy_env_path = Path(yaml_proxy_path)
	if not _default_proxy_env_path.is_absolute():
		_default_proxy_env_path = (_default_base_dir / _default_proxy_env_path).resolve()

proxy_env_path = Path(
	os.environ.get("PROXY_ENV") or _default_proxy_env_path
).expanduser().resolve()

# =============================================================================
# End Configuration
# =============================================================================

def resolve_safe_cache_path(
	raw_cache_path: Optional[str] = None,
	allowed_root: Path = _default_cache_dir,
) -> Path:
	"""Resolves EBAY_TOKEN_CACHE safely within allowed_root and rejects symlinks."""
	root = allowed_root.expanduser().resolve()
	candidate = Path(raw_cache_path or _default_cache_path).expanduser()

	# Reject an explicit symlink target before resolving so it cannot redirect writes or unlinks.
	if candidate.is_symlink():
		raise ValueError(f"Refusing symlink for token cache path: {candidate}")

	resolved = candidate.resolve()
	if not resolved.is_relative_to(root):
		raise ValueError(f"Token cache path {resolved} must reside inside {root}")

	# If the resolved path already exists, ensure it is not a symlink.
	if resolved.is_symlink():
		raise ValueError(f"Refusing resolved symlink for token cache path: {resolved}")

	return resolved


from dotenv import load_dotenv

cache_path = resolve_safe_cache_path(os.environ.get("EBAY_TOKEN_CACHE"))
cache_file = str(cache_path)

def does_file_exist(file_path: Path, raise_error= False):
	if os.path.exists(file_path):
		logger.info(f"File '{file_path}' exists")
	elif raise_error:
		raise FileNotFoundError(f"Required configuration file not found: {file_path}. Please ensure your credentials file exists.")
	else:
		logger.warning(f"Configuration file not found: {file_path}. Please provide credentials via environment variables or copy a template from .cred/.")

# Load env files with informative logging
if EBAY_ENV == "PRODUCTION":
	if prd_env_path.exists():
		load_dotenv(prd_env_path)
		logger.info(f"Successfully loaded production environment file from {prd_env_path}")
	else:
		logger.info(f"Production .env file not found at {prd_env_path}. Checking system environment variables.")
else:
	if sbx_env_path.exists():
		load_dotenv(sbx_env_path)
		logger.info(f"Successfully loaded sandbox environment file from {sbx_env_path}")
	else:
		logger.info(f"Sandbox .env file not found at {sbx_env_path}. Checking system environment variables.")

if proxy_env_path.exists():
	load_dotenv(proxy_env_path)
	logger.info(f"Successfully loaded proxy environment file from {proxy_env_path}")
else:
	logger.info(f"Proxy .env file not found at {proxy_env_path}. Checking system environment variables.")

def sanitize_proxy_url(proxy_url: Optional[str]) -> Optional[str]:
	"""
	Ensures that username and password in a proxy URL are properly percent-encoded,
	so special characters like '?', '#', or '@' do not break URL parsers like urllib3.
	"""
	if not proxy_url or "@" not in proxy_url:
		return proxy_url
	scheme, sep, rest = proxy_url.partition("://")
	if not sep:
		scheme, rest = "", proxy_url
	creds, host_part = rest.rsplit("@", 1)
	if ":" in creds:
		user, password = creds.split(":", 1)
		encoded_user = quote(unquote(user), safe="")
		encoded_password = quote(unquote(password), safe="")
		creds = f"{encoded_user}:{encoded_password}"
	else:
		creds = quote(unquote(creds), safe="")
	new_rest = f"{creds}@{host_part}"
	return f"{scheme}://{new_rest}" if sep else new_rest

def _require_env(name: str) -> str:
	value = os.getenv(name)
	if not value:
		raise ValueError(f"Missing required environment variable: {name}")
	return value

def validate_ebay_env(
	env: Optional[dict[str, str]] = None,
	require_redirect_uri: bool = False,
) -> None:
	"""Validates eBay credential and optional proxy environment variables.

	Intended to be called explicitly after loading .env files rather than at
	module import time.
	"""
	source = os.environ if env is None else env
	errors: list[str] = []

	app_id = (source.get("APPID") or "").strip()
	cert_id = (source.get("CERTID") or "").strip()
	redirect_uri = (source.get("REDIRECTURI") or "").strip()

	if not app_id:
		errors.append("Missing required environment variable: APPID")
	if not cert_id:
		errors.append("Missing required environment variable: CERTID")
	if require_redirect_uri and not redirect_uri:
		errors.append("Missing required environment variable: REDIRECTURI")

	proxy_keys = ("PROXY_IP", "PROXY_PORT", "URL_SCHEME", "PROXY_USER", "PROXY_PASS")
	any_proxy_set = any((source.get(k) or "").strip() for k in proxy_keys)

	if any_proxy_set:
		proxy_ip = (source.get("PROXY_IP") or "").strip()
		proxy_port_raw = (source.get("PROXY_PORT") or "").strip()
		url_scheme = (source.get("URL_SCHEME") or "").strip().lower()
		proxy_user = (source.get("PROXY_USER") or "").strip()
		proxy_pass = (source.get("PROXY_PASS") or "").strip()

		if not proxy_ip:
			errors.append("PROXY_IP is required when proxy settings are configured.")

		if not proxy_port_raw:
			errors.append("PROXY_PORT is required when proxy settings are configured.")
		else:
			try:
				port = int(proxy_port_raw)
				if not (1 <= port <= 65535):
					errors.append(f"PROXY_PORT must be between 1 and 65535, got: {proxy_port_raw!r}")
			except ValueError:
				errors.append(f"PROXY_PORT must be a valid integer, got: {proxy_port_raw!r}")

		if url_scheme not in ("http", "https"):
			errors.append(f"URL_SCHEME must be 'http' or 'https', got: {url_scheme!r}")

		if bool(proxy_user) != bool(proxy_pass):
			errors.append(
				"Incomplete proxy credentials: set both PROXY_USER and PROXY_PASS, or leave both blank."
			)

	if errors:
		err_msg = "Ebay Developer Api-Keysets must be provided (Environment configuration validation failed):\n - " + "\n - ".join(errors)
		logger.error(err_msg)
		raise ValueError(err_msg)

def validate_proxy_env(
	env: Optional[dict[str, str]] = None,
	require_when_any_set: bool = True,
) -> None:
	"""Validates optional outbound proxy environment variables."""
	source = os.environ if env is None else env
	errors: list[str] = []

	proxy_keys = ("PROXY_IP", "PROXY_PORT", "URL_SCHEME", "PROXY_USER", "PROXY_PASS")
	any_proxy_set = any((source.get(k) or "").strip() for k in proxy_keys)

	if require_when_any_set and any_proxy_set:
		proxy_ip = (source.get("PROXY_IP") or "").strip()
		proxy_port_raw = (source.get("PROXY_PORT") or "").strip()
		url_scheme = (source.get("URL_SCHEME") or "").strip().lower()
		proxy_user = (source.get("PROXY_USER") or "").strip()
		proxy_pass = (source.get("PROXY_PASS") or "").strip()

		if not proxy_ip:
			errors.append("PROXY_IP is required when proxy settings are configured.")

		if not proxy_port_raw:
			errors.append("PROXY_PORT is required when proxy settings are configured.")
		else:
			try:
				port = int(proxy_port_raw)
				if not (1 <= port <= 65535):
					errors.append(f"PROXY_PORT must be between 1 and 65535, got: {proxy_port_raw!r}")
			except ValueError:
				errors.append(f"PROXY_PORT must be a valid integer, got: {proxy_port_raw!r}")

		if url_scheme not in ("http", "https"):
			errors.append(f"URL_SCHEME must be 'http' or 'https', got: {url_scheme!r}")

		if bool(proxy_user) != bool(proxy_pass):
			errors.append(
				"Incomplete proxy credentials: set both PROXY_USER and PROXY_PASS, or leave both blank."
			)

	if errors:
		raise ValueError("Proxy environment configuration validation failed:\n - " + "\n - ".join(errors))

def build_proxy_url_from_env() -> Optional[str]:
	"""
	Builds the proxy URL from PROXY_IP, PROXY_PORT, and URL_SCHEME, with
	optional percent-encoded PROXY_USER and PROXY_PASS credentials.
	"""
	# proxy_user = _require_env("PROXY_USER")
	# proxy_pass = _require_env("PROXY_PASS")
	# Don't raise a ValueError if user or pass are missing
	proxy_user = (os.getenv("PROXY_USER") or "").strip()
	proxy_pass = (os.getenv("PROXY_PASS") or "").strip()
	proxy_ip = _require_env("PROXY_IP")
	proxy_port = _require_env("PROXY_PORT")
	proxy_url_scheme = _require_env("URL_SCHEME")
	if proxy_url_scheme not in ("http", "https"):
		raise ValueError("URL_SCHEME must be 'http' or 'https'")
	if not all([proxy_ip, proxy_port, proxy_url_scheme]):
		raise ValueError("Missing one or more required PROXY_* environment variables.")

	if bool(proxy_user) != bool(proxy_pass):
		raise ValueError(
			"Incomplete proxy credentials: Please enter both "
			"PROXY USER and PROXY_PASS or comment them out/leave blank."
		)

	auth_prefix = ""
	if proxy_user and proxy_pass:
		encoded_user = quote(proxy_user, safe="")
		encoded_pass = quote(proxy_pass, safe="")
		auth_prefix = f"{encoded_user}:{encoded_pass}@"

	return f"{proxy_url_scheme}://{auth_prefix}{proxy_ip}:{proxy_port}"

def mask_proxy_url(proxy_url: Optional[str]) -> str:
	"""
	Hides credentials of a proxy URL for logging. Works on the raw string (no urlparse), so it also masks
	URLs with an unencoded '?' or '#' in the password. Everything before the last '@' is replaced.
	"""
	if not proxy_url:
		return "None"
	scheme, sep, rest = proxy_url.partition("://")
	if not sep:
		scheme, rest = "", proxy_url
	if "@" in rest:
		rest = "***@" + rest.rsplit("@", 1)[1]
	return f"{scheme}://{rest}" if sep else rest

def redact_proxy_credentials(text: object, proxy_url: Optional[str] = None) -> str:
	"""
	Removes proxy credentials from arbitrary text (e.g. exception messages of requests/urllib3, which may contain
	the proxy URL or parts of it). Replaces the full proxy URL, the 'user:password' part (raw and percent-decoded),
	the password itself, URL fragments, and, as a safety net, any 'scheme://credentials@' or 'Failed to parse' patterns.
	"""
	result = str(text)
	if proxy_url:
		result = result.replace(proxy_url, mask_proxy_url(proxy_url))
		_, sep, rest = proxy_url.partition("://")
		if not sep:
			rest = proxy_url
		if "@" in rest:
			creds = rest.rsplit("@", 1)[0]
			user, _, password = creds.partition(":")
			pw_raw = unquote(password)
			pw_frag = re.split(r"[?#/]", password)[0] if password else ""
			pw_raw_frag = re.split(r"[?#/]", pw_raw)[0] if pw_raw else ""
			secrets = {creds, unquote(creds), password, pw_raw, pw_frag, pw_raw_frag}
			for secret in sorted((s for s in secrets if s and len(s) >= 2), key=len, reverse=True):
				result = result.replace(secret, "***")
			if user:
				user_raw = unquote(user)
				result = re.sub(rf"('{re.escape(user)}:)[^']*(')", r"\1***\2", result)
				if user_raw != user:
					result = re.sub(rf"('{re.escape(user_raw)}:)[^']*(')", r"\1***\2", result)
	# Safety nets for URLs and urllib3 LocationParseError
	result = re.sub(r"(://)[^/\s@]*@", r"\1***@", result)
	result = re.sub(r"(Failed to parse:\s*')[^']*(')", r"\1***\2", result)
	return result

def warn_if_custom_ca_bundle_set() -> None:
	"""Logs a warning if environment variables override the default TLS CA trust store.

	Variables like REQUESTS_CA_BUNDLE and CURL_CA_BUNDLE can redirect trust to a
	custom or rogue Certificate Authority (CA), allowing TLS interception if set
	unintentionally or maliciously.
	"""
	for env_var in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
		val = (os.getenv(env_var) or "").strip()
		if val:
			logger.warning(f"{env_var} is set ({val}); TLS trust store is overridden from environment.")


def validate_url_accessible(url: str, timeout: float = 5.0) -> bool:
	try:
		parsed = urlparse(url)
		if parsed.scheme not in {"http", "https"} or not parsed.netloc:
			return False

		response = requests.get(url, timeout=timeout, allow_redirects=True)
		return response.status_code < 500
	except requests.RequestException as exc:
		logger.warning("URL check failed for %s: %s", url, exc)
		return False

@dataclass
class EbayConfig:
	client_id: str
	# Hide client_secret from repr(config) and traceback dumps to reduce accidental
	# secret exposure.
	client_secret: str = field(repr=False)
	redirect_uri: Optional[str] = None
	environment: Literal["PRODUCTION", "SANDBOX"] = "SANDBOX" # "PRODUCTION" or "SANDBOX" only
	proxy_url: Optional[str] = None # Optional, z.B. "http://dein-vps-ip:port"
	scope: str = DEFAULT_OAUTH_SCOPE # OAuth scope(s) requested by token_manager
	
	def __post_init__(self):
		env = (self.environment or "").strip().upper()
		if env not in BASE_URLS:
			raise ValueError(f"Unsupported environment: {self.environment!r}")
		self.environment = env  # single normalized source of truth
		# Fall back to DEFAULT_OAUTH_SCOPE if scope is blank/None, and normalize whitespace
		if not (self.scope or "").strip():
			self.scope = DEFAULT_OAUTH_SCOPE
		else:
			self.scope = self.scope.strip()
		if self.proxy_url:
			self.proxy_url = sanitize_proxy_url(self.proxy_url)

	def validate_environment(self) -> bool:
		"""Validates environment configuration without relying on secret-string heuristics."""
		has_prd = "PRD" in (self.client_secret or "")
		has_sbx = "SBX" in (self.client_secret or "")
		if self.environment == "PRODUCTION":
			if has_sbx and not has_prd:
				logger.warning("Client secret contains 'SBX' while environment is PRODUCTION.")
			return True

		if self.environment == "SANDBOX":
			if has_prd and not has_sbx:
				logger.warning("Client secret contains 'PRD' while environment is SANDBOX.")
			return True

		return False

	def get_base_url(self) -> str:
		"""Returns the base REST API URL using self.environment as single source of truth."""
		url = BASE_URLS.get(self.environment)
		if not url:
			raise ValueError(f"Unsupported environment: {self.environment!r}")
		parsed = urlparse(url)
		if parsed.scheme not in {"http", "https"} or not parsed.netloc:
			raise ValueError(f"Base URL is not valid: {url}")
		return url

	@staticmethod
	def assert_ebay_https_url(url: str, label: str = "URL") -> None:
		""" Host & Scheme Pinning in """
		parsed = urlparse(url)
		host = (parsed.hostname or "").lower().rstrip(".")
		is_ebay_host = host == "ebay.com" or host.endswith(".ebay.com")
		if parsed.scheme != "https" or not is_ebay_host:
			raise ValueError(f"{label} must use https and an *.ebay.com host: {url}")

	def get_auth_url(self) -> str:
		""" Gibt den OAuth 2.0 Token Endpunkt zurück. """
		base_url = self.get_base_url()
		self.assert_ebay_https_url(base_url, "Base URL")
		url = urljoin(base_url, "/identity/v1/oauth2/token")
		self.assert_ebay_https_url(url, "Auth URL")
		return url
	


	

	
	
