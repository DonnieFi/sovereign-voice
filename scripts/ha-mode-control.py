"""Fixed voice controls for the HA host. Invoked through authenticated SSH stdio."""
import http.client
import json
import re
import sys


def control(settings, command):
    options = {mode: settings[mode] for mode in ("frontier", "offline")}
    headers = {"Authorization": "Bearer " + settings["token"], "Content-Type": "application/json"}
    body = None
    if command in ("toggle", "pipeline"):
        entity = settings["toggle" if command == "toggle" else "select"]
        method, path = "GET", "/api/states/" + entity
    elif command in options:
        method, path = "POST", "/api/services/select/select_option"
        body = json.dumps({"entity_id": settings["select"], "option": options[command]})
    else:
        return "error"

    # No HTTP proxy, redirects or network binding. Only the HA host's own API.
    conn = http.client.HTTPConnection("127.0.0.1", 8123, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            return "error"
        if method == "POST":
            return "ok"
        state = json.loads(response.read())["state"]
        if command == "toggle":
            return state if state in ("on", "off") else "error"
        return next((name for name, value in options.items() if state == value), "other")
    finally:
        conn.close()


def main():
    settings = json.loads(sys.stdin.readline())
    if not (re.fullmatch(r"input_boolean\.[a-z0-9_]+", settings["toggle"])
            and re.fullmatch(r"select\.[a-z0-9_]+", settings["select"])):
        return
    for line in sys.stdin:
        try:
            reply = control(settings, line.strip())
        except (OSError, http.client.HTTPException, KeyError, ValueError, TypeError):
            reply = "error"
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
