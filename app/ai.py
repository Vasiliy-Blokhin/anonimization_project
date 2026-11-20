"""Клиент AI Manager (OpenAI-совместимый API) для смыслового расширения.

Используется для «смысловой нагрузки»: по описанию предметной области
модель предлагает дополнительные термины (синонимы, аббревиатуры,
транслитерации, родственные понятия), которые подмешиваются в список
ключевых слов. Без доступа к ИИ сервис работает в прежнем режиме.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any


class AiError(Exception):
    pass


class AiManagerClient:
    def __init__(self, url: str, password: str = "", model: str = "",
                 timeout: int = 900):
        self.url = (url or "").rstrip("/")
        self.password = password or ""
        self.model = model or ""
        # Модель на GPU обслуживает один запрос за раз: пока идёт чужая
        # генерация, наш запрос молча ждёт в очереди — таймаут щедрый.
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def _headers(self, timeout: int | None = None) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.password:
            headers["Authorization"] = f"Bearer {self.password}"
            headers["X-API-Password"] = self.password
        # Метки «задания» в формате плагина делегирования: без них AI Manager
        # ставит запрос в очередь без таймаутов, и прокси разрывает висящее
        # соединение примерно через 8 минут без ответа.
        wait = str(timeout or self.timeout)
        headers["X-Project"] = "anonimization-service"
        headers["X-Job-Timeout"] = wait
        headers["X-Job-Wait-Timeout"] = wait
        return headers

    def _request(self, path: str, payload: dict | None = None,
                 timeout: int | None = None) -> dict:
        if not self.url:
            raise AiError("Не задан URL AI Manager (вкладка «Параметры поиска» → подключение ИИ)")
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            self.url + path, data=data, headers=self._headers(timeout))
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as res:
                return json.loads(res.read().decode())
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode()[:300]
            except Exception:  # noqa: BLE001
                pass
            raise AiError(f"AI Manager HTTP {exc.code}: {detail or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise AiError(f"AI Manager недоступен: {exc.reason}") from exc
        except Exception as exc:  # noqa: BLE001
            # Обрыв соединения сервером, таймаут чтения, обрыв сети и т.п. —
            # всё сводим к краткому сообщению для пользователя.
            name = type(exc).__name__
            raise AiError(f"AI Manager оборвал соединение ({name}: {exc})") from exc

    def models_info(self) -> list[dict]:
        """Сырые описания моделей (поля id/active и т.п.)."""
        data = self._request("/v1/models", timeout=30)
        models = data.get("data", [])
        return [m for m in models if isinstance(m, dict)]

    def list_models(self) -> list[str]:
        return [m.get("id", "") for m in self.models_info()]

    def active_model(self) -> str:
        """Активная модель менеджера; если неизвестно — первая из списка."""
        try:
            infos = self.models_info()
        except AiError:
            return ""
        for m in infos:
            if m.get("active"):
                return m.get("id", "")
        return infos[0].get("id", "") if infos else ""

    def resolve_model(self) -> str:
        """Модель для запроса: явно заданная, если она активна, иначе активная.

        AI Manager требует поле model в стандартном OpenAI-запросе — без
        него запрос зависает. А запрос к неактивной (выключенной) модели
        тоже стоит в очереди бесконечно, поэтому неактивную заменяем
        на активную из /v1/models."""
        try:
            infos = self.models_info()
        except AiError:
            infos = []
        active = [m.get("id", "") for m in infos if m.get("active")]
        if self.model and (not active or self.model in active):
            return self.model
        if active:
            return active[0]
        if infos:
            return infos[0].get("id", "")
        return self.model

    def chat(self, prompt: str, timeout: int | None = None,
             max_tokens: int | None = None) -> dict:
        """Стандартный OpenAI-запрос chat/completions. Возвращает сырой ответ."""
        payload: dict[str, Any] = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        model = self.resolve_model()
        if model:
            payload["model"] = model
        return self._request("/v1/chat/completions", payload, timeout=timeout)

    def probe(self, timeout: int = 1800) -> dict[str, Any]:
        """Реальная проверка работы модели: короткий запрос, замер времени.

        Промпт минимальный («hi»), чтобы генерация заняла один-два токена:
        проверяем сам факт ответа, а не скорость рассуждения. Проверяет не
        просто доступность /v1/models, а что модель отвечает."""
        t0 = time.time()
        data = self.chat("hi", timeout=timeout)
        latency = time.time() - t0
        choices = data.get("choices", [])
        if not choices:
            raise AiError("AI Manager вернул пустой ответ (choices пуст)")
        return {
            "model": data.get("model") or self.resolve_model(),
            "latency_s": round(latency, 1),
            "reply": (choices[0].get("message", {}) or {}).get("content", "")[:120],
        }

    def expand_terms(self, semantic: str, existing: list[str],
                     limit: int = 30, timeout: int = 2400) -> list[str]:
        """Расширить смысловое описание списком терминов для поиска.

        Таймаут щедрый: AI Manager обслуживает одну модель на GPU, запрос
        может стоять в очереди. Объём ответа ограничен max_tokens, чтобы
        генерация укладывалась в лимит публичного прокси (~8 минут).
        """
        prompt = (
            "Ты помогаешь обезличить проект: по смысловому описанию предметной "
            "области нужно найти все слова, которые могут встречаться в коде и "
            "базе данных как идентификаторы (имена таблиц, полей, переменных, "
            "эндпоинтов, комментариев).\n"
            f"Смысловое описание: {semantic}\n"
            f"Термины, которые уже есть в списке (не повторяй): {', '.join(existing)}\n"
            f"Верни строго JSON-массив строк: термины, синонимы, аббревиатуры, "
            "транслитерации (русские и английские), родственные понятия, имена "
            f"собственные, домены. Не более {limit} коротких терминов — одно слово "
            "или словосочетание без пояснений. Только JSON, без текста вокруг."
        )
        max_tokens = min(1500, 120 + limit * 30)
        data = self.chat(prompt, timeout=timeout, max_tokens=max_tokens)
        choices = data.get("choices", [])
        if not choices:
            raise AiError("AI Manager вернул пустой ответ (choices пуст)")
        text = choices[0].get("message", {}).get("content", "")
        return self._parse_terms(text, existing, limit)

    @staticmethod
    def _parse_terms(text: str, existing: list[str], limit: int) -> list[str]:
        m = re.search(r"\[.*\]", text, re.DOTALL)
        if not m:
            raise AiError(f"ИИ не вернул JSON-массив: {text[:200]}")
        try:
            items = json.loads(m.group(0))
        except json.JSONDecodeError as exc:
            raise AiError(f"ИИ вернул некорректный JSON: {exc}") from exc
        if not isinstance(items, list):
            raise AiError("ИИ вернул не массив")
        seen = {e.strip().lower() for e in existing}
        out: list[str] = []
        for item in items:
            term = str(item).strip().strip('"').strip("'").strip()
            term = " ".join(term.split())
            if not term or len(term) > 60:
                continue
            low = term.lower()
            if low in seen:
                continue
            seen.add(low)
            out.append(term)
            if len(out) >= limit:
                break
        return out
