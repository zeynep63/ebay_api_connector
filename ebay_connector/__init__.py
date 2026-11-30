"""
eBay API Connector
~~~~~~~~~~~~~~~~~~

A proxy-aware, resilient Python client for the eBay REST and Trading APIs.
"""

from .api_client import EbayApiClient, EbayError, EbayAuthenticationError, EbayApiRequestError
from .config import EbayConfig, mask_proxy_url, redact_proxy_credentials
from .token_manager import EbayTokenManager, EbayTokenError

__version__ = "0.1.0"

__all__ = [
    "EbayApiClient",
    "EbayConfig",
    "EbayTokenManager",
    "EbayError",
    "EbayAuthenticationError",
    "EbayApiRequestError",
    "EbayTokenError",
    "mask_proxy_url",
    "redact_proxy_credentials",
    "__version__",
]
