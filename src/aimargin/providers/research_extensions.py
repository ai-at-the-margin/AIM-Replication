"""Optional Gemini, Qwen and Grok adapters; no paid SDK dependency.

Missing tool usage is unknown, never silently a zero bill. Raw envelopes retain
provider metadata for later billing reconciliation.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from .base import NormalisedResponse, ProviderAdapter, ToolEvent, merge_extra
from .chat_completions import ChatCompletionsAdapter
from .native_search import normalise_native_search


class GeminiAdapter(ProviderAdapter):
    provider = "gemini"

    def headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key or "", "Content-Type": "application/json"}

    async def list_models(self) -> list[str]:
        ids = []
        token = None
        while True:
            url = self.base_url + "/models?pageSize=1000"
            if token:
                from urllib.parse import quote

                url += "&pageToken=" + quote(token, safe="")
            response = await self.transport.request("GET", url, self.headers())
            body = response.json or {}
            for row in body.get("models", []):
                if "generateContent" in row.get("supportedGenerationMethods", []):
                    ids.append(str(row["name"]).removeprefix("models/"))
            token = body.get("nextPageToken")
            if not token:
                return ids

    def build_request(self, prompt_text: str, model_id: str, search_enabled: bool,
                      params: dict[str, Any] | None = None) -> dict[str, Any]:
        generation = dict(self.config.experiment["request"].get(self.provider, {}))
        merge_extra(generation, self.config.model(model_id).get("request_extra"))
        merge_extra(generation, (params or {}).get("request_extra"))
        request = {"model": model_id, "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
                   "generationConfig": generation}
        if search_enabled:
            request["tools"] = [{"google_search": {}}]
        return request

    async def send(self, request: dict[str, Any]) -> dict[str, Any]:
        from urllib.parse import quote

        body = dict(request)
        model = body.pop("model")
        response = await self.transport.request(
            "POST", self.base_url + "/models/" + quote(model, safe="-.") + ":generateContent",
            self.headers(), body,
        )
        return {"provider": self.provider, "responses": [response.json], "http_status": response.status,
                "search_enabled": "tools" in request, "model_requested": model}

    def normalise(self, raw: dict[str, Any]) -> NormalisedResponse:
        body = raw["responses"][-1]
        candidates = body.get("candidates") or []
        candidate = candidates[0] if candidates else {}
        final = []
        thoughts = []
        for part in (candidate.get("content") or {}).get("parts", []):
            if part.get("text"):
                if part.get("thought"):
                    thoughts.append(part["text"])
                else:
                    final.append(part["text"])
        stop = candidate.get("finishReason") or (body.get("promptFeedback") or {}).get("blockReason")
        metadata = candidate.get("groundingMetadata") or {}
        queries = metadata.get("webSearchQueries") or []
        urls = []
        for chunk in metadata.get("groundingChunks", []):
            uri = (chunk.get("web") or {}).get("uri")
            if uri and uri not in urls:
                urls.append(uri)
        events = []
        for query in queries:
            events.append(ToolEvent(len(events), "google_search", query_text=query,
                                    query_visible=True, result_urls=urls or None, action_type="search"))
        enabled = bool(raw.get("search_enabled"))
        if urls and not events:
            events.append(ToolEvent(0, "google_search", result_urls=urls, action_type="search"))
        invoked = True if events else None if enabled else False
        count = len(queries) if queries else None if enabled else 0
        usage = body.get("usageMetadata") or {}
        output = usage.get("candidatesTokenCount")
        reasoning = usage.get("thoughtsTokenCount")
        # Gemini's candidate tokens exclude thinking; both are billed as output.
        if output is not None:
            output += reasoning or 0
        elif reasoning is not None:
            output = reasoning
        return NormalisedResponse(
            final_text="\n".join(final), reasoning_text="\n".join(thoughts), tool_events=events,
            search_count=count, search_invoked=invoked,
            input_tokens=(usage["promptTokenCount"] + (usage.get("toolUsePromptTokenCount") or 0))
            if "promptTokenCount" in usage else None,
            output_tokens=output, reasoning_tokens=reasoning, model_returned=body.get("modelVersion"),
            stop_reason="max_tokens" if stop == "MAX_TOKENS" else stop,
            refusal_flag=stop in ("SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "RECITATION", "OTHER"),
            notes=["Google query count is observable usage, not an invoice; absent grounding is unknown.",
                   "Output includes thoughtsTokenCount; free search allowances are not assumed."],
        )


def _responses_usage(raw: dict[str, Any], provider: str) -> NormalisedResponse:
    result = normalise_native_search(raw, provider)
    body = raw["responses"][-1]
    usage = body.get("usage") or {}
    count = None
    if provider == "qwen":
        count = ((body.get("tool_usage") or {}).get("web_search") or {}).get("num_requests")
        if count is None:
            count = ((usage.get("x_tools") or {}).get("web_search") or {}).get("count")
            if count is not None:
                result.notes.append("Qwen count is detected search intent, not guaranteed billable retrieval.")
    else:
        tool_usage = body.get("server_side_tool_usage") or usage.get("server_side_tool_usage") or {}
        if "SERVER_SIDE_TOOL_WEB_SEARCH" in tool_usage:
            count = tool_usage["SERVER_SIDE_TOOL_WEB_SEARCH"]
        elif "web_search" in tool_usage:
            count = tool_usage["web_search"]
        elif usage.get("num_server_side_tools_used") is not None:
            # Only web_search is enabled by this adapter, never X/code/image tools.
            count = usage["num_server_side_tools_used"]
            result.notes.append("Grok aggregate server-tool count; only web_search was enabled.")
        if result.input_tokens is None and usage.get("prompt_tokens") is not None:
            result = replace(result, input_tokens=usage["prompt_tokens"])
        if result.output_tokens is None and usage.get("completion_tokens") is not None:
            reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
            result = replace(result, output_tokens=usage["completion_tokens"] + (reasoning or 0),
                             reasoning_tokens=reasoning)
    citations = []
    for item in body.get("output") or []:
        for part in item.get("content") or []:
            for annotation in part.get("annotations") or []:
                url = annotation.get("url")
                if url and url not in citations:
                    citations.append(url)
    for event in result.tool_events:
        if event.result_urls is None and citations:
            event.result_urls = list(citations)
    # A single search event may carry several queries; do not charge per query row.
    if count is None and result.tool_events:
        ids = set()
        for i in range(len(result.tool_events)):
            event = result.tool_events[i]
            if event.executed and event.action_type in (None, "search"):
                ids.add(event.tool_use_id or f"event-{i}")
        if ids:
            count = len(ids)
            result.notes.append("Search cost uses visible search events; reconcile with provider billing.")
    invoked = True if result.tool_events or (count or 0) > 0 else False if count == 0 else None
    if count is None:
        result.notes.append("Search usage unknown: cost contains known token charges only.")
    return replace(result, search_count=count, search_invoked=invoked)


class QwenAdapter(ChatCompletionsAdapter):
    provider = "qwen"

    @property
    def base_url(self) -> str:
        import os

        override = os.environ.get("AIM_QWEN_BASE_URL")
        if override:
            return override.rstrip("/")
        workspace = os.environ.get("AIM_QWEN_WORKSPACE")
        if workspace:
            from re import fullmatch

            if not fullmatch(r"[A-Za-z0-9-]+", workspace):
                raise ValueError("AIM_QWEN_WORKSPACE must be the workspace hostname prefix")
            return f"https://{workspace}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1"
        return super().base_url

    def build_request(self, prompt_text: str, model_id: str, search_enabled: bool,
                      params: dict[str, Any] | None = None) -> dict[str, Any]:
        request = super().build_request(prompt_text, model_id, search_enabled, params)
        if search_enabled:
            # Native Responses does not use the Chat enable_search flag.
            request.pop("include", None)
        return request

    def normalise(self, raw: dict[str, Any]) -> NormalisedResponse:
        if raw.get("native_search"):
            return _responses_usage(raw, self.provider)
        return super().normalise(raw)


class GrokAdapter(ProviderAdapter):
    provider = "grok"

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key or ''}", "Content-Type": "application/json"}

    def build_request(self, prompt_text: str, model_id: str, search_enabled: bool,
                      params: dict[str, Any] | None = None) -> dict[str, Any]:
        request = dict(self.config.experiment["request"].get(self.provider, {}))
        merge_extra(request, self.config.model(model_id).get("request_extra"))
        merge_extra(request, (params or {}).get("request_extra"))
        request.update(model=model_id, input=prompt_text, store=False)
        if search_enabled:
            request["tools"] = [{"type": "web_search"}]
            request["tool_choice"] = "auto"
        return request

    async def send(self, request: dict[str, Any]) -> dict[str, Any]:
        response = await self.transport.request("POST", self.base_url + "/responses", self.headers(), request)
        return {"provider": self.provider, "responses": [response.json], "http_status": response.status,
                "search_enabled": "tools" in request}

    def normalise(self, raw: dict[str, Any]) -> NormalisedResponse:
        result = _responses_usage(raw, self.provider)
        if not raw.get("search_enabled"):
            return replace(result, search_count=0, search_invoked=False)
        return result
