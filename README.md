# ebay-api-connector

Reusable, proxy-aware, and self-healing eBay API client with managed OAuth2 authentication.

## Features

- **OAuth2 Client Credentials**: Automatic token fetching, caching, and refresh
- **Multi-Process Safe Caching**: Uses `filelock` to ensure safe token cache updates across multiple concurrent processes or threads
- **Proxy Support**: HTTP/HTTPS proxy with credential masking in logs
- **Self-Healing**: Automatic retry on 401 (token refresh) and configurable retries on network errors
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
	client_id=os.environ["APPID"],
	client_secret=os.environ["CERTID"],
	environment="SANDBOX",  # "SANDBOX" or "PRODUCTION"
	redirect_uri=os.environ.get("REDIRECTURI"), # or None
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
- `cache_path`: Token cache file location (default: `<base_dir>/.cache/ebay_token_cache.json` from `config.yaml` or customized via `EBAY_TOKEN_CACHE`)
- `proxy_url`: Optional HTTP/HTTPS proxy URL

### Environment Files & Credentials (`.cred` & `.cache`)

> ⚠️ **Security Best Practice**: Keep credential and cache files **outside** your public web root / repository directory (or ensure they are strictly excluded via `.gitignore`) so secrets are never accidentally exposed.

Templates for environment configuration files are provided in the `.cred/` directory:
- `.cred/.env.production.example` → Copy to `.cred/.env.production` (or set `EBAY_PRD_ENV`)
- `.cred/.env.sandbox.example` → Copy to `.cred/.env.sandbox` (or set `EBAY_SBX_ENV`)
- `.cred/.env.proxy.example` → Copy to `.cred/.env.proxy` (or set `PROXY_ENV`)

### Configuration Discovery & Customizing Paths

By default, `config.py` looks for `config.yaml` (or `configuration/config.yaml`) in this order unless `EBAY_CONFIG` is set:

1. Current working directory (`cwd`)
2. Project root directory
3. User home directory (`~/.ebay_api/config.yaml` or `~/config.yaml`)

Relative paths for `.cache/` and `.cred/` in `config.yaml` are resolved against the derived base directory (or `EBAY_PROJECT_ROOT` if set). You can also override individual paths via environment variables:

1. **Config & project root**:
   - Set `EBAY_CONFIG=/absolute/path/to/config.yaml`
   - Set `EBAY_PROJECT_ROOT=/absolute/path/to/project_root`
2. **Credentials paths**:
   - Set `EBAY_PRD_ENV=/absolute/path/to/.env.production`
   - Set `EBAY_SBX_ENV=/absolute/path/to/.env.sandbox`
   - Set `PROXY_ENV=/absolute/path/to/.env.proxy`
3. **Token cache path**:
   - Set `EBAY_TOKEN_CACHE=/absolute/path/to/ebay_token_cache.json`
   - Or pass `cache_path` directly when initializing `EbayTokenManager`.

## Running Tests

Install development dependencies and run tests:

```bash
pip install -e ".[dev]"
pytest tests/
```

## Examples

See the `examples/` directory for usage examples:

- `rate_limit_inquiry.py`: Example of rate limit handling and multi-process/thread-safe token caching via `filelock`.

## License

MIT License - see [LICENSE](LICENSE) file for details.
