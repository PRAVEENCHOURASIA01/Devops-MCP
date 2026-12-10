from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCRequest, JSONRPCResponse

from devops_mcp.ui import wire
from devops_mcp.ui.wire import WireLog


def request(identifier: int, method: str = "tools/list") -> SessionMessage:
    return SessionMessage(JSONRPCRequest(jsonrpc="2.0", id=identifier, method=method, params={}))


def response(identifier: int, text: str = "ok") -> SessionMessage:
    return SessionMessage(JSONRPCResponse(jsonrpc="2.0", id=identifier, result={"text": text}))


def test_records_direction_sequence_and_exact_payload() -> None:
    log = WireLog()
    log.record("client_to_server", request(1))
    log.record("server_to_client", response(1))
    first, second = log.since(0)
    assert first["direction"] == "client_to_server"
    assert first["payload"] == {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert second["payload"]["result"] == {"text": "ok"}
    assert (first["sequence"], second["sequence"]) == (1, 2)
    assert log.latest_sequence() == 2


def test_since_returns_only_newer_entries() -> None:
    log = WireLog()
    for identifier in range(1, 5):
        log.record("client_to_server", request(identifier))
    assert [entry["payload"]["id"] for entry in log.since(2)] == [3, 4]


def test_log_is_bounded_and_keeps_the_newest_entries() -> None:
    log = WireLog(max_entries=3)
    for identifier in range(1, 6):
        log.record("client_to_server", request(identifier))
    assert [entry["payload"]["id"] for entry in log.since(0)] == [3, 4, 5]


def test_clear_empties_the_log_without_reusing_sequence_numbers() -> None:
    log = WireLog()
    log.record("client_to_server", request(1))
    log.clear()
    assert log.since(0) == []
    assert log.latest_sequence() == 0
    log.record("client_to_server", request(2))
    assert log.since(0)[0]["sequence"] == 2


def test_oversized_payload_is_replaced_by_a_bounded_preview() -> None:
    log = WireLog()
    limit = wire.MAX_RECORDED_PAYLOAD_CHARS
    log.record("server_to_client", response(1, "x" * (limit + 10)))
    entry = log.since(0)[0]
    assert entry["truncated"] is True
    assert len(entry["payload"]["preview"]) == limit
    assert entry["size_bytes"] > limit
