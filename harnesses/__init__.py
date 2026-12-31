"""Multi-harness adapters for running the academic-paper-audit skill across CLI agents."""

from .adapters import (
    DEEPSEEK_ANTHROPIC_BASE,
    DEEPSEEK_MODELS,
    DEEPSEEK_OPENAI_BASE,
    DEFAULT_DEEPSEEK_MODEL,
    HARNESS_IDS,
    build_audit_prompt,
    build_harness_command,
    extract_review_json,
    get_deepseek_api_key,
    load_local_env,
    probe_harnesses,
    redact_secrets,
    resolve_python,
    run_harness_audit,
    run_harness_chat,
    validate_review_payload,
)

__all__ = [
    "DEEPSEEK_ANTHROPIC_BASE",
    "DEEPSEEK_MODELS",
    "DEEPSEEK_OPENAI_BASE",
    "DEFAULT_DEEPSEEK_MODEL",
    "HARNESS_IDS",
    "build_audit_prompt",
    "build_harness_command",
    "extract_review_json",
    "get_deepseek_api_key",
    "load_local_env",
    "probe_harnesses",
    "redact_secrets",
    "resolve_python",
    "run_harness_audit",
    "run_harness_chat",
    "validate_review_payload",
]
