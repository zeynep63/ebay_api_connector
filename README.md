# ebay-api-connector

Reusable, proxy-aware, and self-healing eBay API client with managed OAuth2 authentication.

## Features

- **OAuth2 Client Credentials**: Automatic token fetching, caching, and refresh
- **Proxy Support**: HTTP/HTTPS proxy with credential masking in logs
- **Self-Healing**: Automatic retry on 401 (token refresh) and configurable retries on network errors
- **Thread-Safe**: Token manager uses locks to prevent concurrent token fetches
- **TLS Security**: Certificate verification enforced throughout
- **Trading & REST APIs**: Support for both eBay API types

## Installation

Install directly from GitHub via `pip`:

```bash
pip install git+https://github.com/zeynep63/ebay_api_connector.git@v0.1.0
```

Or clone and install locally:

```bash
git clone https://github.com/zeynep63/ebay_api_connector.git
cd ebay_api_connector
pip install -e .
```

## Quickstart

```python
import os
from ebay_connector import EbayApiClient, EbayConfig, EbayTokenManager

# 1. Configure credentials
config = EbayConfig(
    client_id=os.environ["EBAY_CLIENT_ID"],
    client_secret=os.environ["EBAY_CLIENT_SECRET"],
    environment="SANDBOX",  # "SANDBOX" or "PRODUCTION"
)

# 2. Initialize token manager and client
token_manager = EbayTokenManager(config=config)
client = EbayApiClient(config=config, token_manager=token_manager)

# 3. Perform an API call (handles token acquisition and 401 retries)
results = client.request(
    method="GET",
    endpoint="/buy/browse/v1/item_summary/search",
    params={"q": "laptop", "limit": 5},
)
print(results)
```

## Configuration

The `EbayConfig` class supports:

- `client_id`: eBay application client ID
- `client_secret`: eBay application client secret
- `environment`: `"SANDBOX"` or `"PRODUCTION"`
- `cache_path`: Token cache file location (default: `~/.cache/ebay_token_cache.json`)
- `proxy_url`: Optional HTTP/HTTPS proxy URL

All parameters can be loaded from environment variables. See `.env` files in `.cred/` directory.

## Running Tests

Install development dependencies and run tests:

```bash
pip install -e ".[dev]"
pytest tests/
```

## Examples

See the `examples/` directory for usage examples:

- `rate_limit_inquiry.py`: Example of rate limit handling

## License

MIT License - see [LICENSE](LICENSE) file for details.
