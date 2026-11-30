import logging
from ebay_connector.config import EbayConfig, redact_proxy_credentials
from typing import Optional,Dict,Any

logger = logging.getLogger(__name__)


def rate_limit(
	api_client,
	endpoint: str,
	config: type[EbayConfig] | None = None,
	params: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:

	# Verwende Config vom api_client falls nicht explizit angegeben
	if config is None:
		config = getattr(api_client, 'config', None)

	params = params or {}

	try:
		result = api_client.request(
			method="GET",
			endpoint=endpoint,
			params=params
		)
		logger.info("Developer Analytics Antwort:")
		return result
	except Exception as e:
		safe_message = redact_proxy_credentials(e, config.proxy_url)
		logger.error(f"Fehler bei Rate-Limit-Abfrage: {safe_message}")
		return None
