def encode(s: str) -> str:
    if not s:
        return ""
    parts: list[str] = []
    count = 1
    prev = s[0]
    for ch in s[1:]:
        if ch == prev:
            count += 1
        else:
            parts.append(f"{count}{prev}")
            prev = ch
            count = 1
    parts.append(f"{count}{prev}")
    return "".join(parts)


def decode(s: str) -> str:
    if not s:
        return ""
    parts: list[str] = []
    num_buf: list[str] = []
    for ch in s:
        if ch.isdigit():
            num_buf.append(ch)
        else:
            parts.append(ch * int("".join(num_buf)))
            num_buf.clear()
    return "".join(parts)
