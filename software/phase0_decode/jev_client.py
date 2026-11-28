"""Minimal client for TypeSafe Jev through Vercel's AI Gateway.

Every request is cached on disk (JSONL keyed by a hash of the payload) so reruns
and permutation nulls replay without new API calls.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import threading
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_URL = "https://ai-gateway.vercel.sh/typesafe/v1/systemone"
DEFAULT_MODEL = "typesafe-ai/jev"
DEFAULT_CACHE = PROJECT_ROOT / "results" / "phase-0" / "runs" / "_jev_cache.jsonl"
RETRY_STATUSES = {429, 500, 502, 503, 504, 529}


class JevError(RuntimeError):
    pass


class JevClient:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        cache_path: Path | None = DEFAULT_CACHE,
        timeout: float = 15.0,
        max_attempts: int = 10,
    ):
        load_dotenv(PROJECT_ROOT / "software" / ".env")
        self.api_key = os.environ.get("AI_GATEWAY_API_KEY")
        if not self.api_key:
            raise JevError("AI_GATEWAY_API_KEY not found in software/.env or environment")
        self.model = model
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
        )
        self.cache_path = Path(cache_path) if cache_path else None
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.stats = {"calls": 0, "cache_hits": 0, "retries": 0, "input_tokens": 0, "latencies": []}
        if self.cache_path and self.cache_path.exists():
            with self.cache_path.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    self._cache[row["key"]] = row["response"]

    @staticmethod
    def _key(payload: dict) -> str:
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def system_one(self, state, questions: dict) -> dict:
        payload = {"model": self.model, "state": state, "questions": questions}
        key = self._key(payload)
        with self._lock:
            if key in self._cache:
                self.stats["cache_hits"] += 1
                return self._cache[key]

        response = self._post(payload)
        with self._lock:
            self._cache[key] = response
            if self.cache_path:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                with self.cache_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"key": key, "response": response}, ensure_ascii=False) + "\n")
        return response

    def _post(self, payload: dict) -> dict:
        last_error = None
        for attempt in range(self.max_attempts):
            started = time.perf_counter()
            try:
                r = self.session.post(GATEWAY_URL, json=payload, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
            else:
                elapsed = time.perf_counter() - started
                if r.status_code == 200:
                    raw = r.json()
                    usage = raw.get("usage") or {}
                    routing = ((raw.get("provider_metadata") or {}).get("gateway") or {}).get("routing") or {}
                    with self._lock:
                        self.stats["calls"] += 1
                        self.stats["input_tokens"] += int(usage.get("input_tokens") or 0)
                        self.stats["latencies"].append(elapsed)
                    return {
                        "model": raw.get("model"),
                        "provider": routing.get("finalProvider"),
                        "answers": raw["answers"],
                        "usage": usage,
                        "latency_s": round(elapsed, 4),
                    }
                if r.status_code not in RETRY_STATUSES:
                    raise JevError(f"HTTP {r.status_code}: {r.text[:500]}")
                last_error = JevError(f"HTTP {r.status_code}: {r.text[:200]}")
                with self._lock:
                    self.stats["retries"] += 1
                retry_after = r.headers.get("retry-after")
                if retry_after:
                    try:
                        time.sleep(float(retry_after))
                        continue
                    except ValueError:
                        pass
            time.sleep(min(60.0, (2**attempt) * 0.5) + random.random() * 0.5)
        raise JevError(f"giving up after {self.max_attempts} attempts: {last_error}")

    def summary(self) -> dict:
        lat = sorted(self.stats["latencies"])

        def pct(p):
            if not lat:
                return None
            return round(lat[min(len(lat) - 1, int(round(p * (len(lat) - 1))))], 4)

        return {
            "api_calls": self.stats["calls"],
            "cache_hits": self.stats["cache_hits"],
            "retries": self.stats["retries"],
            "input_tokens": self.stats["input_tokens"],
            "est_cost_usd": round(self.stats["input_tokens"] * 0.042 / 1e6, 5),
            "latency_p50_s": pct(0.5),
            "latency_p95_s": pct(0.95),
        }
