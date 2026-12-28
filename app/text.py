"""Turns raw text into speakable chunks and pauses."""
import re

_BREAK = re.compile(r'<break\s+time="(\d+(?:\.\d+)?)(ms|s)"\s*/?>', re.I)
_SENT = re.compile(r'.+?(?:[.!?…]+["\')\]”’]*(?=\s|$)|[。！？।]+["”’」』]*|$)', re.S)
MAX_CHUNK = 260


def _split_long(s: str, limit: int) -> list[str]:
    """Split an over-long sentence at commas, then spaces, then anywhere."""
    out = []
    while len(s) > limit:
        window = s[:limit]
        cut = max(window.rfind(c) for c in ",;:，、；：")
        if cut < limit // 3:
            cut = window.rfind(" ")
        if cut < limit // 3:
            cut = limit - 1
        out.append(s[:cut + 1].strip())
        s = s[cut + 1:].strip()
    return out + ([s] if s else [])


def chunks(text: str, limit: int = MAX_CHUNK) -> list[tuple[str, object]]:
    """Returns ("say", text) and ("pause", seconds) items in order.

    Sentences are grouped so that speech flows, except the first, which stays alone so
    that playback can start early. Blank lines become a short pause.
    """
    out: list[tuple[str, object]] = []
    parts = _BREAK.split(text)
    for i in range(0, len(parts), 3):
        paragraphs = [p for p in re.split(r"\n\s*\n", parts[i]) if p.strip()]
        for n, para in enumerate(paragraphs):
            if n:
                out.append(("pause", 0.5))
            buf = ""
            for m in _SENT.finditer(re.sub(r"\s+", " ", para).strip()):
                for piece in _split_long(m.group().strip(), limit):
                    first = not any(k == "say" for k, _ in out)
                    if buf and (first or len(buf) + len(piece) + 1 > limit):
                        out.append(("say", buf))
                        buf = piece
                    else:
                        buf = f"{buf} {piece}".strip()
            if re.search(r"\w", buf):
                out.append(("say", buf))
        if i + 1 < len(parts):
            sec = float(parts[i + 1]) / (1000 if parts[i + 2].lower() == "ms" else 1)
            out.append(("pause", min(sec, 10.0)))
    return [c for c in out if c[0] == "pause" or re.search(r"\w", c[1])]


def parse_script(text: str) -> list[dict]:
    """Reads "NAME: line" scripts into [{speaker, text}]. Lines without a name continue the last speaker."""
    blocks: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^([^\W\d_][\w .'\-]{0,30}):\s+(.+)$", line)
        if m:
            blocks.append({"speaker": m[1].strip(), "text": m[2]})
        elif blocks:
            blocks[-1]["text"] += "\n" + line
        else:
            blocks.append({"speaker": "Narrator", "text": line})
    return blocks
