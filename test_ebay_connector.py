import os
import logging, sys
import json
from dotenv import load_dotenv

from rate_limit_inquiry import rate_limit

# Configure logging centrally at the application entry point
logging.basicConfig(
	stream=sys.stdout,
	level=logging.DEBUG,
	format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

logger = logging.getLogger(__name__)

from ebay_connector.config import EbayConfig, EBAY_ENV, prd_env_path, sbx_env_path, proxy_env_path,build_proxy_url_from_env, redact_proxy_credentials
from ebay_connector.api_client import EbayApiClient
from ebay_connector.token_manager import EbayTokenManager

# 1. Konfiguration initialisieren
# (hier Sandbox + optionaler VPS-Proxy)
# EBAY_ENV = "PRODUCTION"

load_dotenv(prd_env_path) if EBAY_ENV == "PRODUCTION" else load_dotenv(sbx_env_path)
is_proxy_loaded= load_dotenv(proxy_env_path) # load proxy configuration

config = EbayConfig(
	client_id=os.getenv("APPID") or "",
	client_secret=os.getenv("CERTID") or "",
	redirect_uri=os.getenv("REDIRECTURI") or "",
	proxy_url=build_proxy_url_from_env() if is_proxy_loaded else None,
	environment=EBAY_ENV  # type: ignore # if EBAY_ENV is guaranteed valid
)

logger.info(f"Configuration {EBAY_ENV} loaded.")

# 2. Tokenamanager instanziieren
token_manager= EbayTokenManager(config)

# Temporarily invalidate the cache
# token_manager.invalidate()

# 3. API-Client instanziieren
api_client = EbayApiClient(config, token_manager)

# 4. Einen echten API-Call machen
# (Beispiel: Browse Api - Items suchen)
try:
	# Sucht nach "iPhone" in der Sandbox
	endpoint= "/buy/browse/v1/item_summary/search"
	parameters = {"q": "iPhone", "limit": 3}
	result= api_client.request(
		method= "GET",
		endpoint= endpoint,
		params=parameters
	)
	logger.info("API-Antwort erfolgreich erhalten!")
	'''
	Write to file instead:
	with open("filename.json", "w") as write_file:
	json.dump(data, write_file, indent=4)
	'''
	print(json.dumps(result, indent=4))
except Exception as e:
	safe_message= redact_proxy_credentials(e,config.proxy_url)
	print(f"Fehlermeldung: {safe_message}")

######### Retrieve Call limits #######################
RATE_LIMIT= False

if RATE_LIMIT:
	rate_limit_endpoint = "/developer/analytics/v1_beta/rate_limit/"
	rate_limit_params = {
		"api_context": "buy",
		"api_name": "browse"
	}
	rate_limit_data= rate_limit(
		api_client,
		rate_limit_endpoint,
		EbayConfig,
		rate_limit_params
	)
	print(json.dumps(rate_limit_data, indent=4))


