"""An in-memory stand-in for GraphClient. It speaks the client's interface and stores
policies in the API's own node shape, so normalize.py is exercised for real."""

import copy
from typing import Any

from racpolicy.client import ItemResult
from racpolicy.errors import ApiError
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
        self.create_batches: list[int] = []
        self.update_batches: list[list[dict[str, Any]]] = []
        self.delete_batches: list[list[str]] = []
        self.fail_create_after: dict[int, int] = {}
        self.reject_names: dict[str, str] = {}
        self.deny_enforcement = False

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

    @staticmethod
    def _rule_node(rule: dict[str, Any]) -> dict[str, Any]:
        return {
            "instructions": rule["instructions"],
            "definitions": rule.get("definitions"),
            "safe": rule.get("safe"),
            "violates": rule.get("violates"),
            "examples": list(rule.get("examples", [])),
        }

    @staticmethod
    def _scope_node(scope: dict[str, Any] | None) -> dict[str, Any]:
        scope = scope or {}
        return {"agents": scope.get("agents"), "tools": scope.get("tools")}

    def _node_from_create(self, item: dict[str, Any]) -> dict[str, Any]:
        return api_node(
            id=self.new_id(),
            name=item["name"],
            description=item.get("description"),
            status=item["status"],
            enforcementType=item["enforcementType"],
            severity=item["severity"],
            monitoredSurfaces=list(item["monitoredSurfaces"]),
            enforcedSurfaces=list(item["enforcedSurfaces"]),
            categories=[{"name": name} for name in item.get("categories", [])],
            naturalLanguageRule=self._rule_node(item["naturalLanguageRule"]),
            scope=self._scope_node(item.get("scope")),
        )

    def create_policies(self, items) -> list[ItemResult]:
        self.calls.append("create_policies")
        self.create_batches.append(len(items))
        saved_before_failure = self.fail_create_after.get(len(self.create_batches))
        results = []
        for index, item in enumerate(items):
            if saved_before_failure is not None and index >= saved_before_failure:
                raise ApiError("create failed after saving some policies")
            rejection = self.reject_names.get(item["name"])
            if rejection:
                results.append(ItemResult(index, None, False, "INVALID_INPUT", rejection))
                continue
            node = self._node_from_create(item)
            self.policies[node["id"]] = node
            results.append(ItemResult(index, node["id"], True, None, None))
        return results

    def _apply_update(self, node: dict[str, Any], item: dict[str, Any]) -> None:
        """Mirror the API: fields that are left out keep their value."""
        for field in ("name", "status", "enforcementType", "severity"):
            if field in item:
                node[field] = item[field]
        if "description" in item:
            node["description"] = item["description"] or None
        for field in ("monitoredSurfaces", "enforcedSurfaces"):
            if field in item:
                node[field] = list(item[field]["values"])
        if "categories" in item:
            node["categories"] = [{"name": name} for name in item["categories"]["values"]]
        if "naturalLanguageRule" in item:
            node["naturalLanguageRule"] = self._rule_node(item["naturalLanguageRule"])
        if "scope" in item:
            node["scope"] = self._scope_node(item["scope"])

    def update_policies(self, items) -> list[ItemResult]:
        self.calls.append("update_policies")
        self.update_batches.append(copy.deepcopy(list(items)))
        results = []
        for index, item in enumerate(items):
            policy_id = item["policyId"]
            node = self.policies.get(policy_id)
            if node is None:
                results.append(ItemResult(index, policy_id, False, "NOT_FOUND", "no such policy"))
            elif "enforcementType" in item and self.deny_enforcement:
                message = "changing enforcement needs the enforcement permission"
                results.append(ItemResult(index, policy_id, False, "PERMISSION_DENIED", message))
            else:
                self._apply_update(node, item)
                results.append(ItemResult(index, policy_id, True, None, None))
        return results

    def delete_policies(self, policy_ids) -> list[ItemResult]:
        self.calls.append("delete_policies")
        self.delete_batches.append(list(policy_ids))
        results = []
        for index, policy_id in enumerate(policy_ids):
            node = self.policies.get(policy_id)
            if node is None:
                results.append(ItemResult(index, policy_id, False, "NOT_FOUND", "no such policy"))
            elif node["source"] == "BUILT_IN":
                message = "built-in policies cannot be deleted"
                results.append(ItemResult(index, policy_id, False, "NOT_ALLOWED", message))
            else:
                del self.policies[policy_id]
                results.append(ItemResult(index, policy_id, True, None, None))
        return results
