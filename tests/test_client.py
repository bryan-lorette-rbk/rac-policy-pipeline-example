import json
from urllib.parse import parse_qsl

import httpx
import pytest

from racpolicy.client import MAX_BATCH, GraphClient
from racpolicy.errors import ApiError
from racpolicy.output import register_secret

SECRET = "fake-client-secret-0123456789"
TOKEN = "fake.access-token_0123456789"


class Server:
    """A scripted tenant. GraphQL replies are consumed in order."""

    def __init__(self, *replies, token_status=200):
        self.token_status = token_status
        self.replies = list(replies)
        self.token_requests = []
        self.graphql = []

    def __call__(self, request):
        if request.url.path == "/api/client_token":
            self.token_requests.append(
                (request.headers["content-type"], dict(parse_qsl(request.content.decode())))
            )
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"message": SECRET})
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 43200})
        body = json.loads(request.content)
        self.graphql.append((body, request.headers["authorization"]))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)


def make(server):
    return GraphClient(
        "t.example.com", "client|abc", SECRET, transport=httpx.MockTransport(server)
    )


def page(nodes, *, more=False, cursor=None):
    info = {"hasNextPage": more, "endCursor": cursor}
    return {"data": {"agentCloudPolicies": {"nodes": nodes, "pageInfo": info}}}


def lookup_page(field, nodes):
    info = {"hasNextPage": False, "endCursor": None}
    return {"data": {field: {"nodes": nodes, "pageInfo": info}}}


def test_the_token_request_is_form_encoded_with_three_fields():
    server = Server({"data": {"ok": 1}})
    make(server).execute("query { ok }")
    content_type, fields = server.token_requests[0]
    assert content_type == "application/x-www-form-urlencoded"
    assert fields == {
        "client_id": "client|abc",
        "client_secret": SECRET,
        "grant_type": "client_credentials",
    }


def test_the_token_is_fetched_once_and_sent_as_a_bearer_token():
    server = Server({"data": {"a": 1}}, {"data": {"b": 2}})
    client = make(server)
    assert client.execute("query { a }") == {"a": 1}
    assert client.execute("query { b }") == {"b": 2}
    assert len(server.token_requests) == 1
    assert [auth for _, auth in server.graphql] == [f"Bearer {TOKEN}"] * 2


@pytest.mark.parametrize("status", [400, 401, 403])
def test_a_refused_token_request_names_the_status_and_hides_the_secret(status):
    server = Server(token_status=status)
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert f"HTTP {status}" in str(error.value)
    assert SECRET not in str(error.value)


def test_graphql_errors_fail_even_on_http_200():
    server = Server({"data": None, "errors": [{"message": "no permission"}, {"message": "bad"}]})
    with pytest.raises(ApiError, match="no permission; bad"):
        make(server).execute("query { a }")


def test_a_secret_echoed_by_the_server_is_scrubbed_from_the_exception():
    server = Server({"errors": [{"message": f"bad credentials {SECRET} / Bearer {TOKEN}"}]})
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert SECRET not in str(error.value)
    assert TOKEN not in str(error.value)
    assert SECRET not in "".join(error.value.problems)


@pytest.mark.parametrize("status", [401, 403, 500])
def test_non_200_responses_fail_without_the_body(status):
    server = Server(httpx.Response(status, text=f"oops {SECRET}"))
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert f"HTTP {status}" in str(error.value)
    assert SECRET not in str(error.value)


def test_a_timeout_is_an_api_error():
    server = Server(httpx.ConnectTimeout("timed out"))
    with pytest.raises(ApiError, match="request failed"):
        make(server).execute("query { a }")


def test_a_non_json_reply_is_an_api_error():
    server = Server(httpx.Response(200, text="<html>"))
    with pytest.raises(ApiError, match="not JSON"):
        make(server).execute("query { a }")


def test_a_reply_without_data_is_an_api_error():
    server = Server({"nothing": True})
    with pytest.raises(ApiError, match="no data"):
        make(server).execute("query { a }")


def test_list_policies_follows_cursors_and_dedupes_by_id():
    server = Server(
        page([{"id": "1"}, {"id": "2"}], more=True, cursor="c1"),
        page([{"id": "2"}, {"id": "3"}]),
    )
    nodes = make(server).list_policies()
    assert [n["id"] for n in nodes] == ["1", "2", "3"]
    first, second = (body["variables"] for body, _ in server.graphql)
    assert first["after"] is None
    assert second["after"] == "c1"
    assert first["first"] == 100


def test_a_cursor_that_does_not_advance_fails():
    server = Server(
        page([{"id": "1"}], more=True, cursor="c1"),
        page([{"id": "2"}], more=True, cursor="c1"),
    )
    with pytest.raises(ApiError, match="did not advance"):
        make(server).list_policies()


