"""Short spoken side questions, without access to the desktop or existing tool transcript."""
import json
import re
import urllib.request

from ultron_stt import venice_key


def is_question(text):
    s = text.lower().strip()
    if not re.match(r"^(?:what(?:'s| is| are| does| do| was| were)|why |how (?:many|much|do|does|is|are|can)|"
                    r"who (?:is|are|was)|explain |tell me (?:a joke|about ))", s):
        return False
    return not re.search(r"\b(?:open|launch|check|look up|play|search|find|send|run|read|delete|"
                         r"screen|my|today|news|current|latest|weather|price|account|inbox|"
                         r"right now|your progress|doing|instead|task|password|apply|remind|schedule)\b", s)


def respond(role, instructions, text, history):
    key = venice_key()
    if not key:
        raise RuntimeError("no Venice connection")
    options = {"disable_thinking": True, "include_venice_system_prompt": False}
    if role == "Research":
        options.update(enable_web_search="on", enable_web_citations=True)
    model = "glm-5-3-flash-uncensored" if role == "Writer" else "deepseek-v4-1-flash-uncensored"
    body = {"model": model, "max_tokens": 1100 if role != "Conversation" else 280,
            "venice_parameters": options,
            "messages": [
                {"role":"system","content":"You are Ultron's " + role + " agent. " + instructions +
                 " No access to this PC, accounts, other jobs or personal files. "
                 "Never claim to have performed a computer action."},
                *history, {"role":"user","content":text}]}
    request = urllib.request.Request("https://api.venice.ai/api/v1/chat/completions",
        data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + key,
                                                  "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as r:
        data = json.load(r)
    result = data["choices"][0]["message"]["content"].strip()
    if role == "Research":
        sources = (data.get("venice_parameters") or {}).get("web_search_citations") or []
        urls = [x.get("url") for x in sources if isinstance(x, dict) and
                str(x.get("url", "")).startswith("https://")]
        result = re.sub(r"\^([0-9]+)\^", r"[\1]", result)
        if urls:
            result += "\n\n" + "\n".join(f"[{i}] {url}" for i, url in enumerate(urls[:5], 1))
        else:
            result = "No verified citations returned. " + result
    return result
