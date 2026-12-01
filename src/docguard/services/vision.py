"""Provider-neutral visual understanding and durable response caching."""
from __future__ import annotations

from contextlib import closing
import base64
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from docguard.settings import Settings
from docguard.services.sqlite import connect_existing_database


@dataclass(frozen=True)
class VisionResponse:
    adapter_id: str
    model: str
    raw_response: str


class VisionAdapter(Protocol):
    adapter_id: str
    model: str

    # 约定视觉适配器接收图片和提示词并返回分析结果。
    def describe(self, image: bytes, prompt: str, *, media_type: str = "image/png") -> VisionResponse: ...


class QwenVisionAdapter:
    """Qwen via Alibaba Model Studio's OpenAI-compatible Chat API."""

    adapter_id = "qwen-openai-compatible"

    # 配置 Qwen 视觉模型的认证、接口地址和模型标识。
    def __init__(self, *, api_key: str | None = None, base_url: str | None = None, model: str | None = None) -> None:
        settings = Settings.from_environment()
        self.api_key = api_key or settings.qwen_api_key
        self.base_url = base_url or settings.qwen_base_url
        self.model = model or settings.qwen_vision_model

    # 将图片和提示词提交给 Qwen，保留供缓存和工具读取的响应。
    def describe(self, image: bytes, prompt: str, *, media_type: str = "image/png") -> VisionResponse:
        if not self.api_key:
            raise RuntimeError("DASHSCOPE_API_KEY is required for Qwen visual review")
        from openai import OpenAI

        image_url = f"data:{media_type};base64," + base64.b64encode(image).decode("ascii")
        response = OpenAI(api_key=self.api_key, base_url=self.base_url).chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": image_url}},
                {"type": "text", "text": prompt},
            ]}],
            extra_body={"enable_thinking": True},
        )
        content = response.choices[0].message.content
        if not content:
            raise RuntimeError("Qwen returned no visual response content")
        # Keep the provider envelope for traceability while preserving the
        # model's original visible content without a second parsing step.
        raw = json.dumps({"content": content, "provider_response": response.model_dump(mode="json")}, ensure_ascii=False)
        return VisionResponse(self.adapter_id, self.model, raw)


class VisionResponseCache:
    # 绑定存放视觉响应缓存的 SQLite 文件。
    def __init__(self, database_path: Path | str) -> None:
        self.database_path = Path(database_path)

    # 根据环境配置打开视觉响应缓存。
    @classmethod
    def from_environment(cls) -> "VisionResponseCache":
        return cls(Settings.from_environment().database_path)

    # 按图片、提示词和模型查找缓存，未命中时调用视觉适配器。
    def get_or_create(self, image: bytes, prompt: str, adapter: VisionAdapter, *, media_type: str = "image/png") -> tuple[VisionResponse, bool]:
        image_sha256 = hashlib.sha256(image).hexdigest()
        prompt_sha256 = hashlib.sha256(prompt.encode()).hexdigest()
        # 图片相同时仍需区分提示词、适配器和模型，避免复用其他配置的分析结果。
        cache_key = hashlib.sha256(f"{image_sha256}:{prompt_sha256}:{adapter.adapter_id}:{adapter.model}".encode()).hexdigest()
        with closing(self._connect()) as connection, connection:
            row = connection.execute("SELECT raw_response FROM vision_response_cache WHERE cache_key = ?", (cache_key,)).fetchone()
            if row:
                return VisionResponse(adapter.adapter_id, adapter.model, row["raw_response"]), True
        response = adapter.describe(image, prompt, media_type=media_type)
        with closing(self._connect()) as connection, connection:
            connection.execute("INSERT OR IGNORE INTO vision_response_cache VALUES (?, ?, ?, ?, ?, ?, ?)", (cache_key, image_sha256, prompt_sha256, response.adapter_id, response.model, response.raw_response, datetime.now(timezone.utc).isoformat()))
        return response, False

    # 连接已初始化的 SQLite 视觉缓存库。
    def _connect(self) -> sqlite3.Connection:
        connection = connect_existing_database(self.database_path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection
