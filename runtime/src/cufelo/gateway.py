"""OpenAI-compatible image API; secrets only from the process environment."""
import base64
import json
import mimetypes
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from .progress import emit


class APIError(RuntimeError):
    pass


def completion(config, prompt, image_path=None, user_text=None, response_schema=None):
    if os.environ.get('DSH_MODEL_URL'):
        from .storage import ROOT
        prompt+='\n\n'+(ROOT/'prompts/reader-language-zh.md').read_text(encoding='utf-8')
        emit(phase='waiting',detail='等待 DSH DeepSeek 返回',request_started_at=time.time())
        payload = {'prompt': prompt, 'text': user_text or '请返回约定JSON',
                   'image': image_path is not None, 'max_tokens': config.get('max_output_tokens',8192),
                   'enable_thinking': config.get('enable_thinking')}
        if image_path is not None:
            payload['image']={'data':base64.b64encode(image_path.read_bytes()).decode(),
                              'mediaType':mimetypes.guess_type(image_path.name)[0] or 'image/png','name':image_path.name}
        if response_schema:
            payload['prompt'] += '\n输出JSON须符合：'+json.dumps(response_schema,ensure_ascii=False)
        request=urllib.request.Request(os.environ['DSH_MODEL_URL'],data=json.dumps(payload).encode(),
            headers={'Content-Type':'application/json','Authorization':'Bearer '+os.environ['DSH_MODEL_TOKEN']})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=config.get('timeout_seconds',600)) as response:
                return json.load(response),0
        except urllib.error.HTTPError as exc:
            raise APIError(json.loads(exc.read()).get('error','DSH调用失败')) from None
        except (OSError,ValueError) as exc:
            raise APIError('DSH DeepSeek调用失败：'+str(exc)) from None
    if os.environ.get('RESEARCH_DSH_ONLY') == '1':
        raise APIError('DSH模型连接不可用，禁止回退到其他模型')
    base = config["base_url"].rstrip("/")
    host = urlparse(base)
    if host.scheme not in ("http", "https") or not host.hostname:
        raise ValueError("Invalid API URL")
    key = os.environ.get(config["api_key_env"], "") if config.get("requires_key", True) else ""
    if config.get("requires_key", True) and not key:
        raise APIError("Missing environment variable: " + config["api_key_env"])
    if key and host.scheme != "https":
        raise APIError("Refusing to send a credential over HTTP; campus route expects no key")
    content = [{"type":"text","text":user_text or "请分析任务数据，严格返回约定 JSON。"}]
    if image_path is not None:
        data = image_path.read_bytes()
        if len(data) > config["max_image_bytes"]:
            raise ValueError("Image exceeds configured byte limit")
        mime = mimetypes.guess_type(image_path.name)[0]
        content.append({"type":"image_url","image_url":{"url":f"data:{mime};base64,"+base64.b64encode(data).decode()}})
    body = {"model": config["model"], "temperature": 0,
            "max_tokens": config["max_output_tokens"], "stream": False,
            "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": content}]}
    if "enable_thinking" in config:
        body["chat_template_kwargs"]={"enable_thinking":config["enable_thinking"]}
    if response_schema is not None:
        # The gateway grammar cannot enforce uniqueness; the local schema still does.
        def grammar_schema(value):
            if isinstance(value,dict):return {k:grammar_schema(v) for k,v in value.items() if k!='uniqueItems'}
            if isinstance(value,list):return [grammar_schema(v) for v in value]
            return value
        body['response_format']={'type':'json_schema','json_schema':{'name':'cufelo_candidate','strict':True,'schema':grammar_schema(response_schema)}}
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode(), headers=headers)
    for attempt in range(config["retries"] + 1):
        emit(phase='waiting',network_attempt=attempt+1,timeout_seconds=config['timeout_seconds'],request_started_at=time.time(),detail='等待千问返回' if attempt==0 else '接口暂未返回，正在重试')
        phase = "connecting or waiting for response headers"
        try:
            # No redirects: never forward credentials to a different destination.
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None
            handlers = [NoRedirect]
            if config.get("use_system_proxy", True) is False:
                handlers.append(urllib.request.ProxyHandler({}))
            with urllib.request.build_opener(*handlers).open(request, timeout=config["timeout_seconds"]) as response:
                emit(phase='receiving',detail='已连接接口，正在接收回复')
                phase = "reading response body"
                result = json.load(response)
            if key and key in json.dumps(result):
                raise APIError("Response contained credential; discarded")
            return result, attempt
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == config["retries"]:
                diagnostic="response body withheld"
                if exc.code==400:
                    try:
                        error=json.loads(exc.read(8192)).get("error",{})
                        message=error.get("message","") if isinstance(error,dict) else ""
                        if isinstance(message,str) and (not key or key not in message):
                            diagnostic=message[:500]
                    except (ValueError,OSError):
                        pass
                raise APIError(f"HTTP {exc.code}; {diagnostic}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == config["retries"]:
                reason = getattr(exc, "reason", exc)
                # Report only exception type and stage, never request headers or credentials.
                raise APIError("API transport failed: " + type(reason).__name__ + "; " + phase +
                               "; timeout=" + str(config["timeout_seconds"]) + "s") from None
        time.sleep(min(2**attempt, 8))


def parse_content(response):
    content = response["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise ValueError("Expected textual JSON content")
    text = content.strip()
    if text.startswith("```json") and text.endswith("```"):
        text = text[7:-3].strip()
    return json.loads(text)
