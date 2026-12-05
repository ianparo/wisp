"""Search in the command palette (ctrl+p or /): agents and consoles.

The palette reads the app's last refresh, so search never waits on the network.
"""

from textual.command import DiscoveryHit, Hit, Hits, Provider


class Navigate(Provider):
    async def discover(self) -> Hits:
        for text, help_text, go in self.app.entries():
            yield DiscoveryHit(text, go, help=help_text)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        for text, help_text, go in self.app.entries():
            score = matcher.match(text)
            if score > 0:
                yield Hit(score, matcher.highlight(text), go, help=help_text)
