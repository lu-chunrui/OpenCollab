"""DeepSeek Chat transport for the pure OpenCollab WorkflowContext on Windows."""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
from openai import APIConnectionError, APIStatusError, AsyncOpenAI
from opencollab.application.workflow import WorkflowContext
import truststore

from workflow import CONCURRENCY, TIMEOUT, TOTAL_BUDGET


class Session:
    def __init__(self, factory, config):
        self.factory = factory
        self.config = config
        self.used_tokens = 0
        self.state = SimpleNamespace(messages=[], terminal_reason=None)

    async def add_user_message(self, prompt):
        self.state.messages.append({"role": "user", "content": prompt})

    async def run_loop(self, cancel_event=None):
        tools = {tool.name: tool for tool in self.config["tools"]}
        thinking = self.config["thinking"] is not False
        schemas = [tool.to_openai_schema() for tool in tools.values()]
        choice = "auto" if thinking else self.config.get("tool_choice") or "auto"
        messages = self.state.messages
        for step in range(6):
            if cancel_event is not None and cancel_event.is_set():
                break
            # UTF-8 byte length and a framing allowance reserve room for input.
            reserved = len(json.dumps([messages, schemas], ensure_ascii=False).encode()) + 256
            available = self.config["budget"] - self.used_tokens - reserved
            if available < 64:
                self.state.terminal_reason = "Conservative token reservation exhausted"
                return None
            start = time.monotonic()
            log = {
                "role": self.config["label"], "step": step + 1,
                "thinking": thinking, "tool_choice": choice, "output_cap": min(3500, available),
            }
            try:
                response = await self.factory.api.chat.completions.create(
                    model=self.factory.model, messages=messages, tools=schemas, tool_choice=choice,
                    max_tokens=log["output_cap"], temperature=0.2,
                    extra_body={"thinking": {"type": "enabled" if thinking else "disabled"}},
                )
            except APIStatusError as exc:
                self.factory.events.append({**log, "http": exc.status_code, "error": type(exc).__name__})
                raise
            except APIConnectionError as exc:
                self.factory.events.append({**log, "error": type(exc).__name__,
                                            "cause": type(exc.__cause__).__name__})
                raise
            bill = response.usage
            self.used_tokens += bill.total_tokens if bill else 0
            answer = response.choices[0]
            message = answer.message.model_dump(exclude_none=True)
            calls = message.get("tool_calls") or []
            self.factory.events.append({
                **log, "seconds": round(time.monotonic() - start, 3),
                "input": bill.prompt_tokens if bill else None,
                "output": bill.completion_tokens if bill else None,
                "reasoning": getattr(bill.completion_tokens_details, "reasoning_tokens", None) if bill else None,
                "cached": getattr(bill, "prompt_cache_hit_tokens", None),
                "finish": answer.finish_reason, "model": response.model,
                "tools": [call["function"]["name"] for call in calls],
            })
            messages.append({key: value for key, value in message.items()
                             if key in {"role", "content", "reasoning_content", "tool_calls"}})
            if not calls:
                return message.get("content")
            for call in calls:
                name = call["function"]["name"]
                try:
                    args = json.loads(call["function"]["arguments"])
                    result = await tools[name].execute_with_runtime(args, None)
                except (KeyError, TypeError, ValueError) as exc:
                    result = f"Invalid tool call: {exc}"
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        return None


class Factory:
    def __init__(self, api, model):
        self.api = api
        self.model = model
        self.events = []

    def build_workflow_session(self, **kwargs):
        return Session(self, kwargs)


def settings_file() -> dict:
    default = Path(__file__).resolve().parent.parent / "OpenCollab-main" / "configs" / ".env"
    path = Path(os.environ.get("OPENCOLLAB_CONFIG_FILE", default))
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


class Model:
    def __init__(self, model=None):
        config = settings_file()
        key = os.getenv("OPENCOLLAB_API_KEY") or config.get("OPENCOLLAB_API_KEY")
        if not key:
            raise ValueError("Set OPENCOLLAB_API_KEY for DeepSeek Chat.")
        self.key = key
        self.model = model or os.getenv("OPENCOLLAB_MODEL") or config.get("OPENCOLLAB_MODEL") or "deepseek-flash"

    async def run(self, flow, inputs, *, budget_total=TOTAL_BUDGET, timeout_s=TIMEOUT):
        tls = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        http = httpx.AsyncClient(verify=tls, timeout=40)
        async with AsyncOpenAI(
            api_key=self.key, base_url="https://api.deepseek.com", http_client=http,
            timeout=40, max_retries=0,
        ) as api:
            factory = Factory(api, self.model)
            context = WorkflowContext(factory, budget_total=budget_total, max_concurrency=CONCURRENCY,
                                      limit_mode="explicit")
            output = None
            reason = None
            status = "completed"
            try:
                output = await asyncio.wait_for(flow(context, inputs), timeout_s)
            except asyncio.TimeoutError:
                status, reason = "stopped", "Workflow deadline exceeded"
            except Exception as exc:
                status, reason = "failed", type(exc).__name__
            return {
                "status": status, "reason": reason, "tokens": context.budget.spent(), "output": output,
                "agent_failures": context.agent_failures, "requests": factory.events,
            }
