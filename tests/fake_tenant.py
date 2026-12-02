"""An in-memory stand-in for GraphClient. It speaks the client's interface and stores
policies in the API's own node shape, so normalize.py is exercised for real."""

import copy
from typing import Any

from tests.helpers import api_node


class FakeTenant:
    def __init__(
        self,
        agents: dict[str, str] | None = None,
        tools: dict[str, str] | None = None,
        categories: tuple[str, ...] = (),
    ) -> None:
        self.agents = dict(agents or {})
        self.tools = dict(tools or {})
        self.categories = list(categories)
        self.policies: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self._counter = 0

    def __enter__(self) -> "FakeTenant":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def new_id(self) -> str:
        self._counter += 1
        return f"00000000-0000-4000-8000-{self._counter:012d}"

    def add_policy(self, **overrides: Any) -> dict[str, Any]:
        """Seed a policy. Keyword arguments replace API node fields."""
        node = api_node(**{"id": self.new_id(), **overrides})
        self.policies[node["id"]] = node
        return node

    def list_policies(self, *, names=None, sources=None) -> list[dict[str, Any]]:
        self.calls.append("list_policies")
        wanted = {n.casefold() for n in names} if names else None
        return [
            copy.deepcopy(node)
            for node in self.policies.values()
            if (wanted is None or node["name"].casefold() in wanted)
            and (not sources or node["source"] in sources)
        ]

    @staticmethod
    def _by_name(table: dict[str, str], names) -> list[dict[str, str]]:
        wanted = {n.casefold() for n in names}
        return [{"id": i, "name": n} for i, n in table.items() if n.casefold() in wanted]

    @staticmethod
    def _by_id(table: dict[str, str], ids) -> list[dict[str, str]]:
        return [{"id": i, "name": table[i]} for i in ids if i in table]

    def find_agents_by_name(self, names) -> list[dict[str, str]]:
        self.calls.append("find_agents_by_name")
        return self._by_name(self.agents, names)

    def find_agents_by_id(self, ids) -> list[dict[str, str]]:
        self.calls.append("find_agents_by_id")
        return self._by_id(self.agents, ids)

    def find_tools_by_name(self, names) -> list[dict[str, str]]:
        self.calls.append("find_tools_by_name")
        return self._by_name(self.tools, names)

    def find_tools_by_id(self, ids) -> list[dict[str, str]]:
        self.calls.append("find_tools_by_id")
        return self._by_id(self.tools, ids)

    def list_categories(self) -> list[str]:
        self.calls.append("list_categories")
        return list(self.categories)
