"""Unit tests for purchase order proposals and confirmed creation (offline, mocked MCP tools)."""
import json

import pytest
from langchain_core.tools import StructuredTool, ToolException
from pydantic import BaseModel

pytestmark = pytest.mark.usefixtures("add_agent_to_path")


@pytest.fixture
async def po():
    from mcp_providers.agw import get_mcp_tools
    from purchasing import get_purchasing_tools, split_write_tools

    read, write = split_write_tools(await get_mcp_tools())
    return {t.name: t for t in get_purchasing_tools(read, write)}


async def run(tools, name, **args):
    return json.loads(await tools[name].ainvoke(args))


# --------------------------------------------------------------------- tool exposure

async def test_write_tools_are_hidden_from_the_llm():
    from mcp_providers.agw import get_mcp_tools
    from purchasing import split_write_tools

    read, write = split_write_tools(await get_mcp_tools())
    assert "create_a_purchaseorder_for_api_purchaseorder_process_srv" in [t.name for t in write]
    assert "batch_for_api_purchaseorder_process_srv" in [t.name for t in write]
    assert not any(t.name.startswith(("create_", "update_", "delete_", "batch_")) for t in read)


# --------------------------------------------------------------------- propose

async def test_propose_orders_the_shortage(po):
    r = await run(po, "propose_purchase_order", material="P001", plant="1010")
    assert r["status"] == "draft"
    assert r["draft_id"].startswith("PO-DRAFT-")
    d = r["purchase_order"]
    assert d["supplier"] == "10200001"
    assert d["company_code"] == "1010" and d["purchasing_organization"] == "1010"
    assert d["purchasing_group"] == "001" and d["purchase_order_type"] == "NB"
    assert d["item"] == {"material": "P001", "plant": "1010", "quantity": "10", "unit": "AU",
                         "net_price": "95.00", "value": 950.0}
    assert r["basis"]["shortage"] == 10.0
    assert r["basis"]["copied_from"] == "purchase order 4500000010"
    assert "Nothing has been written" in r["next_step"]


async def test_propose_with_explicit_quantity(po):
    r = await run(po, "propose_purchase_order", material="P001", plant="1010", quantity=3)
    assert r["purchase_order"]["item"]["quantity"] == "3"


async def test_propose_without_history_asks_for_supplier(po):
    r = await run(po, "propose_purchase_order", material="P002", plant="1710")
    assert r["status"] == "needs_input"
    assert r["missing"] == ["supplier", "purchasing_organization", "company_code"]


async def test_propose_without_history_uses_standard_price(po):
    r = await run(po, "propose_purchase_order", material="P002", plant="1710", supplier="17300001",
                  purchasing_organization="1710", company_code="1710")
    assert r["status"] == "draft"
    assert r["purchase_order"]["currency"] == "USD"
    assert r["purchase_order"]["item"]["net_price"] == "2000.00"
    assert r["basis"]["price_basis"] == "standard price"


@pytest.mark.parametrize("material,plant,reason", [
    ("FG011", "1010", "not externally procured"),
    ("T001", "1710", "service product"),
    ("P001", "9999", "not maintained in plant"),
])
async def test_propose_refuses(po, material, plant, reason):
    r = await run(po, "propose_purchase_order", material=material, plant=plant)
    assert r["status"] == "not_possible"
    assert reason in r["reason"]


# --------------------------------------------------------------------- create

async def test_create_after_confirmation_and_only_once(po):
    draft = await run(po, "propose_purchase_order", material="P001", plant="1010")
    r = await run(po, "create_purchase_order", draft_id=draft["draft_id"], user_confirmation="Yes, create it")
    assert r["status"] == "created"
    assert r["purchase_order"] == "4500000099"
    again = await run(po, "create_purchase_order", draft_id=draft["draft_id"], user_confirmation="yes")
    assert again["status"] == "already_created"
    assert again["purchase_order"] == "4500000099"


@pytest.mark.parametrize("words", ["", "no", "don't create it yet", "maybe later"])
async def test_create_needs_a_clear_yes(po, words):
    draft = await run(po, "propose_purchase_order", material="P001", plant="1010")
    r = await run(po, "create_purchase_order", draft_id=draft["draft_id"], user_confirmation=words)
    assert r["status"] == "rejected"


