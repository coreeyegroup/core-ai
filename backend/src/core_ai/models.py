"""Private Ollama adapter. Endpoints are administrator configured, never supplied by prompts."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import ipaddress
import os
import re
import time
from urllib.parse import urlsplit
import httpx
from psycopg.types.json import Jsonb
from . import db

def validate_endpoint(value):
    url = urlsplit(value)
    if url.scheme != 'http' or url.username or url.password or url.path not in ('', '/') or url.query or url.fragment:
        raise ValueError('Use http:// followed by a private IPv4 address and port, without a path.')
    try:
        ip = ipaddress.IPv4Address(url.hostname)
        port = url.port or 80
    except (ValueError, TypeError):
        raise ValueError('A private IPv4 address is required.') from None
    allowed = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8')
    if not any(ip in ipaddress.IPv4Network(n) for n in allowed) or not 1 <= port <= 65535:
        raise ValueError('Only private or loopback model endpoints are allowed.')
    return f'http://{ip}:{port}'

def config():
    row = db.query("SELECT value FROM settings WHERE key='inference'", one=True)
    return row['value'] if row else {'endpoint': os.environ.get('CORE_AI_MODEL_URL', 'http://127.0.0.1:11434'), 'model': 'qwen3:4b'}

def configure(endpoint, model):
    endpoint = validate_endpoint(endpoint)
    db.query("INSERT INTO settings(key,value) VALUES ('inference',%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
             (Jsonb({'endpoint': endpoint, 'model': model}),))

def list_models():
    cfg = config()
    with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
        response = client.get(cfg['endpoint'] + '/api/tags')
        response.raise_for_status()
        items = response.json()['models']
        if not isinstance(items, list) or any(not isinstance(item,dict) or not isinstance(item.get('name'),str) for item in items):
            raise ValueError('Invalid model catalog from provider.')
    return {'available': True, 'models': items, 'config': cfg}

def provider_status():
    """Observe this provider without starting inference or exposing endpoint configuration."""
    endpoint = config()['endpoint']
    state = {'state': 'online', 'version': None, 'loaded_models': None}
    with httpx.Client(timeout=2, trust_env=False, follow_redirects=False) as client:
        for route in ('tags', 'version', 'ps'):
            try:
                response = client.get(f'{endpoint}/api/{route}')
                if response.status_code in (429, 503):
                    return {**state, 'state': 'overloaded'}
                response.raise_for_status()
                payload = response.json()
                if route == 'version':
                    version = payload['version']
                    if not isinstance(version, str):
                        raise ValueError('Invalid provider version.')
                    state['version'] = version[:64]
                else:
                    reported = payload['models']
                    if not isinstance(reported, list) or any(not isinstance(item, dict) for item in reported):
                        raise ValueError('Invalid provider model inventory.')
                    if route == 'ps':
                        fields = ('name', 'digest', 'size', 'size_vram', 'context_length')
                        state['loaded_models'] = [{key: value for key, value in item.items()
                            if key in fields and type(value) in (str, int)} for item in reported[:32]]
            except (httpx.RequestError, httpx.InvalidURL):
                if route == 'tags':
                    return {**state, 'state': 'disconnected'}
                state['state'] = 'degraded'
            except (httpx.HTTPStatusError, KeyError, TypeError, ValueError):
                state['state'] = 'degraded'
    return state


@lru_cache(maxsize=256)
def _catalog_capabilities(endpoint, name, digest, window):
    with httpx.Client(timeout=1.0, trust_env=False, follow_redirects=False) as client:
        result = client.post(endpoint + '/api/show', json={'model': name})
        result.raise_for_status()
        capabilities = result.json().get('capabilities')
    return capabilities if isinstance(capabilities, list) else None

def with_capabilities(catalog):
    endpoint = catalog['config']['endpoint']
    window = int(time.monotonic() // 60)
    def enrich(item):
        try:
            capabilities = _catalog_capabilities(endpoint, item['name'], item.get('digest', ''), window)
        except (httpx.HTTPError, ValueError, KeyError):
            capabilities = None
        return {**item, 'capabilities': capabilities}
    items = catalog['models']
    with ThreadPoolExecutor(max_workers=8) as pool:
        checked = list(pool.map(enrich, items[:32]))
    return {**catalog, 'models': checked + items[32:]}


def supports_generation(item):
    capabilities = item.get('capabilities')
    if isinstance(capabilities, list):
        return 'completion' in capabilities
    return not re.search(r'embed|bge-m3', item['name'], re.IGNORECASE)


def supports_embedding(item):
    capabilities = item.get('capabilities')
    if isinstance(capabilities, list):
        return 'embedding' in capabilities
    return bool(re.search(r'embed|bge-m3', item['name'], re.IGNORECASE))


def inspect_model(name):
    if not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,120}',name):raise ValueError('Invalid model name.')
    with httpx.Client(timeout=12,trust_env=False,follow_redirects=False) as client:
        r=client.post(config()['endpoint']+'/api/show',json={'model':name})
        r.raise_for_status();data=r.json()
    return {'model':name,'capabilities':data.get('capabilities',[]),'details':data.get('details',{}),'parameters':data.get('parameters',''),
            'context_windows':{k:v for k,v in data.get('model_info',{}).items() if k.endswith('.context_length')},
            'license':data.get('license','')[:20000]}


def metrics(data,started,*,first_token_at=None):
    result={'duration_ms':round((time.monotonic()-started)*1000)}
    if first_token_at is not None:
        result['first_token_ms'] = round((first_token_at-started)*1000)
    for key in ('eval_count','eval_duration','prompt_eval_count','prompt_eval_duration','load_duration','total_duration'):
        value=data.get(key)
        if isinstance(value,(int,float)) and value>=0:result[key]=value
    if result.get('eval_duration',0)>0 and result.get('eval_count',0)>0:
        result['tokens_per_second']=round(result['eval_count']/(result['eval_duration']/1e9),2)
    return result
