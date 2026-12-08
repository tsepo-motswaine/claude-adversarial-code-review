"""Minimal Ollama client: one chat call that must return JSON matching a schema."""
import base64
import json
import re
import urllib.request
from pathlib import Path


MAX_OUTPUT_TOKENS = 8192  # includes thinking; stops runaway generation instead of hanging the loop


def chat(url: str, model: str, system: str, user: str, schema: dict, num_ctx: int,
         images: list[str] | None = None, think: bool | None = None) -> dict:
    msg = {"role": "user", "content": user}
    if images:
        msg["images"] = [base64.b64encode(Path(p).read_bytes()).decode() for p in images]
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, msg],
        "format": schema,
        "stream": False,
        "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": MAX_OUTPUT_TOKENS},
    }
    if think is not None:
        body["think"] = think
    req = urllib.request.Request(f"{url}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as resp:
        reply = json.loads(resp.read())
    if reply.get("done_reason") == "length":
        raise ValueError(f"{model} hit the {MAX_OUTPUT_TOKENS}-token output limit without finishing")
    return parse_json(reply["message"]["content"])


def parse_json(content: str) -> dict:
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", content, re.S)  # some models wrap JSON in prose or fences
        if not match:
            raise ValueError(f"Model did not return JSON: {content[:300]}")
        return json.loads(match.group(0))
