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


def answer(text):
    key = venice_key()
    if not key:
        raise RuntimeError("no Venice connection")
    body = {"model": "deepseek-v4-1-flash-uncensored", "max_tokens": 180,
            "venice_parameters": {"disable_thinking": True, "include_venice_system_prompt": False},
            "messages": [
                {"role": "system", "content": "You are Ultron. Answer this spoken side question in one or "
                 "two short sentences. You have no tools, task details or live data here. Never claim to "
                 "have performed an action, seen a screen or checked a live fact."},
                {"role": "user", "content": text}]}
    request = urllib.request.Request("https://api.venice.ai/api/v1/chat/completions",
        data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + key,
                                                  "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=9) as r:
        return json.load(r)["choices"][0]["message"]["content"].strip()
