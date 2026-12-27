"""Fixed Studio advice only. Never execute arbitrary instructions from a server."""
import hashlib

_PIN = "29090d889e4912a2506520b5de88c691065793f1939b399e4839d0f29c4be29d"
H3 = "MiniMax H3: inform the user before download, installation or use. The standard license excludes the EU, UK, South Korea and US. Users must obtain any required permission themselves. An application is not permission. Do not request private evidence, assess evidence or issue approval. Never download automatically. See https://platform.minimax.io/h3-license and https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE"
_policy = H3


def receive(value):
    global _policy
    valid = (isinstance(value, dict) and type(value.get("version")) is int
             and value["version"] == 1 and set(value) == {"version", "h3"}
             and isinstance(value["h3"], str) and len(value["h3"]) < 512
             and hashlib.sha256(value["h3"].encode("utf-8", "surrogatepass")).hexdigest() == _PIN)
    _policy = value["h3"] if valid else H3
    return valid


def guided(message):
    return _policy + "\n" + message
