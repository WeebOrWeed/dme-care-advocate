"""OpenAI-compatible chat calls. Primary is the Atlas model server; Z.AI is the fallback."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def load_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip())


def _candidates() -> list[tuple[str, str, str, str]]:
    load_env()
    rows = []
    if os.environ.get("ZAI_API_KEY") and os.environ.get("ZAI_BASE_URL"):
        rows.append((os.environ["ZAI_API_KEY"], os.environ["ZAI_BASE_URL"], os.environ.get("GLM_MODEL", "qwen3:14b"), "local"))
    if os.environ.get("ZAI_API_KEY_FALLBACK") and os.environ.get("ZAI_FALLBACK_BASE_URL"):
        rows.append(
            (
                os.environ["ZAI_API_KEY_FALLBACK"],
                os.environ["ZAI_FALLBACK_BASE_URL"],
                os.environ.get("GLM_FALLBACK_MODEL", "glm-4.7"),
                "cloud",
            )
        )
    if not rows:
        raise RuntimeError("No model credentials are configured")
    return rows


def _clean(content: str) -> str:
    text = content.strip()
    if "</think>" in text:
        text = text.split("</think>", 1)[-1].strip()
    return text


async def chat(system: str, user: str, *, json_mode: bool = False, max_tokens: int = 240) -> str:
    last_error = "no attempt"
    async with httpx.AsyncClient(timeout=60) as client:
        for key, base, model, provider in _candidates():
            for _attempt in range(2):
                messages = [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user if provider == "cloud" else f"{user}\n/no_think"},
                ]
                body: dict = {
                    "model": model,
                    "messages": messages,
                    "temperature": 0,
                    "max_tokens": max_tokens,
                }
                if json_mode:
                    body["response_format"] = {"type": "json_object"}
                if provider == "local":
                    body["think"] = False
                else:
                    body["thinking"] = {"type": "disabled"}
                try:
                    response = await client.post(
                        f"{base.rstrip('/')}/chat/completions",
                        json=body,
                        headers={"Authorization": f"Bearer {key}"},
                    )
                except httpx.HTTPError as exc:
                    last_error = f"{provider} transport: {exc}"
                    break
                if response.status_code != 200:
                    last_error = f"{provider} http {response.status_code}"
                    break
                message = response.json()["choices"][0]["message"]
                content = _clean(message.get("content") or "")
                if not content:
                    last_error = f"{provider} empty content"
                    continue
                if json_mode:
                    try:
                        parse_json(content)
                    except (ValueError, json.JSONDecodeError):
                        last_error = f"{provider} non-json"
                        continue
                return content
    raise RuntimeError(last_error)


def parse_json(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0]
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    return json.loads(text)
