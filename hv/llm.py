from __future__ import annotations

import json
import re

import requests

from . import store


class LLMError(RuntimeError):
    pass


def get_cfg() -> dict:
    return store.load_settings().get("llm", {})


def is_configured() -> bool:
    cfg = get_cfg()
    return bool(cfg.get("api_key") and cfg.get("base_url") and cfg.get("model"))


def chat(messages: list, temperature: float = 0.3, max_tokens: int = 2400, timeout: int = 120) -> str:
    cfg = get_cfg()
    if not is_configured():
        raise LLMError("尚未配置大模型 API Key，请先到「系统设置 → 大模型接入」填写。")
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}
    last_err = None
    for _ in range(2):
        try:
            r = requests.post(url, json=payload, headers=headers, timeout=timeout)
            if r.status_code >= 400:
                raise LLMError(f"大模型接口返回 {r.status_code}: {r.text[:300]}")
            data = r.json()
            content = data["choices"][0]["message"].get("content") or ""
            return content.strip()
        except LLMError:
            raise
        except Exception as e:  # noqa: BLE001
            last_err = e
    raise LLMError(f"大模型请求失败: {last_err}")


def extract_json(text: str):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    start = text.find("[")
    end = text.rfind("]")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    raise LLMError("大模型返回内容不是合法 JSON")


def chat_json(system: str, user: str, temperature: float = 0.2, max_tokens: int = 2400):
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    content = chat(msgs, temperature=temperature, max_tokens=max_tokens)
    try:
        return extract_json(content)
    except LLMError:
        if max_tokens >= 8000:
            raise
        content = chat(msgs, temperature=temperature, max_tokens=8000)
        return extract_json(content)


def test_connection() -> dict:
    import time
    t0 = time.time()
    try:
        reply = chat([{"role": "user", "content": "只回复两个字：正常"}], max_tokens=256, timeout=30)
        return {"ok": True, "reply": reply[:60] or "连接正常", "ms": int((time.time() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}