"""GraphQL transport and the API operations. The only module that knows GraphQL."""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from racpolicy.errors import ApiError
from racpolicy.output import announce_token, register_secret, scrub

PAGE_SIZE = 100
MAX_PAGES = 1000
MAX_BATCH = 100
LOOKUP_CHUNK = 50
_TOKEN = re.compile(r"[\x21-\x7e]+")  # visible ASCII only: no whitespace or control characters

_POLICY_FIELDS = """
  id name description status enforcementType severity source
  enforcedSurfaces monitoredSurfaces
  categories { name }
  isAddedToAccount lastUpdatedAt
  enforcementTypeAvailability { enforcementType status }
  naturalLanguageRule { instructions definitions safe violates examples { classification content } }
  scope { agents { mode ids } tools { mode ids } }
"""
_PAGE_INFO = "pageInfo { hasNextPage endCursor }"
_RESULTS = "results { index policyId isSuccessful errorType errorMessage }"

LIST_POLICIES = f"""
query ListPolicies($first: Int, $after: String, $filter: AgentCloudPolicyFilter) {{
  agentCloudPolicies(first: $first, after: $after, filter: $filter) {{
    nodes {{ {_POLICY_FIELDS} }}
    {_PAGE_INFO}
  }}
}}"""

LIST_AGENTS = f"""
query ListAgents($first: Int, $after: String, $filter: AgentCloudAgentFilter) {{
  agentCloudAgents(first: $first, after: $after, filter: $filter) {{
    nodes {{ id name }}
    {_PAGE_INFO}
  }}
}}"""

LIST_TOOLS = f"""
query ListTools($first: Int, $after: String, $filter: AgentCloudToolFilter) {{
  agentCloudTools(first: $first, after: $after, filter: $filter) {{
    nodes {{ id name }}
    {_PAGE_INFO}
  }}
}}"""

LIST_CATEGORIES = "query Categories { allAgentCloudPolicyCategories { name } }"

CREATE_POLICIES = f"""
mutation CreatePolicies($input: CreateAgentCloudPoliciesInput!) {{
  createAgentCloudPolicies(input: $input) {{ {_RESULTS} }}
}}"""

UPDATE_POLICIES = f"""
mutation UpdatePolicies($input: UpdateAgentCloudPoliciesInput!) {{
  updateAgentCloudPolicies(input: $input) {{ {_RESULTS} }}
}}"""

DELETE_POLICIES = f"""
mutation DeletePolicies($input: DeleteAgentCloudPoliciesInput!) {{
  deleteAgentCloudPolicies(input: $input) {{ {_RESULTS} }}
}}"""

_TOKEN_HINTS = {
    400: "check that client_id is the full client|... value and the secret belongs to it",
    401: "the credentials were refused",
    403: "the service account signed in but its role cannot do this",
}


def _fail(message: str) -> ApiError:
    """Build an ApiError whose text can never contain a registered secret."""
    return ApiError(scrub(message))


def _error_text(error: Any) -> str:
    """Only text from the server reaches a message, never a repr of a structure."""
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return error["message"]
    if isinstance(error, str):
        return error
    return "<non-text error>"


def _node_id(node: Any) -> str:
    """The id a node is keyed by. A null or non-string id raises instead of becoming 'None'."""
    value = node["id"]
    if not isinstance(value, str) or not value.strip():
        raise TypeError("id")
    return value


def _success(value: Any) -> bool:
    """isSuccessful must be a JSON boolean. The string "false" is not a success."""
    if not isinstance(value, bool):
        raise TypeError("isSuccessful")
    return value


