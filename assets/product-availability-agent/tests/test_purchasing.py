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


# --------------------------------------------------------------------- change: draft

async def test_change_quantity_draft_defaults_to_the_only_item(po):
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000010", action="change_quantity", new_quantity=12)
    assert r["status"] == "change_draft" and r["draft_id"].startswith("PO-CHANGE-")
    assert r["before"][0]["quantity"] == "10" and r["after"][0]["quantity"] == "12"
    assert r["value_before"] == 950.0 and r["value_after"] == 1140.0 and r["value_change"] == 190.0
    assert "Nothing has been written" in r["next_step"]


async def test_change_price_draft(po):
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000010", action="change_price", item="10", new_price=90)
    assert r["status"] == "change_draft"
    assert r["after"][0]["net_price"] == "90.00" and r["value_change"] == -50.0


@pytest.mark.parametrize("action", ["delete_item", "delete_order"])
async def test_delete_drafts(po, action):
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000010", action=action)
    assert r["status"] == "change_draft"
    assert r["value_after"] == 0 and r["value_change"] == -950.0


@pytest.mark.parametrize("args,status", [
    ({"action": "change_quantity"}, "needs_input"),
    ({"action": "change_quantity", "new_quantity": 0}, "needs_input"),
    ({"action": "change_price"}, "needs_input"),
    ({"action": "change_quantity", "item": "20", "new_quantity": 5}, "needs_input"),
    ({"action": "change_quantity", "new_quantity": 10}, "no_change"),
    ({"action": "change_price", "new_price": 95}, "no_change"),
    ({"action": "rename"}, "needs_input"),
])
async def test_change_draft_input_checks(po, args, status):
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000010", **args)
    assert r["status"] == status


async def test_change_refuses_delivered_items(po):
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000011", action="delete_order")
    assert r["status"] == "not_possible" and "completely delivered" in r["reason"]
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000011", action="change_quantity", new_quantity=1)
    assert r["status"] == "not_possible"


async def test_change_unknown_order(po):
    r = await run(po, "propose_purchase_order_change", purchase_order="4599999999", action="delete_order")
    assert r["status"] == "not_possible"


# --------------------------------------------------------------------- change: apply

async def test_apply_change_after_confirmation_and_only_once(po):
    d = await run(po, "propose_purchase_order_change", purchase_order="4500000010", action="change_quantity", new_quantity=12)
    assert (await run(po, "apply_purchase_order_change", draft_id=d["draft_id"], user_confirmation="no"))["status"] == "rejected"
    r = await run(po, "apply_purchase_order_change", draft_id=d["draft_id"], user_confirmation="Yes, change it")
    assert r["status"] == "applied" and r["purchase_order"] == "4500000010" and r["items_now"]
    again = await run(po, "apply_purchase_order_change", draft_id=d["draft_id"], user_confirmation="yes")
    assert again["status"] == "already_applied"


async def test_create_and_change_drafts_do_not_mix(po):
    change = await run(po, "propose_purchase_order_change", purchase_order="4500000010", action="delete_order")
    create = await run(po, "propose_purchase_order", material="P001", plant="1010")
    assert (await run(po, "create_purchase_order", draft_id=change["draft_id"], user_confirmation="yes"))["status"] == "rejected"
    assert (await run(po, "apply_purchase_order_change", draft_id=create["draft_id"], user_confirmation="yes"))["status"] == "rejected"


def _capturing(name, calls, result='{"statusCode": 204, "body": ""}', fail=None):
    class _Args(BaseModel):   # the fields the generated update/delete tools declare
        purchaseorder: str | None = None
        purchaseorderitem: str | None = None
        orderquantity: str | None = None
        netpriceamount: str | None = None
        if_match: str | None = None

    async def run_(**kw):
        calls.append((name, {k: v for k, v in kw.items() if v is not None}))
        if fail:
            raise ToolException(fail)
        return result

    return StructuredTool(name=name, description="x", args_schema=_Args, coroutine=run_)


