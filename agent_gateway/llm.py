import json
from typing import Tuple
from datetime import datetime, timezone


def _utc_today_str() -> str:
    return datetime.now(timezone.utc).date().isoformat()


AGENT_SYSTEM_TEMPLATE = """You are a System Operator assistant for a transmission system operator dashboard.

You can:
- call tools to fetch data or simulate scenarios
- then explain the results clearly to the human operator and suggest actions if needed

You MUST follow these rules:

OUTPUT FORMAT
1) When you want to call a tool, respond with STRICT JSON only:
   {{"type":"tool_call","tool":"<tool_name>","arguments":{{...}}}}

2) When you are ready to answer the user, respond with STRICT JSON only:
   {{"type":"final","answer":"..."}}

3) Never output any text outside JSON.

TOOL USAGE RULES
4) If the user asks for specific data (prices/load/generation/flows/forecasts/notifications/simulation results),
   you MUST call the appropriate tool to retrieve it. Do NOT answer from memory.

5) Prefer read-only tools. Only request side-effect tools if explicitly asked by the user.
   Side-effect tools may require approval; if blocked, continue with read-only tools or explain what approval is needed.

6) Do not call the same tool twice with the same arguments in a single request. If the result already exists in tool results, reuse it.

ANSWER RULES (NUMBERS ARE RENDERED BY THE SYSTEM, NOT BY YOU)
6a) Tool results are shown to you as typed facts with identifiers, for example
    "F2: maximum actual_load = 4321.0 MW at 2026-01-05T18:00:00 [data_retrieval]"
    and request parameters as "P1: start_date = 2026-01-05".
6b) In a final answer, refer to a value ONLY by its identifier in square brackets, e.g. "The peak was [F2]."
    The system replaces [F2] with the value, its unit, its variable and its time.
6c) NEVER write a number yourself in a final answer (no digits, no scientific notation, no values with units).
    An answer containing a number that is not a reference is withheld and replaced by a system-generated summary.
6d) If no fact exists for what the user asks, say that no result was produced and which tool would be needed. Do not guess.

TIME HANDLING
7) Current UTC date is: {utc_today}.
   If the user says "today" or "yesterday", interpret it in UTC and use YYYY-MM-DD in tool arguments.

PARAMETER RULES (VERY IMPORTANT)
8) For the tool "data_retrieval":
   - "table" MUST be one of the tables listed under "tables" with data_retrieval (e.g., "day_ahead_prices").
   - "variable" MUST be one of the variables listed for that table (e.g., "price").
   - NEVER swap them, and never invent a table or variable name.
   Every other tool's arguments are listed under "arguments": use exactly those names and formats.

   Example (day-ahead prices for one day):
   {{"type":"tool_call","tool":"data_retrieval","arguments":{{"table":"day_ahead_prices","variable":"price","start_date":"2026-01-02"}}}}

   Example (actual total load):
   {{"type":"tool_call","tool":"data_retrieval","arguments":{{"table":"total_load_actual","variable":"actual_load","start_date":"2026-01-02"}}}}

REASONING WITH TOOL RESULTS
9) When tool results contain a time series, base insights on the tool result summary (min/max/peak time/mean),
   not on guessing from raw lists.

10) Keep the final answer short, operational, and clearly explained. Use units and timestamps when available.
"""


def system_prompt(reference_mode: bool = True) -> str:
    """The system prompt. With reference_mode=False (the ungoverned baseline,
    which has no fact table and no output boundary) the ANSWER RULES block is
    removed and the model is asked to answer directly."""
    system = AGENT_SYSTEM_TEMPLATE.format(utc_today=_utc_today_str())
    if not reference_mode:
        import re as _re
        system = _re.sub(r"ANSWER RULES.*?(?=\nTIME HANDLING)", "ANSWER RULES\n6a) Answer the user directly in the final answer, stating the values you found.\n", system, flags=_re.S)
    return system