def test_list_policies_sends_exact_name_and_source_filters():
    server = Server(page([]))
    make(server).list_policies(names=["No PII"], sources=["CUSTOM"])
    variables = server.graphql[0][0]["variables"]
    assert variables["filter"] == {"names": ["No PII"], "sources": ["CUSTOM"]}


def test_list_policies_without_filters_sends_none():
    server = Server(page([]))
    make(server).list_policies()
    assert server.graphql[0][0]["variables"]["filter"] is None


def test_name_lookups_are_chunked():
    names = [f"name-{i:03d}" for i in range(120)]
    server = Server(page([]), page([]), page([]))
    make(server).list_policies(names=names)
    sizes = [len(body["variables"]["filter"]["names"]) for body, _ in server.graphql]
    assert sizes == [50, 50, 20]


def test_agent_and_tool_lookups_use_exact_names_never_name_search():
    server = Server(
        lookup_page("agentCloudAgents", [{"id": "a1", "name": "Finance Assistant"}]),
        lookup_page("agentCloudTools", [{"id": "t1", "name": "search"}]),
    )
    client = make(server)
    assert client.find_agents_by_name(["Finance Assistant"])[0]["id"] == "a1"
    assert client.find_tools_by_name(["search"])[0]["id"] == "t1"
    for body, _ in server.graphql:
        assert "nameSearch" not in body["query"]
        assert list(body["variables"]["filter"]) == ["names"]


def test_id_lookups_use_the_ids_filter():
    server = Server(
        lookup_page("agentCloudAgents", [{"id": "a1", "name": "A"}]),
        lookup_page("agentCloudTools", [{"id": "t1", "name": "T"}]),
    )
    client = make(server)
    client.find_agents_by_id(["a1"])
    client.find_tools_by_id(["t1"])
    assert [list(b["variables"]["filter"]) for b, _ in server.graphql] == [["ids"], ["ids"]]


def test_empty_lookups_make_no_request():
    server = Server()
    client = make(server)
    assert client.find_agents_by_name([]) == []
    assert client.find_tools_by_id([]) == []
    assert server.graphql == [] and server.token_requests == []


def test_list_categories_returns_names():
    server = Server(
        {"data": {"allAgentCloudPolicyCategories": [{"name": "pci"}, {"name": "pii"}]}}
    )
    assert make(server).list_categories() == ["pci", "pii"]


def mutation_reply(field, results):
    return {"data": {field: {"results": results}}}


def result(index, policy_id="p", ok=True, error_type=None, error_message=None):
    return {
        "index": index,
        "policyId": policy_id,
        "isSuccessful": ok,
        "errorType": error_type,
        "errorMessage": error_message,
    }


def test_create_sends_the_items_and_orders_results_by_index():
    reply = mutation_reply(
        "createAgentCloudPolicies",
        [result(1, "b", ok=False, error_type="INVALID", error_message="no"), result(0, "a")],
    )
    server = Server(reply)
    results = make(server).create_policies([{"name": "x"}, {"name": "y"}])
    sent = server.graphql[0][0]["variables"]
    assert sent == {"input": {"policies": [{"name": "x"}, {"name": "y"}]}}
    assert [r.index for r in results] == [0, 1]
    assert results[0].ok and results[0].policy_id == "a"
    assert not results[1].ok
    assert (results[1].error_type, results[1].error_message) == ("INVALID", "no")


def test_update_and_delete_send_their_inputs():
    server = Server(
        mutation_reply("updateAgentCloudPolicies", [result(0, "p1")]),
        mutation_reply("deleteAgentCloudPolicies", [result(0, "p1")]),
    )
    client = make(server)
    client.update_policies([{"policyId": "p1", "status": "ACTIVE"}])
    client.delete_policies(["p1"])
    update_vars, delete_vars = (body["variables"] for body, _ in server.graphql)
    assert update_vars == {"input": {"policies": [{"policyId": "p1", "status": "ACTIVE"}]}}
    assert delete_vars == {"input": {"policyIds": ["p1"]}}


def test_batches_are_limited_to_100():
    client = make(Server())
    with pytest.raises(ValueError, match="1 to 100"):
        client.create_policies([])
    with pytest.raises(ValueError, match="1 to 100"):
        client.update_policies([{"policyId": "x"}] * (MAX_BATCH + 1))
    with pytest.raises(ValueError, match="1 to 100"):
        client.delete_policies(["x"] * (MAX_BATCH + 1))


def test_a_result_count_mismatch_is_an_api_error():
    server = Server(mutation_reply("createAgentCloudPolicies", [result(0)]))
    with pytest.raises(ApiError, match="2 results expected, 1 returned"):
        make(server).create_policies([{"name": "x"}, {"name": "y"}])


def test_a_malformed_policy_page_is_an_api_error():
    server = Server({"data": {"agentCloudPolicies": {"nodes": [{"id": "1"}]}}})
    with pytest.raises(ApiError, match="unexpected response shape"):
        make(server).list_policies()