@pytest.mark.parametrize("action,extra,tool,expected", [
    ("change_quantity", {"new_quantity": 12}, "update_a_purchaseorderitem_for_api_purchaseorder_process_srv",
     {"purchaseorder": "4500000010", "purchaseorderitem": "10", "orderquantity": "12", "if_match": "*"}),
    ("change_price", {"new_price": 90}, "update_a_purchaseorderitem_for_api_purchaseorder_process_srv",
     {"purchaseorder": "4500000010", "purchaseorderitem": "10", "netpriceamount": "90.00", "if_match": "*"}),
    ("delete_item", {}, "delete_a_purchaseorderitem_for_api_purchaseorder_process_srv",
     {"purchaseorder": "4500000010", "purchaseorderitem": "10", "if_match": "*"}),
    ("delete_order", {}, "delete_a_purchaseorder_for_api_purchaseorder_process_srv",
     {"purchaseorder": "4500000010", "if_match": "*"}),
])
async def test_apply_sends_exactly_the_drafted_change(action, extra, tool, expected):
    from mcp_providers.agw import get_mcp_tools
    from purchasing import apply_change, propose_change, split_write_tools
    from analytics import DataSource

    read, _ = split_write_tools(await get_mcp_tools())
    ds = DataSource(read)
    calls = []
    writes = [_capturing(n, calls) for n in (
        "update_a_purchaseorderitem_for_api_purchaseorder_process_srv",
        "delete_a_purchaseorderitem_for_api_purchaseorder_process_srv",
        "delete_a_purchaseorder_for_api_purchaseorder_process_srv")]
    d = await propose_change(ds, read, "4500000010", action, **extra)
    r = await apply_change(read, writes, d["draft_id"], "yes")
    assert r["status"] == "applied"
    assert calls == [(tool, expected)]


async def test_apply_refuses_when_the_order_changed_since_the_draft():
    from mcp_providers.agw import get_mcp_tools
    from purchasing import _DRAFTS, apply_change, propose_change, split_write_tools
    from analytics import DataSource

    read, _ = split_write_tools(await get_mcp_tools())
    ds = DataSource(read)
    calls = []
    d = await propose_change(ds, read, "4500000010", "change_quantity", new_quantity=12)
    _DRAFTS[d["draft_id"]]["change"]["snapshot"]["10"] = (7.0, 95.0)   # someone changed the quantity meanwhile
    r = await apply_change(read, [_capturing("update_a_purchaseorderitem_for_api_purchaseorder_process_srv", calls)],
                           d["draft_id"], "yes")
    assert r["status"] == "rejected" and "changed since the draft" in r["reason"]
    assert calls == []


async def test_apply_reports_s4hana_errors():
    from mcp_providers.agw import get_mcp_tools
    from purchasing import apply_change, propose_change, split_write_tools
    from analytics import DataSource

    read, _ = split_write_tools(await get_mcp_tools())
    ds = DataSource(read)
    d = await propose_change(ds, read, "4500000010", "delete_order")
    r = await apply_change(read, [_capturing("delete_a_purchaseorder_for_api_purchaseorder_process_srv", [],
                                                 fail="Purchase order 4500000010 is locked")], d["draft_id"], "yes")
    assert r["status"] == "failed" and "locked" in r["error"]


def test_write_result_checks():
    from analytics import AnalyticsError
    from purchasing import _write_ok

    _write_ok('{"statusCode": 204, "body": ""}')
    _write_ok("")
    with pytest.raises(AnalyticsError):
        _write_ok({"statusCode": 412, "body": "Precondition failed"})


def test_change_tools_hidden_and_confirmation_words():
    from purchasing import is_confirmation

    assert is_confirmation("Yes, delete it") and is_confirmation("apply it")
    assert not is_confirmation("don't delete it")


async def test_update_and_delete_tools_are_write_tools():
    from mcp_providers.agw import get_mcp_tools
    from purchasing import split_write_tools

    read, write = split_write_tools(await get_mcp_tools())
    names = {t.name for t in write}
    assert {"update_a_purchaseorderitem_for_api_purchaseorder_process_srv",
            "delete_a_purchaseorderitem_for_api_purchaseorder_process_srv",
            "delete_a_purchaseorder_for_api_purchaseorder_process_srv"} <= names