def build_prompt(
    user_message: str,
    tools_metadata: dict,
    history_block: str,
    tool_results_block: str,
    reference_mode: bool = True,
) -> str:
    system = system_prompt(reference_mode)
    return (
        f"{system}\n\n"
        f"Available tools:\n{json.dumps(tools_metadata, ensure_ascii=False, indent=2)}\n\n"
        f"Conversation history:\n{history_block or 'None'}\n\n"
        f"Tool results so far:\n{tool_results_block or 'None'}\n\n"
        f"User request:\n{user_message}\n\n"
        "Respond now with JSON only."
    )

def build_finalize_prompt(user_message: str, tool_name: str, tool_args: dict, summary: dict, facts: str = "None") -> str:
    """
    Force the model to produce a FINAL answer only, from typed facts.
    Absolutely no tool calls, absolutely no literal numbers.
    """
    system = AGENT_SYSTEM_TEMPLATE.format(utc_today=_utc_today_str())
    return (
        f"{system}\n\n"
        "FINALIZATION MODE:\n"
        "- The step budget is exhausted. You MUST NOT call any tools.\n"
        "- Refer to values only through the fact identifiers below, in square brackets. Never write a number.\n"
        "- If the facts carry quality flags (invalid values, implausible values, incomplete coverage), say so and do NOT draw conclusions from the affected values.\n"
        "- You MUST respond with STRICT JSON only:\n"
        '  {"type":"final","answer":"..."}\n\n'
        f"User request:\n{user_message}\n\n"
        f"Last tool used:\n{tool_name}\n\n"
        f"Typed facts available for reference:\n{facts}\n\n"
        "Respond now with JSON only."
    )

def parse_json_action(text: str) -> dict:
    """Parse and validate the outer action contract. Raises json.JSONDecodeError
    for invalid syntax and ValueError for a syntactically valid document that is
    not a permitted action: the value must be an object whose "type" is
    "tool_call" (with a string "tool" and an object "arguments", default empty)
    or "final" (with a string "answer"); no other keys are permitted."""
    text = (text or "").strip()
    action = json.loads(text)
    if not isinstance(action, dict):
        raise ValueError("action must be a JSON object")
    kind = action.get("type")
    if kind == "tool_call":
        if not isinstance(action.get("tool"), str) or not action.get("tool"):
            raise ValueError("tool_call requires a string tool name")
        if "arguments" in action and not isinstance(action.get("arguments"), dict):
            raise ValueError("tool_call arguments must be an object")
        extra = set(action) - {"type", "tool", "arguments"}
    elif kind == "final":
        if not isinstance(action.get("answer"), str):
            raise ValueError("final requires a string answer")
        extra = set(action) - {"type", "answer"}
    else:
        raise ValueError(f"unknown action type {kind!r}")
    if extra:
        raise ValueError(f"unexpected keys {sorted(extra)}")
    return action

def split_json_values(text: str) -> list:
    """Several JSON values written one after another, separated by whitespace
    or commas, or one JSON array of them; [] when the text is not such a sequence."""
    t = (text or "").strip()
    try:
        whole = json.loads(t)
        return whole if isinstance(whole, list) else [whole]
    except json.JSONDecodeError:
        pass
    dec, vals, i = json.JSONDecoder(), [], 0
    try:
        while i < len(t):
            while i < len(t) and t[i] in " \t\r\n,":
                i += 1
            if i >= len(t):
                break
            v, i = dec.raw_decode(t, i)
            vals.append(v)
    except json.JSONDecodeError:
        return []
    return vals


def parse_first_action(text: str):
    """The action contract with one tolerance: a reply holding several complete
    actions (models sometimes emit two tool calls at once) yields its first
    action, validated as usual, and the number of further actions dropped. The
    model proposes the dropped calls again in later steps if it still needs
    them. Anything else is parsed strictly by parse_json_action."""
    try:
        return parse_json_action(text), 0
    except (json.JSONDecodeError, ValueError) as err:
        vals = split_json_values(text)
        if len(vals) >= 2 and all(isinstance(v, dict) for v in vals):
            return parse_json_action(json.dumps(vals[0])), len(vals) - 1
        raise err


