from dataclasses import dataclass
from typing import Optional, Literal
from urllib.parse import urljoin, urlparse, quote, unquote
import re
import requests
from pathlib import Path
import os
import logging

# logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)
logger = logging.getLogger(__name__)

EBAY_ENV= "PRODUCTION"

# Use absolute path outside project directory.
# Default: <parent of the project directory>/.cache/ebay_token_cache.json (platform independent).
# Can be overridden with the environment variable EBAY_TOKEN_CACHE.
# Explanatory breakdown:
# - Path(__file__).resolve().parents[2]: Navigates up from config.py to project root, then two levels up to parent directory.
# - .expanduser().resolve(): Expands home directory (~ shorthand) and resolves absolute normalized path.

_default_cache_path = Path(__file__).resolve().parents[2] / ".cache" / "ebay_token_cache.json"
cache_path = Path(os.environ.get("EBAY_TOKEN_CACHE") or _default_cache_path).expanduser().resolve()
cache_file = str(cache_path)

_default_prd_env_path= Path(__file__).resolve().parents[2] / ".cred" / ".env.api-ebay-com"
prd_env_path = Path(os.environ.get("EBAY_PRD_ENV") or _default_prd_env_path).expanduser().resolve()
_default_sbx_env_path= Path(__file__).resolve().parents[2] / ".cred" / ".env.sandbox-ebay-com"
sbx_env_path = Path(os.environ.get("EBAY_SBX_ENV") or _default_sbx_env_path).expanduser().resolve()
_default_proxy_env_path= Path(__file__).resolve().parents[2] / ".cred" / ".env.pa-proxy"
proxy_env_path = Path(os.environ.get("PROXY_ENV") or _default_proxy_env_path).expanduser().resolve()

def does_file_exist(file_path: Path, raise_error= False):
	if os.path.exists(file_path):
		logger.info(f"File '{file_path}' exists")
	elif raise_error:
		raise FileNotFoundError(f"Required configuration file not found: {file_path}")
	else:
		logger.warning(f"Optional configuration file not found: {file_path}")

# Check if env files exists
if EBAY_ENV == "PRODUCTION":
	does_file_exist(prd_env_path,True)
else:
	does_file_exist(sbx_env_path,True)

does_file_exist(proxy_env_path)

BASE_URLS = {
	"PRODUCTION" : "https://api.ebay.com",
	"SANDBOX" : "https://api.sandbox.ebay.com",
}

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

def build_proxy_url_from_env() -> Optional[str]:
	"""
	Returns the proxy URL from PROXY_URL or, if not set, builds it from PROXY_USER, PROXY_PASS, PROXY_IP and PROXY_PORT.
	User and password are percent-encoded, so characters like '?', '@', ':' or '#' in the password cannot break the URL.
	PROXY_URL=http://<user>:<pass>@<ip>:<port>
	"""
	proxy_user = _require_env("PROXY_USER")
	proxy_pass = _require_env("PROXY_PASS")
	proxy_ip = _require_env("PROXY_IP")
	proxy_port = _require_env("PROXY_PORT")
	proxy_url_scheme = _require_env("URL_SCHEME")
	if proxy_url_scheme not in ("http", "https"):
		raise ValueError("URL_SCHEME must be 'http' or 'https'")
	if not all([proxy_user, proxy_pass, proxy_ip, proxy_port, proxy_url_scheme]):
		raise ValueError("Missing one or more required PROXY_* environment variables.")

	encoded_user = quote(proxy_user, safe="")
	encoded_pass = quote(proxy_pass, safe="")
	return f"{proxy_url_scheme}://{encoded_user}:{encoded_pass}@{proxy_ip}:{proxy_port}"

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
	client_secret: str
	redirect_uri: str
	environment: Literal["PRODUCTION", "SANDBOX"] = "SANDBOX" # "PRODUCTION" or "SANDBOX" only
	proxy_url: Optional[str] = None # Optional, z.B. "http://dein-vps-ip:port"	
	
	def __post_init__(self):
		if self.proxy_url:
			self.proxy_url = sanitize_proxy_url(self.proxy_url)

	def validate_environment(self) -> bool:
		if ("PRD" in self.client_secret) and (self.environment.upper() == "PRODUCTION") or ("SBX" in self.client_secret) and (self.environment.upper() == "SANDBOX"):
			return True
		logger.error(f"{self.environment} Your Client Secret does not match the Ebay Api Keys Environment.")
		return False

	def get_base_url(self) -> str:
		""" Gibt die Basis-URL für die REST-APIs basierend auf der Umgebung zurück. """
		if not self.validate_environment():
			raise ValueError(f"Config not matching your Client Secret & Environment: {self.environment}")
		env = self.environment.strip().upper()
		url = BASE_URLS.get(env)
		if not url:
			raise ValueError(f"Unsupported environment: {self.environment}")

		parsed = urlparse(url)
		if parsed.scheme not in {"http", "https"} or not parsed.netloc:
			raise ValueError(f"Base URL is not valid: {url}")

		return url


	def get_auth_url(self) -> str:
		""" Gibt den OAuth 2.0 Token Endpunkt zurück. """
		base_url= self.get_base_url()
		url= urljoin(base_url,"/identity/v1/oauth2/token")
		parsed = urlparse(url)
		if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.path:
			raise ValueError(f"Invalid OAuth 2.0 Token URL configured for {self.environment}: {url}")
		else:
			return url
	


	

	
	
