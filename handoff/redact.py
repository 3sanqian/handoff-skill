"""写入磁盘前的密钥脱敏：事件、共享上下文里形似密钥的内容统一替换成 ***。

只匹配高置信度的密钥形态，避免误伤普通文本（例如 `token=1`、普通英文单词）。
"""
from __future__ import annotations

import re

_ASSIGN = (
    r"(?i)\b([A-Z0-9_]*(?:API_?KEY|ACCESS_?KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|PRIVATE_?KEY)[A-Z0-9_]*)"
    r"([\"']?\s*[:=]\s*[\"']?)([^\s\"',;}{]{8,})"
)

_PATTERNS = [
    # 环境变量 / 配置 / JSON 里的 KEY=value、TOKEN: value
    (re.compile(_ASSIGN), r"\1\2***"),
    # Authorization: Bearer xxx
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\1 ***"),
    # 常见带前缀的 key：sk-xxx（DeepSeek/OpenAI 等）、pk-/rk-/ak-、GitHub、Slack、AWS
    (re.compile(r"\b(sk|pk|rk|ak)-[A-Za-z0-9_-]{12,}"), r"\1-***"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"), r"\1_***"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "xox-***"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA***"),
]


def redact_secrets(text):
    """把字符串里的密钥替换成 ***；非字符串原样返回。"""
    if not isinstance(text, str) or not text:
        return text
    out = text
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    return out
