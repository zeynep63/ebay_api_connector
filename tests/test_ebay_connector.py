import os
import logging, sys
import json

# Configure logging centrally at the application entry point first
logging.basicConfig(
	stream=sys.stdout,
	level=logging.DEBUG,
	format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

from dotenv import load_dotenv
from typing import Literal
from dataclasses import asdict

from examples.rate_limit_inquiry import rate_limit

logger = logging.getLogger(__name__)

from ebay_connector.config import (EbayConfig, EBAY_ENV, prd_env_path, sbx_env_path, proxy_env_path,
	build_proxy_url_from_env, redact_proxy_credentials, validate_ebay_env, validate_proxy_env)
from ebay_connector.api_client import EbayApiClient
from ebay_connector.token_manager import EbayTokenManager

def call_api(endpoint= None, parameters= None, execute_api_call= None, api_client=None):
	if not endpoint:
		endpoint= ENDPOINT
	if not parameters:
		parameters= PARAMETERS
	if not execute_api_call:
		execute_api_call= EXECUTE_API_CALL
	# 4. Einen echten API-Call machen
	# (Beispiel: Browse Api - Items suchen)
	if execute_api_call:
		try:
			# Sucht nach "iPhone" in der Sandbox
			# endpoint= "/buy/browse/v1/item_summary/search"
			# parameters = {"q": "iPhone", "limit": 3}
			if not endpoint or not parameters:
				raise ValueError("Both 'endpoint' and 'parameters' must be provided when execute_api_call is True.")
			if not api_client:
				raise RuntimeError("API client is not initialized.")

			result = api_client.request(
				method="GET",
				endpoint=endpoint,
				params=parameters,
			)
			logger.info("API-Antwort erfolgreich erhalten!")
			'''
			Write to file instead:
			with open("filename.json", "w") as write_file:
			json.dump(data, write_file, indent=4)
			'''
			return result
		except Exception as e:
			safe_message= redact_proxy_credentials(e,config.proxy_url)
			return f"Fehlermeldung: {safe_message}"
	return (
		f"No real API call performed because EXECUTE_API_CALL is set to {execute_api_call}",
		"No token refreshment performed."
	)

def request_rate_limit(this_api_client, ebay_environment= None, request_api_limit= None):
	if not ebay_environment:
		ebay_environment= EBAY_ENV
	if ebay_environment == "SANDBOX":
		logger.warning("eBay Sandbox doesn't populate production rate-limit/quota data for Developer Analytics requests")
	if not request_api_limit:
		request_api_limit= REQUEST_RATE_LIMIT
	if request_api_limit:
		rate_limit_endpoint = "/developer/analytics/v1_beta/rate_limit/"
		rate_limit_params = {
			"api_context": "buy",
			"api_name": "browse"
		}
		rate_limit_data= rate_limit(
			this_api_client,
			rate_limit_endpoint,
			EbayConfig,
			rate_limit_params
		)
		print(json.dumps(rate_limit_data, indent=4))

if __name__ == "__main__":
	# If you want to change Ebay environment, i.e. "SANDBOX" or "PRODUCTION",
	# please change it in ebay_connector/config.py

	EXECUTE_API_CALL = True
	REQUEST_RATE_LIMIT = True
	# If you want to execute (EXECUTE_API_CALL) an api call you have to specify
	# the following:
	ENDPOINT = "/buy/browse/v1/item_summary/search" # example: /buy/browse/v1/item_summary/search
	PARAMETERS= {"q": "iPhone", "limit": 3} # example: {"q": "iPhone", "limit": 3}

	# 1. Konfiguration initialisieren
	# Comment out for Sandbox Environment

	load_dotenv(prd_env_path) if EBAY_ENV == "PRODUCTION" else load_dotenv(sbx_env_path)
	validate_ebay_env()
	is_proxy_loaded = load_dotenv(proxy_env_path)  # load proxy configuration
	validate_proxy_env()

	# You can override config default by asserting "PRODUCTION" or "SANDBOX" here.
	ebay_env: Literal["PRODUCTION", "SANDBOX"]= EBAY_ENV

	config = EbayConfig(
		client_id=os.getenv("APPID") or "",
		client_secret=os.getenv("CERTID") or "",
		redirect_uri=os.getenv("REDIRECTURI") or "",
		proxy_url=build_proxy_url_from_env() if is_proxy_loaded else None,
		environment=ebay_env
	)

	config_dict = asdict(config)
	if config_dict.get("client_secret"):
		config_dict["client_secret"] = "***"
	if config_dict["proxy_url"]:
		config_dict["proxy_url"] = redact_proxy_credentials(config_dict["proxy_url"])
	logger.info("Configuration %s loaded.")
	logger.debug("EbayConfig details:\n%s", json.dumps(config_dict, indent=2, default=str))

	# 2. Tokenamanager instanziieren
	token_manager = EbayTokenManager(config)
	token_manager.get_valid_token()

	# Temporarily invalidate the cache
	# token_manager.invalidate()

	# 3. API-Client instanziieren
	api_client = None
	if EXECUTE_API_CALL or REQUEST_RATE_LIMIT:
		if ENDPOINT and PARAMETERS:
			logger.info("Initializing API client...")
			api_client = EbayApiClient(config, token_manager)
		else:
			logger.warning("ENDPOINT or PARAMETERS not set. Skipping API client initialization.")

	data= call_api(api_client=api_client)
	print(json.dumps(data, indent=4))
	######### Retrieve Call limits #######################
	request_rate_limit(api_client)
