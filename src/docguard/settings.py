"""Centralized runtime configuration for DocGuard."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from docguard.domain.models import AgentBackend


PROJECT_ROOT = Path(__file__).resolve().parents[2]


# 读取环境变量并去除两端空白，缺失时使用默认配置。
def _env(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


# 将常见的真值字符串转换为布尔开关。
def _enabled(name: str, default: bool = False) -> bool:
    return _env(name, str(default)).lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Environment-specific configuration with portable application defaults."""

    database_path: Path
    log_level: str
    log_file: Path
    log_retention_days: int
    result_write_root: Path
    upload_write_root: Path
    upload_max_bytes: int
    skill_root: Path
    soffice: str | None
    adk_model: str
    adk_timeout_seconds: float
    adk_session_db: Path
    adk_web_port: int
    qwen_api_key: str | None
    qwen_base_url: str
    qwen_vision_model: str
    action_chain_export_enabled: bool
    default_agent_backend: AgentBackend
    runtime_routes_path: Path
    dsh_home: str | None
    dsh_provider: str
    dsh_model: str
    dsh_profile: str
    dsh_max_tokens: int
    dsh_skill_set_root: Path

    # 汇总环境变量和默认值，构建应用运行配置。
    @classmethod
    def from_environment(cls) -> "Settings":
        # This also makes command-line tools and tests read the same .env as the ASGI app.
        load_dotenv(PROJECT_ROOT / ".env")
        runtime_root = PROJECT_ROOT / "data"
        adk_session_db = Path(
            _env("DOCGUARD_ADK_SESSION_DB", "data/adk-sessions.db")
        ).expanduser()
        return cls(
            database_path=Path(_env("DOCGUARD_DATABASE_PATH", str(runtime_root / "docguard.sqlite3"))),
            log_level=_env("DOCGUARD_LOG_LEVEL", "INFO"),
            log_file=Path(_env("DOCGUARD_LOG_FILE", str(PROJECT_ROOT / "logs" / "docguard.log"))),
            log_retention_days=int(_env("DOCGUARD_LOG_RETENTION_DAYS", "14")),
            result_write_root=Path(_env("DOCGUARD_RESULT_WRITE_ROOT", str(runtime_root / "results"))),
            upload_write_root=Path(_env("DOCGUARD_UPLOAD_WRITE_ROOT", str(runtime_root / "uploads"))),
            upload_max_bytes=int(_env("DOCGUARD_UPLOAD_MAX_BYTES", str(100 * 1024 * 1024))),
            skill_root=Path(_env("DOCGUARD_SKILL_ROOT", str(PROJECT_ROOT))),
            soffice=_env("DOCGUARD_SOFFICE", "") or None,
            adk_model=_env("DOCGUARD_ADK_MODEL", "deepseek/deepseek-v4-flash"),
            adk_timeout_seconds=float(_env("DOCGUARD_ADK_TIMEOUT_SECONDS", "900")),
            adk_session_db=(PROJECT_ROOT / adk_session_db).resolve(),
            adk_web_port=int(_env("DOCGUARD_ADK_WEB_PORT", "8001")),
            qwen_api_key=os.getenv("DASHSCOPE_API_KEY") or None,
            qwen_base_url=_env("DOCGUARD_QWEN_BASE_URL", "https://llm-qk9l4nr6p8kz0huk.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"),
            qwen_vision_model=_env("DOCGUARD_QWEN_VISION_MODEL", "qwen3.7-flash"),
            action_chain_export_enabled=_enabled("DOCGUARD_ACTION_CHAIN_EXPORT_ENABLED"),
            default_agent_backend=AgentBackend(_env("DOCGUARD_DEFAULT_AGENT_BACKEND", "openclaw")),
            runtime_routes_path=Path(
                _env("DOCGUARD_RUNTIME_ROUTES_PATH", str(PROJECT_ROOT / "deploy" / "runtime-routes.json"))
            ),
            dsh_home=os.getenv("DOCGUARD_DSH_HOME"),
            dsh_provider=_env("DOCGUARD_DSH_PROVIDER", "deepseek-official"),
            dsh_model=_env("DOCGUARD_DSH_MODEL", "deepseek-v4-flash"),
            dsh_profile=_env("DOCGUARD_DSH_PROFILE", "sdk"),
            dsh_max_tokens=int(_env("DOCGUARD_DSH_MAX_TOKENS", "49152")),
            dsh_skill_set_root=Path(
                _env("DOCGUARD_DSH_SKILL_SET_ROOT", str(PROJECT_ROOT / "agent-skill-sets"))
            ),
        )