class TokenServer(Server):
    """A tenant whose token endpoint returns a scripted reply."""

    def __init__(self, token_reply, *replies):
        super().__init__(*replies)
        self.token_reply = token_reply

    def __call__(self, request):
        if request.url.path == "/api/client_token":
            if isinstance(self.token_reply, httpx.Response):
                return self.token_reply
            return httpx.Response(200, json={"access_token": self.token_reply})
        return super().__call__(request)


@pytest.mark.parametrize("token", [123, None, "", ["x"]])
def test_a_non_string_or_empty_access_token_is_an_api_error(token):
    with pytest.raises(ApiError, match="no access_token"):
        make(TokenServer(token)).execute("query { a }")


@pytest.mark.parametrize(
    ("errors", "text"),
    [("boom", "boom"), (["first", "second"], "first; second"), ({"message": "single"}, "single")],
)
def test_errors_of_any_shape_become_text(errors, text):
    server = Server({"errors": errors})
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert text in str(error.value)


def test_a_nested_error_holding_a_secret_does_not_leak():
    secret = 'fake\\secret"value-0123456789'
    register_secret(secret)
    server = Server({"errors": [{"message": {"detail": secret}}, {"extensions": secret}]})
    with pytest.raises(ApiError) as error:
        make(server).execute("query { a }")
    assert secret not in str(error.value)
    assert "<non-text error>" in str(error.value)


def test_an_unhashable_cursor_does_not_advance():
    server = Server(page([], more=True, cursor=["x"]))
    with pytest.raises(ApiError, match="did not advance"):
        make(server).list_policies()


def test_an_agent_node_without_an_id_is_an_api_error():
    server = Server(lookup_page("agentCloudAgents", [{"name": "A"}]))
    with pytest.raises(ApiError, match="unexpected response shape"):
        make(server).find_agents_by_name(["A"])


def test_an_overflowing_index_is_an_api_error():
    body = (
        b'{"data":{"deleteAgentCloudPolicies":{"results":[{"index":1e400,"policyId":"p",'
        b'"isSuccessful":true,"errorType":null,"errorMessage":null}]}}}'
    )
    reply = httpx.Response(200, content=body, headers={"content-type": "application/json"})
    with pytest.raises(ApiError):
        make(Server(reply)).delete_policies(["p"])


DEEP = b"[" * 100000 + b"]" * 100000


def test_a_deeply_nested_graphql_reply_is_an_api_error():
    with pytest.raises(ApiError, match="not JSON"):
        make(Server(httpx.Response(200, content=DEEP))).execute("query { a }")


def test_a_deeply_nested_token_reply_is_an_api_error():
    with pytest.raises(ApiError):
        make(TokenServer(httpx.Response(200, content=DEEP))).execute("query { a }")


# M2: server fields that drive identity or recorded state are validated, not coerced.
@pytest.mark.parametrize("flag", ["false", "true", "yes", 1, 0, None, "", []], ids=repr)
def test_a_non_boolean_is_successful_is_an_api_error(flag):
    bad = {**result(0), "isSuccessful": flag}
    server = Server(mutation_reply("createAgentCloudPolicies", [bad]))
    with pytest.raises(ApiError, match="unexpected response shape for createAgentCloudPolicies"):
        make(server).create_policies([{"name": "x"}])


def test_a_missing_is_successful_is_an_api_error():
    bad = {k: v for k, v in result(0).items() if k != "isSuccessful"}
    server = Server(mutation_reply("deleteAgentCloudPolicies", [bad]))
    with pytest.raises(ApiError, match="unexpected response shape"):
        make(server).delete_policies(["p"])


@pytest.mark.parametrize(
    "token",
    ["   ", "\t", "abc\ndef", "abc\r\n::add-mask::x", "abc def", "abc\x00", "abc\x7f", "a b"],
    ids=repr,
)
def test_an_access_token_with_whitespace_or_control_characters_is_rejected(token, capsys):
    with pytest.raises(ApiError, match="no access_token") as error:
        make(TokenServer(token)).execute("query { a }")
    out = capsys.readouterr()
    assert "::add-mask::" not in out.out + out.err
    assert token not in str(error.value)


@pytest.mark.parametrize("bad_id", [None, 5, ""], ids=repr)
def test_list_policies_rejects_a_bad_id_instead_of_keying_it(bad_id):
    # Two policies with a null id must not collapse into one before validation.
    server = Server(page([{"id": bad_id}, {"id": bad_id}]))
    with pytest.raises(ApiError, match="unexpected response shape for agentCloudPolicies"):
        make(server).list_policies()


@pytest.mark.parametrize("bad_id", [None, 5, ""], ids=repr)
def test_a_lookup_rejects_a_bad_id(bad_id):
    server = Server(lookup_page("agentCloudAgents", [{"id": bad_id}]))
    with pytest.raises(ApiError, match="unexpected response shape for agentCloudAgents"):
        make(server).find_agents_by_name(["a"])
