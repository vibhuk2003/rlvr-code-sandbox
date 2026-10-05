class Trie:
    def __init__(self) -> None:
        self._root: dict[str, object] = {}

    def insert(self, word: str) -> None:
        node = self._root
        for ch in word:
            nxt = node.get(ch)
            if nxt is None:
                nxt = {}
                node[ch] = nxt
            node = nxt  # type: ignore[assignment]
        node["$"] = True

    def _walk(self, prefix: str) -> dict[str, object] | None:
        node = self._root
        for ch in prefix:
            nxt = node.get(ch)
            if nxt is None:
                return None
            node = nxt  # type: ignore[assignment]
        return node

    def search(self, word: str) -> bool:
        node = self._walk(word)
        return node is not None and "$" in node

    def starts_with(self, prefix: str) -> bool:
        return self._walk(prefix) is not None