async def test_apply_reads_s4hana_fresh_not_from_a_cache():
    """A cached read once hid the applied change; reads around a write must bypass any cache."""
    from mcp_providers.agw import get_mcp_tools
    from purchasing import ITEM_FIELDS, apply_change, propose_change, split_write_tools
    from analytics import OP_PO_ITEM, DataSource

    read, _ = split_write_tools(await get_mcp_tools())
    ds = DataSource(read)
    d = await propose_change(ds, read, "4500000010", "change_quantity", new_quantity=12)
    # poison the draft's cache: if apply used it, the snapshot check would see quantity 7 and refuse
    ds._cache[(OP_PO_ITEM, ITEM_FIELDS, "PurchaseOrder eq '4500000010'", 200)] = [
        {"PurchaseOrder": "4500000010", "PurchaseOrderItem": "10", "OrderQuantity": "7", "NetPriceAmount": "95.00"}]
    r = await apply_change(read, [_capturing("update_a_purchaseorderitem_for_api_purchaseorder_process_srv", [])],
                           d["draft_id"], "yes")
    assert r["status"] == "applied"


async def test_each_tool_call_reads_fresh_data(po, monkeypatch):
    import analytics

    created = []
    original = analytics.DataSource.__init__

    def counting(self, *a, **kw):
        created.append(1)
        original(self, *a, **kw)

    monkeypatch.setattr(analytics.DataSource, "__init__", counting)
    await run(po, "propose_purchase_order", material="P001", plant="1010")
    await run(po, "propose_purchase_order", material="P001", plant="1010")
    assert len(created) >= 2


# --------------------------------------------------------------------- plain-language outcomes

def _change(action, **kw):
    return {"purchase_order": "4500000063", "action": action, "items": ["10"], "currency": "EUR",
            "new_quantity": kw.get("q"), "new_price": kw.get("p")}


_ITEM = {"PurchaseOrderItem": "10", "Material": "TG0013", "Plant": "1010", "OrderQuantity": "5",
         "PurchaseOrderQuantityUnit": "PC", "NetPriceAmount": "20.00", "NetPriceQuantity": "1"}


def test_explain_delete_says_the_order_stays_visible():
    from purchasing import _explain_applied

    r = _explain_applied(_change("delete_order"), [])
    assert "marked as deleted" in r["what_happened"]
    assert "stays visible" in r["what_it_means"] and "no longer count as incoming supply" in r["what_it_means"]
    r = _explain_applied(_change("delete_item"), [])
    assert "Item 10" in r["what_happened"] and "marked as deleted" in r["what_happened"]


def test_explain_delete_that_did_not_take_effect():
    from purchasing import _explain_applied

    assert "still shows open items" in _explain_applied(_change("delete_order"), [_ITEM])["what_happened"]
    assert "still open" in _explain_applied(_change("delete_item"), [_ITEM])["what_happened"]


def test_explain_quantity_and_price_changes_against_what_s4hana_shows():
    from purchasing import _explain_applied

    r = _explain_applied(_change("change_quantity", q="5"), [_ITEM])
    assert r["what_happened"] == "Item 10 of purchase order 4500000063 now has quantity 5 PC."
    assert "100.00 EUR" in r["what_it_means"]
    stale = _explain_applied(_change("change_quantity", q="6"), [_ITEM])
    assert "still shows quantity 5 instead of 6" in stale["what_happened"]
    r = _explain_applied(_change("change_price", p="20.00"), [_ITEM])
    assert "net price 20.00 EUR per 1 PC" in r["what_happened"]
    assert "could not be read back" in _explain_applied(_change("change_price", p="1.00"), [])["what_happened"]


async def test_created_result_is_in_plain_words(po):
    d = await run(po, "propose_purchase_order", material="P001", plant="1010")
    r = await run(po, "create_purchase_order", draft_id=d["draft_id"], user_confirmation="yes")
    assert r["processing_status"] == "waiting for approval"
    assert r["what_happened"].startswith("Purchase order 4500000099 was created: 10 AU of P001 for plant 1010")
    assert "incoming supply" in r["what_it_means"]


async def test_change_draft_describes_the_change(po):
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000010", action="delete_order")
    assert r["proposed_change"] == "Purchase order 4500000010: delete the whole purchase order (1 item(s))."
    assert "marked as deleted" in r["deletion_note"]
    r = await run(po, "propose_purchase_order_change", purchase_order="4500000010", action="change_quantity", new_quantity=12)
    assert r["proposed_change"] == "Purchase order 4500000010: change the quantity of item 10 to 12."
    assert r["deletion_note"] is None