async def test_create_unknown_draft(po):
    r = await run(po, "create_purchase_order", draft_id="PO-DRAFT-NOPE", user_confirmation="yes")
    assert r["status"] == "rejected"


async def test_create_reports_s4hana_errors():
    from mcp_providers.agw import get_mcp_tools
    from purchasing import create, propose, split_write_tools
    from analytics import DataSource

    class _Any(BaseModel):
        model_config = {"extra": "allow"}

    async def boom(**_):
        raise ToolException("Document number not within defined interval")

    failing = StructuredTool(name="create_a_purchaseorder_for_api_purchaseorder_process_srv",
                             description="x", args_schema=_Any, coroutine=boom)
    read, _ = split_write_tools(await get_mcp_tools())
    draft = await propose(DataSource(read), read, material="P001", plant="1010")
    r = await create([failing], draft["draft_id"], "yes")
    assert r["status"] == "failed"
    assert "not within defined interval" in r["error"]


# --------------------------------------------------------------------- helpers

def test_payload_leaves_the_po_number_to_s4hana():
    from purchasing import build_payload

    draft = {"company_code": "1010", "purchase_order_type": "NB", "supplier": "10200001",
             "purchasing_organization": "1010", "purchasing_group": "001", "currency": "EUR",
             "item": {"material": "TG10", "plant": "1010", "quantity": "1", "unit": "PC", "net_price": "13.00"}}
    p = build_payload(draft)
    assert p["purchaseorder"] == ""
    assert p["to_purchaseorderitem"][0]["Material"] == "TG10"
    assert json.loads(build_payload(draft, item_type="string")["to_purchaseorderitem"])[0]["Plant"] == "1010"
    assert build_payload(draft, item_type=None)["to_purchaseorderitem"]["results"][0]["OrderQuantity"] == "1"


@pytest.mark.parametrize("text,ok", [
    ("yes", True), ("Yes please, go ahead", True), ("approved", True), ("OK create it", True),
    ("no", False), ("not now", False), ("cancel", False), ("", False), (None, False), ("what is this?", False),
])
def test_is_confirmation(text, ok):
    from purchasing import is_confirmation

    assert is_confirmation(text) is ok


def test_single_entity_errors():
    from analytics import AnalyticsError
    from purchasing import _single

    assert _single({"body": {"d": {"PurchaseOrder": "1", "__metadata": {}}}}) == {"PurchaseOrder": "1"}
    with pytest.raises(AnalyticsError):
        _single({"statusCode": 403, "body": "Forbidden"})


async def test_create_sends_items_as_a_list_when_the_tool_declares_an_array():
    """The deployed create tool types to_purchaseorderitem as an array (seen live)."""
    from mcp_providers.agw import get_mcp_tools
    from purchasing import create, propose, split_write_tools
    from analytics import DataSource

    sent = {}

    class _Args(BaseModel):
        model_config = {"extra": "allow"}
        purchaseorder: str
        to_purchaseorderitem: list[dict]

    async def capture(**kw):
        sent.update(kw)
        return json.dumps({"body": {"d": {"PurchaseOrder": "4500000100"}}, "statusCode": 201})

    live_like = StructuredTool(name="create_a_purchaseorder_for_api_purchaseorder_process_srv",
                               description="x", args_schema=_Args, coroutine=capture)
    read, _ = split_write_tools(await get_mcp_tools())
    draft = await propose(DataSource(read), read, material="P001", plant="1010")
    r = await create([live_like], draft["draft_id"], "yes, create it")
    assert r["status"] == "created" and r["purchase_order"] == "4500000100"
    assert sent["purchaseorder"] == ""
    assert sent["to_purchaseorderitem"][0]["Material"] == "P001"


@pytest.mark.parametrize("schema,expected", [
    ({"anyOf": [{"type": "array", "items": {"type": "object"}}, {"type": "null"}]}, "array"),
    ({"type": ["string", "null"]}, "string"),
    ({"type": "object"}, "object"),
    ({}, "array"),
    (None, "array"),
])
def test_declared_type(schema, expected):
    from purchasing import _declared_type

    assert _declared_type(schema) == expected
