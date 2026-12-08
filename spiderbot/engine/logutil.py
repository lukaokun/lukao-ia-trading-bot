"""Log JSON em stdout e um anel curto para o painel."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque


class RingLog(logging.Handler):
    def __init__(self, limit: int = 120):
        super().__init__()
        self.lines: deque = deque(maxlen=limit)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:
            msg = record.msg
        item = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "msg": str(msg)[:300],
        }
        with self._lock:
            self.lines.append(item)

    def snapshot(self) -> list:
        with self._lock:
            return list(self.lines)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage()[:500],
        }
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(ring: RingLog | None = None) -> logging.Logger:
    logger = logging.getLogger("spiderbot")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False
    stream = logging.StreamHandler()
    stream.setFormatter(JsonFormatter())
    logger.addHandler(stream)
    if ring is not None:
        logger.addHandler(ring)
    return logger
