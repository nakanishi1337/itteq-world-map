"""JSON extraction with OpenRouter Structured Outputs; successful answers only are cached."""
import json
import os
import urllib.error
from .common import digest, read_json, request, write_json

MODEL = 'deepseek/deepseek-v4.1-flash'
URL = 'https://openrouter.ai/api/v1/chat/completions'


class AIUnavailable(Exception):
    pass


def output(response, validator):
    # OpenRouter can report an upstream failure in the body of an HTTP 200 response.
    if not isinstance(response, dict) or response.get('error') or not response.get('choices'):
        raise AIUnavailable('provider_error')
    choice = response['choices'][0]
    if choice.get('error') or choice.get('finish_reason') != 'stop':
        raise AIUnavailable('incomplete_response')
    message = choice['message']
    if message.get('refusal'):
        raise AIUnavailable('model_refusal')
    return validator(json.loads(message['content']))


class OpenRouter:
    def __init__(self, cache, offline=False):
        self.cache = cache
        self.offline = offline
        self.calls = self.hits = 0
        self.usage = {}

    def extract(self, material, prompt, schema, validator, name):
        key = digest([MODEL, prompt, schema, material])
        path = self.cache / (key + '.json')
        cached = read_json(path)
        if cached is not None:
            codes = validator(cached)
            self.hits += 1
            return codes
        if self.offline:
            raise AIUnavailable('offline_cache_miss')
        api_key = os.environ.get('OPENROUTER_API_KEY')
        if not api_key:
            raise AIUnavailable('openrouter_api_key_missing')
        payload = {'model': MODEL,
                   'messages': [{'role': 'system', 'content': prompt},
                                {'role': 'user', 'content': json.dumps(material, ensure_ascii=False)}],
                   'response_format': {'type': 'json_schema', 'json_schema': {
                       'name': name, 'strict': True, 'schema': schema}},
                   # Route only to providers that support the JSON schema.
                   'provider': {'require_parameters': True}}
        self.calls += 1
        try:
            response = json.loads(request(URL, payload, api_key, timeout=180))
            # Failed answers are billed too, so count usage before validation.
            usage = response.get('usage') if isinstance(response, dict) else None
            for metric in ('prompt_tokens', 'completion_tokens', 'cost'):
                value = (usage or {}).get(metric)
                if isinstance(value, (int, float)):
                    self.usage[metric] = self.usage.get(metric, 0) + value
            codes = output(response, validator)
        except urllib.error.HTTPError as error:
            raise AIUnavailable(f'openrouter_http_{error.code}') from None
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise AIUnavailable('openrouter_' + type(error).__name__) from None
        write_json(path, codes)
        return codes