def _chunks(values: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


@dataclass(frozen=True)
class ItemResult:
    """The outcome of one item in a create, update, or delete batch."""

    index: int
    policy_id: str | None
    ok: bool
    error_type: str | None
    error_message: str | None


class GraphClient:
    def __init__(
        self,
        tenant: str,
        client_id: str,
        client_secret: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        register_secret(client_secret)
        self._client_id = client_id
        self._client_secret = client_secret
        self._token: str | None = None
        self._http = httpx.Client(
            base_url=f"https://{tenant}", transport=transport, timeout=timeout
        )

    def __enter__(self) -> "GraphClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _post(self, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.post(path, **kwargs)
        except httpx.HTTPError as error:
            raise _fail(f"request failed: {type(error).__name__}: {error}") from None

    def authenticate(self) -> None:
        response = self._post(
            "/api/client_token",
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "client_credentials",
            },
        )
        if response.status_code != 200:
            hint = _TOKEN_HINTS.get(response.status_code)
            suffix = f": {hint}" if hint else ""
            raise _fail(f"token request failed with HTTP {response.status_code}{suffix}")
        try:
            token = response.json()["access_token"]
        except (ValueError, RecursionError, KeyError, TypeError):
            raise _fail("token response had no access_token") from None
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            # Whitespace or a control character would break the bearer header and, through
            # ::add-mask::, could inject a second workflow command.
            raise _fail("token response had no access_token")
        announce_token(token)
        self._token = token

    def execute(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._token is None:
            self.authenticate()
        response = self._post(
            "/api/graphql",
            json={"query": query, "variables": variables or {}},
            headers={"Authorization": f"Bearer {self._token}"},
        )
        if response.status_code != 200:
            raise _fail(f"request refused with HTTP {response.status_code}")
        try:
            body = response.json()
        except (ValueError, RecursionError):
            raise _fail("response was not JSON") from None
        if not isinstance(body, dict):
            raise _fail("response was not a JSON object")
        if body.get("errors"):
            errors = body["errors"] if isinstance(body["errors"], list) else [body["errors"]]
            messages = "; ".join(_error_text(e) for e in errors)
            raise _fail(f"GraphQL errors: {messages}")
        data = body.get("data")
        if not isinstance(data, dict):
            raise _fail("response had no data")
        return data

    def _paged(self, query: str, field: str, variables: dict[str, Any]) -> list[dict[str, Any]]:
        nodes: list[dict[str, Any]] = []
        after: str | None = None
        seen: set[str] = set()
        for _ in range(MAX_PAGES):
            data = self.execute(query, {**variables, "first": PAGE_SIZE, "after": after})
            try:
                connection = data[field]
                nodes.extend(connection["nodes"])
                info = connection["pageInfo"]
                more, after = info["hasNextPage"], info["endCursor"]
            except (KeyError, TypeError):
                raise _fail(f"unexpected response shape for {field}") from None
            if not more:
                return nodes
            if not isinstance(after, str) or after in seen:
                raise _fail(f"pagination did not advance for {field}")
            seen.add(after)
        raise _fail(f"{field} returned more than {MAX_PAGES} pages")

    def _find(
        self, query: str, field: str, key: str, values: Sequence[str]
    ) -> list[dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for chunk in _chunks(sorted(set(values)), LOOKUP_CHUNK):
            for node in self._paged(query, field, {"filter": {key: list(chunk)}}):
                try:
                    found[_node_id(node)] = node
                except (KeyError, TypeError):
                    raise _fail(f"unexpected response shape for {field}") from None
        return list(found.values())

    def list_policies(
        self, *, names: Sequence[str] | None = None, sources: Sequence[str] | None = None
    ) -> list[dict[str, Any]]:
        """Policies as the API returns them. Archived policies are never listed."""
        base: dict[str, Any] = {"sources": list(sources)} if sources else {}
        groups = list(_chunks(sorted(set(names)), LOOKUP_CHUNK)) if names else [None]
        found: dict[str, dict[str, Any]] = {}
        for group in groups:
            filter_ = {**base, **({"names": list(group)} if group else {})}
            nodes = self._paged(LIST_POLICIES, "agentCloudPolicies", {"filter": filter_ or None})
            try:
                found.update({_node_id(node): node for node in nodes})
            except (KeyError, TypeError):
                raise _fail("unexpected response shape for agentCloudPolicies") from None
        return list(found.values())

    def find_agents_by_name(self, names: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_AGENTS, "agentCloudAgents", "names", names)

    def find_agents_by_id(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_AGENTS, "agentCloudAgents", "ids", ids)

    def find_tools_by_name(self, names: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_TOOLS, "agentCloudTools", "names", names)

    def find_tools_by_id(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        return self._find(LIST_TOOLS, "agentCloudTools", "ids", ids)

    def list_categories(self) -> list[str]:
        data = self.execute(LIST_CATEGORIES)
        try:
            return [str(item["name"]) for item in data["allAgentCloudPolicyCategories"]]
        except (KeyError, TypeError):
            raise _fail("unexpected response shape for allAgentCloudPolicyCategories") from None

    def _mutate(
        self, query: str, field: str, payload: dict[str, Any], count: int
    ) -> list[ItemResult]:
        if not 1 <= count <= MAX_BATCH:
            raise ValueError(f"a batch takes 1 to {MAX_BATCH} items, got {count}")
        data = self.execute(query, {"input": payload})
        try:
            results = [
                ItemResult(
                    index=int(item["index"]),
                    policy_id=item.get("policyId"),
                    ok=_success(item["isSuccessful"]),
                    error_type=item.get("errorType"),
                    error_message=item.get("errorMessage"),
                )
                for item in data[field]["results"]
            ]
        except (KeyError, TypeError, ValueError, OverflowError):
            raise _fail(f"unexpected response shape for {field}") from None
        if len(results) != count:
            raise _fail(f"{field}: {count} results expected, {len(results)} returned")
        return sorted(results, key=lambda item: item.index)

    def create_policies(self, items: Sequence[dict[str, Any]]) -> list[ItemResult]:
        return self._mutate(
            CREATE_POLICIES, "createAgentCloudPolicies", {"policies": list(items)}, len(items)
        )

    def update_policies(self, items: Sequence[dict[str, Any]]) -> list[ItemResult]:
        return self._mutate(
            UPDATE_POLICIES, "updateAgentCloudPolicies", {"policies": list(items)}, len(items)
        )

    def delete_policies(self, policy_ids: Sequence[str]) -> list[ItemResult]:
        return self._mutate(
            DELETE_POLICIES,
            "deleteAgentCloudPolicies",
            {"policyIds": list(policy_ids)},
            len(policy_ids),
        )