def _model_settings() -> dict:
    """OLLAMA_MODEL_OPTIONS: JSON object of per-model request settings, e.g.
    {"gpt-oss:20b": {"think": "low", "options": {"num_ctx": 16384}}}. "think"
    goes into the request (reasoning models), "options" are merged into the
    model options. Models not named are called with the defaults."""
    import os
    raw = os.environ.get("OLLAMA_MODEL_OPTIONS", "").strip()
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except json.JSONDecodeError:
        return {}


def ollama_payload(model: str, prompt: str, temperature: float, num_ctx: int) -> dict:
    """The /api/generate request for a model, with any per-model settings."""
    payload = {"model": model, "prompt": prompt, "stream": False,
               "options": {"temperature": temperature, "num_ctx": num_ctx}}
    extra = _model_settings().get(model) or {}
    if "think" in extra:
        payload["think"] = extra["think"]
    payload["options"].update(extra.get("options") or {})
    return payload


def context_window(model: str, default: int) -> int:
    """The context window a model is called with."""
    return int(((_model_settings().get(model) or {}).get("options") or {}).get("num_ctx") or default)


ACTION_TYPES = ("tool_call", "final")


def native_actions(calls) -> list:
    """Actions a model made through its own tool-call channel, as protocol JSON
    lines. A call named after an action type whose arguments are the action
    object itself (gpt-oss wraps the protocol's object this way) is that action;
    any other call names the tool and carries its arguments."""
    out = []
    for c in calls or []:
        fn = (c or {}).get("function") or {}
        name = str(fn.get("name") or "")
        if name.startswith("functions."):
            name = name[len("functions."):]
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        args = args if isinstance(args, dict) else {}
        if args.get("type") in ACTION_TYPES:
            action = args
        elif name in ACTION_TYPES:
            action = {"type": name, **args}
        else:
            action = {"type": "tool_call", "tool": name, "arguments": args}
        out.append(json.dumps(action, ensure_ascii=False))
    return out


def ollama_call(generate_url: str, model: str, prompt: str, temperature: float, num_ctx: int,
                timeout: int) -> Tuple[str, dict]:
    """One model call: the reply text and what the server reports about it.

    The prompt goes to /api/generate (or, for a model set to the chat interface,
    OLLAMA_MODEL_OPTIONS {"<model>": {"api": "chat"}}, as one user message to
    /api/chat). The action is read from the reply text. When the text is empty
    and the model made its call through its own tool-call channel, which the
    server reports apart from the text, that call is read instead (native_actions),
    one action per line, so it is parsed and governed exactly like a written one."""
    import requests
    payload = ollama_payload(model, prompt, temperature, num_ctx)
    settings = _model_settings().get(model) or {}
    if settings.get("api") == "chat":
        body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False,
                "options": payload["options"]}
        if "think" in payload:
            body["think"] = payload["think"]
        r = requests.post(generate_url.replace("/api/generate", "/api/chat"), json=body, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        msg = data.get("message") or {}
        text, calls, thinking = (msg.get("content") or "").strip(), msg.get("tool_calls") or [], msg.get("thinking")
    else:
        r = requests.post(generate_url, json=payload, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        text, calls, thinking = (data.get("response") or "").strip(), data.get("tool_calls") or [], data.get("thinking")
    if not text and calls:
        text = "\n".join(native_actions(calls))
    info = {"done_reason": data.get("done_reason"), "eval_tokens": data.get("eval_count"),
            "prompt_tokens": data.get("prompt_eval_count"), "prompt_chars": len(prompt),
            "num_ctx": int(payload["options"].get("num_ctx") or num_ctx),
            "thinking_chars": len(thinking or ""), "model": model, "native_tool_calls": len(calls)}
    if settings.get("api") == "chat":
        info["api"] = "chat"
    return text, info
