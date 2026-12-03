import requests
import logging
from typing import Optional, Dict, Any

from .config import EbayConfig, mask_proxy_url, redact_proxy_credentials
from .token_manager import EbayTokenManager

logger = logging.getLogger(__name__)


class EbayError(Exception):
	"""Base exception for all eBay connector errors."""
	pass


class EbayAuthenticationError(EbayError):
	"""Raised when token acquisition or refresh fails."""
	pass


class EbayApiRequestError(EbayError):
	"""Raised when an eBay API HTTP call fails."""
	pass


class EbayApiClient:
	
	def __init__(self, config: EbayConfig, token_manager: EbayTokenManager):
		self.config = config
		self.token_manager= token_manager
		# Use a requests.Session to configure the proxy once centrally for all requests.
		# TLS certificate verification
		self.session = requests.Session()
		self.session.verify = True
		if self.config.proxy_url:
			# Masking credentials for logging (string based, robust against special characters)
			masked_proxy = mask_proxy_url(self.config.proxy_url)
			
			self.session.proxies = {
				"http": self.config.proxy_url,
				"https": self.config.proxy_url,
			}
			logger.info(f"Proxy configured: {masked_proxy}")
				
	@property
	def get_headers(self):
		return self._get_headers()
	
	def _get_headers(self, api_type: str = "rest") -> Dict[str,str]:
		""" Builds the HTTP headers including the valid access token """
		token = self.token_manager.get_valid_token()
		headers = {
			"Content-Type": "application/json",
			"Accept": "application/json",
		}
		
		# Differentiate between REST APIs vs. Trading API
		if api_type.lower() == "trading":
			headers["X-EBAY-API-IAF-TOKEN"] = token
			headers["Content-Type"] = "text/xml"
		else:
			headers["Authorization"] = f"Bearer {token}"
		
		return headers
		
	def _session_request(self, method: str, params: Optional[Dict], json_data: Optional[Dict], timeout= 15, url=None,
	                     headers=None):
		return  self.session.request(
					method = method, 
					url = url,
					headers = headers, 
					params = params,
					json = json_data, 
					timeout = timeout
				)	
	
	def request(self, method: str, params: Optional[Dict] = None, json_data: Optional[Dict] = None, api_type: str = "rest",
	            endpoint=None) -> Any:
		""" 
		Executes an API request. Catches 401 errors to automatically refresh 
		the token and retry the request if needed.
		
		Workflow:
		1. Fetches current valid access token and constructs request headers.
		2. Executes the HTTP request.
		3. If status code is 401 (Unauthorized), forces token manager to refresh the token,
		   re-evaluates headers with the fresh token, and retries the request once.
		4. Raises an error on failure or returns parsed JSON / raw text on success.
		"""
		base_url = self.config.get_base_url()
		if not base_url:
			raise ValueError("Base URL for the eBay REST API is not configured.")
		url = f"{base_url}{endpoint}"
		# First attempt with the current or freshly fetched token
		headers = self._get_headers(api_type= api_type)

		try:
			# Re-check right before sending so a later mutation to session.verify cannot
			# silently disable TLS certificate validation before a request goes out.
			if getattr(self.session, "verify", None) is not True:
				raise ValueError("TLS certificate verification must remain enabled (verify=True)")
			response = self._session_request(
				method=method,
				url=url,
				headers=headers,
				params=params,
				json_data=json_data
			)
			# If eBay returns a 401 (Unauthorized), the token was invalid or expired
			if response.status_code == 401:
				logger.info("HTTP 401 Unauthorized received. Forcing token refresh...")
				# Force the token manager to request a new access token
				self.token_manager.get_valid_token(force_refresh=True)
				# Update headers with the new token
				headers = self._get_headers(api_type=api_type)
				# Retry the request a second time
				response = self._session_request(
					method=method,
					url=url,
					headers=headers,
					params=params,
					json_data=json_data
				)
			# Raise an error if the request failed (e.g., 400, 404, 500)
			if not response.ok:
				logger.error(f"eBay API error ({response.status_code}): {response.text}")
			response.raise_for_status()
			
			# Return JSON or text depending on response type
			if "application/json" in response.headers.get("Content-Type",""): 
				return response.json()
			return response.text
			
		except requests.exceptions.RequestException as e:
			# The exception text may contain the proxy URL with credentials -> redact, drop exception chain
			safe_msg = redact_proxy_credentials(e, self.config.proxy_url)
			raise Exception(f"Error during eBay API request to {endpoint}: {safe_msg}") from None
