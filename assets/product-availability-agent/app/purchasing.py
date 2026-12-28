"""Purchase order proposals and changes with a human confirmation step.

The agent may write purchase orders in S/4HANA in two ways, both in two steps.

Create a standard purchase order that replenishes a shortage:

1. ``propose_purchase_order`` reads live data through the MCP tools (plant
   data, stock, open sales demand, open purchase orders, the last purchase
   order for the material) and stores a draft. Nothing is written.
2. ``create_purchase_order`` posts a stored draft, and only with the user's
   own confirming words. The purchase order number is always left empty so
   S/4HANA assigns it from its number range.

Change an existing purchase order (item quantity, item net price, delete an
item, or delete the whole order):

1. ``propose_purchase_order_change`` reads the order and its items, refuses
   items that are deleted, completely delivered or finally invoiced, and
   stores a change draft showing before and after. Nothing is written.
2. ``apply_purchase_order_change`` applies a stored change draft, only with
   the user's own confirming words, and only if the item still looks exactly
   as it did in the draft (otherwise someone changed it in between).

The raw MCP write tools (create_/update_/delete_/batch_) are never given to
the LLM: ``split_write_tools`` removes them from its tool list, and only this
module calls them, with payloads built in code.

Milestones (logged as ``[Mx.achieved|missed]``):
  M4  purchase order draft prepared
  M5  purchase order created in S/4HANA after user confirmation
  M6  purchase order change draft prepared
  M7  purchase order change applied in S/4HANA after user confirmation
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections import defaultdict
from typing import Any, Sequence

from langchain_core.tools import BaseTool, StructuredTool
from opentelemetry import trace
from pydantic import BaseModel, Field

from analytics import (OP_PO_ITEM, OP_PRODUCT, OP_STOCK, OP_VALUATION, OPEN_SD_STATUSES, OP_SO_ITEM,
                       SERVICE_PRODUCT_TYPES, AnalyticsError, DataSource, num, quote, r2)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

OP_PRODUCT_PLANT = "list_a_productplant_for_api_product_srv"
OP_PO_GET = "get_a_purchaseorder_for_api_purchaseorder_process_srv"
OP_PO_CREATE = "create_a_purchaseorder_for_api_purchaseorder_process_srv"
OP_PO_ITEM_UPDATE = "update_a_purchaseorderitem_for_api_purchaseorder_process_srv"
OP_PO_ITEM_DELETE = "delete_a_purchaseorderitem_for_api_purchaseorder_process_srv"
OP_PO_DELETE = "delete_a_purchaseorder_for_api_purchaseorder_process_srv"
CHANGE_ACTIONS = ("change_quantity", "change_price", "delete_item", "delete_order")

# batch_ is included: an OData $batch can carry creates, changes and deletes.
WRITE_PREFIXES = ("create_", "update_", "delete_", "batch_")
EXTERNAL_PROCUREMENT = {"F", "X"}      # F = external procurement, X = both
PO_TYPE = "NB"                          # standard purchase order
DRAFT_TTL_SECONDS = 30 * 60
MAX_DRAFTS = 200

# Purchase order processing status (PurchasingProcessingStatus) in words, for the user.
PROCESSING_STATUS = {"01": "in preparation", "02": "active", "03": "waiting for approval",
                     "05": "released to the supplier", "08": "rejected"}

_CONFIRM = re.compile(r"\b(yes|yep|confirm(ed)?|approve(d)?|go ahead|proceed|(create|change|update|delete|apply) it|do it|ok(ay)?)\b", re.I)
_DECLINE = re.compile(r"\b(no|not|don'?t|do not|cancel|stop|wait)\b", re.I)

# Drafts live in this process only. They expire after DRAFT_TTL_SECONDS.
_DRAFTS: dict[str, dict] = {}


def split_write_tools(tools: Sequence[BaseTool]) -> tuple[list[BaseTool], list[BaseTool]]:
    """Split MCP tools into (read tools for the LLM, write tools kept for code)."""
    read, write = [], []
    for t in tools:
        base = t.name.split("__")[-1]
        (write if base.startswith(WRITE_PREFIXES) else read).append(t)
    return read, write


def is_confirmation(text: str | None) -> bool:
    """True only for a clear yes without a negation."""
    if not text or not text.strip():
        return False
    return bool(_CONFIRM.search(text)) and not _DECLINE.search(text)


def _purge_drafts(now: float) -> None:
    for key in [k for k, d in _DRAFTS.items() if now - d["created_at"] > DRAFT_TTL_SECONDS]:
        del _DRAFTS[key]
    while len(_DRAFTS) > MAX_DRAFTS:
        del _DRAFTS[min(_DRAFTS, key=lambda k: _DRAFTS[k]["created_at"])]


def _single(raw: Any) -> dict:
    """Extract one OData v2 entity from an MCP tool result."""
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise AnalyticsError("unexpected result from S/4HANA")
    if data.get("statusCode", 200) >= 400:
        raise AnalyticsError(f"S/4HANA returned HTTP {data.get('statusCode')}: {str(data.get('body'))[:400]}")
    body = data.get("body", data)
    if isinstance(body, str):
        body = json.loads(body)
    entity = body.get("d", body) if isinstance(body, dict) else {}
    return {k: v for k, v in entity.items() if k != "__metadata"} if isinstance(entity, dict) else {}


def _fmt_qty(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _tool(tools: Sequence[BaseTool], operation: str) -> BaseTool:
    for t in tools:
        if t.name == operation or t.name.endswith("__" + operation) or t.name.endswith(operation):
            return t
    raise AnalyticsError(f"The tool '{operation}' is not available (its MCP server is not connected).")


# --------------------------------------------------------------------------- step 1: draft

async def propose(ds: DataSource, read_tools: Sequence[BaseTool], material: str, plant: str,
                  quantity: float | None = None, supplier: str | None = None,
                  purchasing_organization: str | None = None, company_code: str | None = None) -> dict:
    with tracer.start_as_current_span("purchasing.propose"):
        mf = f"Material eq {quote(material)}"
        pf = f"Product eq {quote(material)}"
        plant_rows = [r for r in await ds.fetch(
            OP_PRODUCT_PLANT, "Product,Plant,ProcurementType,PurchasingGroup,MRPType", f"{pf} and Plant eq {quote(plant)}", 10)
            if r.get("Product") == material and r.get("Plant") == plant]
        if not plant_rows:
            logger.info("[M4.missed]: %s is not maintained in plant %s", material, plant)
            return {"status": "not_possible", "reason": f"Material {material} is not maintained in plant {plant}."}
        pp = plant_rows[0]
        master = [r for r in await ds.fetch(OP_PRODUCT, "Product,ProductType,BaseUnit", pf, 5) if r.get("Product") == material]
        m = master[0] if master else {}
        if m.get("ProductType") in SERVICE_PRODUCT_TYPES:
            return {"status": "not_possible", "reason": f"{material} is a service product; it is not bought into stock."}
        if pp.get("ProcurementType") not in EXTERNAL_PROCUREMENT:
            return {"status": "not_possible",
                    "reason": f"{material} is not externally procured in plant {plant} "
                              f"(procurement type '{pp.get('ProcurementType') or 'none'}'), so it is not bought with a purchase order."}

        stock = await ds.fetch(OP_STOCK, "Material,Plant,InventoryStockType,MatlWrhsStkQtyInMatlBaseUnit,MaterialBaseUnit",
                               f"{mf} and Plant eq {quote(plant)}")
        sales = await ds.fetch(OP_SO_ITEM, "SalesOrder,Material,ProductionPlant,RequestedQuantity,RequestedQuantityUnit,SDProcessStatus", mf)
        po_items = await ds.fetch(OP_PO_ITEM, "PurchaseOrder,PurchaseOrderItem,Material,Plant,OrderQuantity,"
                                              "PurchaseOrderQuantityUnit,NetPriceAmount,DocumentCurrency,IsCompletelyDelivered", mf)
        available = sum(num(r.get("MatlWrhsStkQtyInMatlBaseUnit")) for r in stock
                        if r.get("Material") == material and r.get("Plant") == plant and r.get("InventoryStockType") == "01")
        open_sales = [r for r in sales if r.get("Material") == material and r.get("SDProcessStatus") in OPEN_SD_STATUSES
                      and (r.get("ProductionPlant") or plant) == plant]
        demand = sum(num(r.get("RequestedQuantity")) for r in open_sales)
        plant_pos = [r for r in po_items if r.get("Material") == material and r.get("Plant") == plant]
        incoming = sum(num(r.get("OrderQuantity")) for r in plant_pos if not r.get("IsCompletelyDelivered"))
        gap = max(demand - available - incoming, 0.0)

        if quantity is None:
            if gap <= 0:
                return {"status": "no_shortage", "material": material, "plant": plant,
                        "open_demand": r2(demand), "available_stock": r2(available), "incoming_supply": r2(incoming),
                        "reason": "Stock plus open purchase orders already cover open demand. Give a quantity to order anyway."}
            quantity = gap
        if quantity <= 0:
            return {"status": "needs_input", "missing": ["quantity"], "reason": "The quantity must be greater than zero."}

        # Copy supplier, organisation and price from the latest purchase order for this material and plant.
        last_item = max(plant_pos, key=lambda r: (r.get("PurchaseOrder", ""), r.get("PurchaseOrderItem", "")), default=None)
        header: dict = {}
        if last_item:
            header = _single(await _tool(read_tools, OP_PO_GET).ainvoke({
                "purchaseorder": last_item["PurchaseOrder"],
                "select": "PurchaseOrder,CompanyCode,Supplier,PurchasingOrganization,PurchasingGroup,DocumentCurrency"}))
        supplier = supplier or header.get("Supplier")
        purchasing_organization = purchasing_organization or header.get("PurchasingOrganization")
        company_code = company_code or header.get("CompanyCode")
        missing = [n for n, v in (("supplier", supplier), ("purchasing_organization", purchasing_organization),
                                  ("company_code", company_code)) if not v]
        if missing:
            logger.info("[M4.missed]: draft for %s/%s needs %s", material, plant, ", ".join(missing))
            return {"status": "needs_input", "missing": missing, "material": material, "plant": plant,
                    "reason": f"{material} has never been ordered for plant {plant}, so there is no purchase order "
                              f"to copy from. Ask the user for: {', '.join(missing)}."}

        if last_item and num(last_item.get("NetPriceAmount")) > 0:
            price, currency = num(last_item["NetPriceAmount"]), last_item.get("DocumentCurrency") or header.get("DocumentCurrency")
            price_basis = f"last purchase order {last_item['PurchaseOrder']}"
        else:
            val = [v for v in await ds.fetch(OP_VALUATION, "Product,ValuationArea,StandardPrice,Currency", pf, 20)
                   if v.get("Product") == material and v.get("ValuationArea") == plant]
            price = num(val[0]["StandardPrice"]) if val else 0.0
            currency = (val[0].get("Currency") if val else None) or header.get("DocumentCurrency")
            price_basis = "standard price" if val else "none"
        if not currency:
            return {"status": "needs_input", "missing": ["currency"], "reason": "No currency found for the price."}
        unit = (last_item or {}).get("PurchaseOrderQuantityUnit") or m.get("BaseUnit")

        draft = {
            "company_code": company_code, "purchase_order_type": PO_TYPE, "supplier": supplier,
            "purchasing_organization": purchasing_organization,
            "purchasing_group": pp.get("PurchasingGroup") or header.get("PurchasingGroup"),
            "currency": currency,
            "item": {"material": material, "plant": plant, "quantity": _fmt_qty(quantity), "unit": unit,
                     "net_price": f"{price:.2f}", "value": r2(quantity * price)},
        }
        now = time.time()
        _purge_drafts(now)
        draft_id = "PO-DRAFT-" + uuid.uuid4().hex[:8].upper()
        _DRAFTS[draft_id] = {"draft": draft, "created_at": now, "created_po": None}
        logger.info("[M4.achieved]: draft %s prepared for %s %s in plant %s", draft_id, _fmt_qty(quantity), material, plant)
        return {
            "status": "draft", "draft_id": draft_id, "purchase_order": draft,
            "basis": {"open_demand": r2(demand), "open_sales_orders": sorted({r.get("SalesOrder") for r in open_sales})[:10],
                      "available_stock": r2(available), "incoming_supply": r2(incoming), "shortage": r2(gap),
                      "copied_from": f"purchase order {last_item['PurchaseOrder']}" if last_item else "user input",
                      "price_basis": price_basis},
            "next_step": "Nothing has been written. Show this draft to the user and ask them to confirm. Call "
                         "create_purchase_order only after the user explicitly says yes, passing their exact words.",
            "expires_in_minutes": DRAFT_TTL_SECONDS // 60,
        }


# --------------------------------------------------------------------------- step 2: create

def _declared_type(schema) -> str:
    """JSON-schema type of an argument, looking inside anyOf/oneOf (optional args are [T, null]).

    Defaults to "array": the deployed purchase order service takes the items as a list.
    """
    if not isinstance(schema, dict):
        return "array"
    declared = schema.get("type")
    if isinstance(declared, list):
        declared = next((t for t in declared if t != "null"), None)
    if isinstance(declared, str):
        return declared
    for option in schema.get("anyOf") or schema.get("oneOf") or []:
        found = _declared_type(option) if isinstance(option, dict) and option.get("type") != "null" else None
        if found:
            return found
    return "array"


def build_payload(draft: dict, item_type: str | None = "array") -> dict:
    """Payload for the generated create tool; the item block follows the type the tool declares.

    array -> plain list of items, string -> JSON text of that list, anything else -> OData {"results": [...]}.
    """
    item = draft["item"]
    rows = [{
        "PurchaseOrderItem": "10", "Material": item["material"], "Plant": item["plant"],
        "OrderQuantity": item["quantity"], "PurchaseOrderQuantityUnit": item["unit"],
        "NetPriceAmount": item["net_price"], "DocumentCurrency": draft["currency"],
    }]
    items = rows if item_type in ("array", "string") else {"results": rows}
    return {
        "purchaseorder": "",   # empty key: S/4HANA assigns the number from its number range
        "companycode": draft["company_code"], "purchaseordertype": draft["purchase_order_type"],
        "supplier": draft["supplier"], "purchasingorganization": draft["purchasing_organization"],
        "purchasinggroup": draft["purchasing_group"], "documentcurrency": draft["currency"],
        "to_purchaseorderitem": json.dumps(items) if item_type == "string" else items,
    }


async def create(write_tools: Sequence[BaseTool], draft_id: str, user_confirmation: str) -> dict:
    with tracer.start_as_current_span("purchasing.create"):
        _purge_drafts(time.time())
        entry = _DRAFTS.get(draft_id)
        if not entry or entry.get("kind", "create") != "create":
            return {"status": "rejected", "reason": f"Draft {draft_id} does not exist or has expired. Prepare a new draft."}
        if entry["created_po"]:
            return {"status": "already_created", "purchase_order": entry["created_po"],
                    "reason": "This draft was already posted; no second purchase order was created."}
        if not is_confirmation(user_confirmation):
            logger.info("[M5.missed]: draft %s not confirmed by the user", draft_id)
            return {"status": "rejected",
                    "reason": "The user has not clearly confirmed. Ask them to confirm the draft before creating it."}
        tool = _tool(write_tools, OP_PO_CREATE)
        item_type = _declared_type((getattr(tool, "args", {}) or {}).get("to_purchaseorderitem"))
        payload = build_payload(entry["draft"], item_type=item_type)
        try:
            created = _single(await tool.ainvoke(payload))
        except AnalyticsError as e:
            logger.info("[M5.missed]: S/4HANA rejected draft %s: %s", draft_id, e)
            return {"status": "failed", "error": str(e)}
        except Exception as e:  # tool errors come back as exceptions from the MCP adapter
            logger.info("[M5.missed]: S/4HANA rejected draft %s: %s", draft_id, e)
            return {"status": "failed", "error": str(e)}
        number = created.get("PurchaseOrder")
        if not number:
            return {"status": "failed", "error": "S/4HANA did not return a purchase order number."}
        entry["created_po"] = number
        logger.info("[M5.achieved]: purchase order %s created from draft %s", number, draft_id)
        d = entry["draft"]
        status = PROCESSING_STATUS.get(created.get("PurchasingProcessingStatus") or "", "created")
        return {"status": "created", "purchase_order": number, "draft_id": draft_id,
                "processing_status": status, "summary": d,
                "what_happened": f"Purchase order {number} was created: {d['item']['quantity']} {d['item']['unit']} of "
                                 f"{d['item']['material']} for plant {d['item']['plant']} from supplier {d['supplier']}, "
                                 f"{d['item']['value']:.2f} {d['currency']} in total. Its status is: {status}.",
                "what_it_means": f"The quantity now counts as incoming supply for {d['item']['material']} in plant "
                                 f"{d['item']['plant']}."}


# --------------------------------------------------------------------------- change: draft

ITEM_FIELDS = ("PurchaseOrder,PurchaseOrderItem,Material,Plant,OrderQuantity,PurchaseOrderQuantityUnit,NetPriceAmount,"
               "NetPriceQuantity,DocumentCurrency,PurchasingDocumentDeletionCode,IsCompletelyDelivered,IsFinallyInvoiced")


def _item_view(r: dict) -> dict:
    qty, price, per = num(r.get("OrderQuantity")), num(r.get("NetPriceAmount")), num(r.get("NetPriceQuantity")) or 1.0
    return {"item": r.get("PurchaseOrderItem"), "material": r.get("Material"), "plant": r.get("Plant"),
            "quantity": _fmt_qty(qty), "unit": r.get("PurchaseOrderQuantityUnit"), "net_price": f"{price:.2f}",
            "price_unit": _fmt_qty(per), "value": r2(qty * price / per)}


def _blocked(r: dict) -> str | None:
    if r.get("PurchasingDocumentDeletionCode"):
        return f"item {r.get('PurchaseOrderItem')} is already deleted or blocked"
    if r.get("IsCompletelyDelivered"):
        return f"item {r.get('PurchaseOrderItem')} is completely delivered"
    if r.get("IsFinallyInvoiced"):
        return f"item {r.get('PurchaseOrderItem')} is finally invoiced"
    return None


async def _read_order(ds: DataSource, read_tools: Sequence[BaseTool], purchase_order: str) -> tuple[dict, list[dict]]:
    header = _single(await _tool(read_tools, OP_PO_GET).ainvoke({
        "purchaseorder": purchase_order,
        "select": "PurchaseOrder,CompanyCode,Supplier,PurchasingOrganization,PurchasingGroup,DocumentCurrency,"
                  "PurchasingProcessingStatus"}))
    items = [r for r in await ds.fetch(OP_PO_ITEM, ITEM_FIELDS, f"PurchaseOrder eq {quote(purchase_order)}", 200)
             if r.get("PurchaseOrder") == purchase_order]
    return header, sorted(items, key=lambda r: r.get("PurchaseOrderItem", ""))


async def propose_change(ds: DataSource, read_tools: Sequence[BaseTool], purchase_order: str, action: str,
                         item: str | None = None, new_quantity: float | None = None,
                         new_price: float | None = None) -> dict:
    with tracer.start_as_current_span("purchasing.propose_change"):
        if action not in CHANGE_ACTIONS:
            return {"status": "needs_input", "missing": ["action"], "reason": f"action must be one of {', '.join(CHANGE_ACTIONS)}."}
        try:
            header, items = await _read_order(ds, read_tools, purchase_order)
        except AnalyticsError as e:
            logger.info("[M6.missed]: purchase order %s not readable: %s", purchase_order, e)
            return {"status": "not_possible", "reason": f"Purchase order {purchase_order} was not found: {e}"}
        if not header.get("PurchaseOrder"):
            return {"status": "not_possible", "reason": f"Purchase order {purchase_order} was not found."}
        active = [r for r in items if not r.get("PurchasingDocumentDeletionCode")]
        if not active:
            return {"status": "not_possible",
                    "reason": f"Purchase order {purchase_order} has no items left in S/4HANA. Its items were most likely "
                              "deleted (the purchase order API does not return deleted items), so there is nothing to change."}

        if action == "delete_order":
            blocked = [b for b in map(_blocked, active) if b]
            if blocked:
                return {"status": "not_possible", "reason": f"Purchase order {purchase_order} cannot be deleted: {'; '.join(blocked)}."}
            targets, before, after = active, [_item_view(r) for r in active], []
        else:
            if item is None and len(active) == 1:
                item = active[0].get("PurchaseOrderItem")
            item = str(item).lstrip("0") if item is not None else None
            match = [r for r in active if (r.get("PurchaseOrderItem") or "").lstrip("0") == item]
            if not match:
                return {"status": "needs_input", "missing": ["item"],
                        "items": [_item_view(r) for r in active],
                        "reason": f"Say which item of purchase order {purchase_order} to change."}
            target = match[0]
            if (why := _blocked(target)):
                return {"status": "not_possible", "reason": f"Purchase order {purchase_order}: {why}, so it cannot be changed."}
            before = [_item_view(target)]
            targets = [target]
            if action == "change_quantity":
                if new_quantity is None or new_quantity <= 0:
                    return {"status": "needs_input", "missing": ["new_quantity"], "reason": "Give the new quantity (greater than zero)."}
                if abs(new_quantity - num(target.get("OrderQuantity"))) < 1e-9:
                    return {"status": "no_change", "reason": f"Item {target.get('PurchaseOrderItem')} already has quantity {_fmt_qty(new_quantity)}."}
                after = [_item_view({**target, "OrderQuantity": new_quantity})]
            elif action == "change_price":
                if new_price is None or new_price <= 0:
                    return {"status": "needs_input", "missing": ["new_price"], "reason": "Give the new net price (greater than zero)."}
                if abs(new_price - num(target.get("NetPriceAmount"))) < 0.005:
                    return {"status": "no_change", "reason": f"Item {target.get('PurchaseOrderItem')} already has net price {new_price:.2f}."}
                after = [_item_view({**target, "NetPriceAmount": new_price})]
            else:
                after = []

        change = {"purchase_order": purchase_order, "action": action, "supplier": header.get("Supplier"),
                  "currency": header.get("DocumentCurrency"),
                  "items": [r.get("PurchaseOrderItem") for r in targets],
                  "new_quantity": _fmt_qty(new_quantity) if action == "change_quantity" else None,
                  "new_price": f"{new_price:.2f}" if action == "change_price" else None,
                  # snapshot used to refuse the change if the item moved on before the user confirmed
                  "snapshot": {r.get("PurchaseOrderItem"): (num(r.get("OrderQuantity")), num(r.get("NetPriceAmount"))) for r in targets}}
        value_before = r2(sum(v["value"] for v in before))
        value_after = r2(sum(v["value"] for v in after))
        now = time.time()
        _purge_drafts(now)
        draft_id = "PO-CHANGE-" + uuid.uuid4().hex[:8].upper()
        _DRAFTS[draft_id] = {"kind": "change", "change": change, "created_at": now, "created_po": None}
        logger.info("[M6.achieved]: change draft %s prepared: %s on purchase order %s", draft_id, action, purchase_order)
        what = {"change_quantity": f"change the quantity of item {change['items'][0]} to {change['new_quantity']}",
                "change_price": f"change the net price of item {change['items'][0]} to {change['new_price']} {change['currency'] or ''}",
                "delete_item": f"delete item {change['items'][0]}",
                "delete_order": f"delete the whole purchase order ({len(targets)} item(s))"}[action]
        return {
            "status": "change_draft", "draft_id": draft_id, "purchase_order": purchase_order, "action": action,
            "proposed_change": f"Purchase order {purchase_order}: {what}.",
            "deletion_note": ("S/4HANA does not erase purchase orders: deleted items stay visible in Manage Purchase "
                              "Orders, marked as deleted, and stop counting as incoming supply.")
                             if action.startswith("delete") else None,
            "supplier": header.get("Supplier"), "currency": header.get("DocumentCurrency"),
            "before": before, "after": after if action != "delete_order" else "whole purchase order deleted",
            "value_before": value_before, "value_after": value_after, "value_change": r2(value_after - value_before),
            "next_step": "Nothing has been written. Show before and after to the user and ask them to confirm. Call "
                         "apply_purchase_order_change only after the user explicitly says yes, passing their exact words.",
            "expires_in_minutes": DRAFT_TTL_SECONDS // 60,
        }


# --------------------------------------------------------------------------- change: apply

def _explain_applied(c: dict, after_items: list[dict]) -> dict:
    """Plain-language outcome of an applied change, checked against what S/4HANA shows now."""
    po, items = c["purchase_order"], c["items"]
    now = {r.get("PurchaseOrderItem"): r for r in after_items}
    kept_note = (f"S/4HANA never erases a purchase order: it marks it as deleted. Purchase order {po} therefore stays "
                 "visible in the Manage Purchase Orders app, marked as deleted, for audit purposes.")
    if c["action"] == "delete_order":
        gone = not any(i in now for i in items)
        return {"what_happened": f"All items of purchase order {po} are marked as deleted." if gone else
                                 f"S/4HANA accepted the deletion, but purchase order {po} still shows open items.",
                "what_it_means": f"{kept_note} Its quantities no longer count as incoming supply."}
    if c["action"] == "delete_item":
        gone = items[0] not in now
        return {"what_happened": f"Item {items[0]} of purchase order {po} is marked as deleted." if gone else
                                 f"S/4HANA accepted the deletion, but item {items[0]} of purchase order {po} is still open.",
                "what_it_means": f"The item stays visible in Manage Purchase Orders, marked as deleted, and its quantity "
                                 f"no longer counts as incoming supply."}
    r = now.get(items[0])
    if not r:
        return {"what_happened": f"The change was sent, but item {items[0]} of purchase order {po} could not be read back.",
                "what_it_means": "Check the purchase order in the Manage Purchase Orders app."}
    v = _item_view(r)
    field, wanted, got = (("quantity", c["new_quantity"], v["quantity"]) if c["action"] == "change_quantity"
                          else ("net price", c["new_price"], v["net_price"]))
    ok = num(wanted) == num(got)
    return {"what_happened": (f"Item {items[0]} of purchase order {po} now has {field} {got}" +
                              (f" {v['unit']}." if field == "quantity" else f" {c['currency'] or ''} per {v['price_unit']} {v['unit']}.")
                              if ok else f"S/4HANA accepted the change, but item {items[0]} still shows {field} {got} instead of {wanted}."),
            "what_it_means": f"The item is now worth {v['value']:.2f} {c['currency'] or ''}." +
                             (" The new quantity counts as incoming supply." if field == "quantity" else "")}


def _write_ok(raw: Any) -> None:
    """Raise if an update/delete tool result reports an HTTP error; 204 with an empty body is success."""
    data = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("{") else raw
    if isinstance(data, dict) and int(data.get("statusCode", 200) or 200) >= 400:
        raise AnalyticsError(f"S/4HANA returned HTTP {data.get('statusCode')}: {str(data.get('body'))[:400]}")


def _arg(tool: BaseTool, name: str, value: Any) -> Any:
    """Send numbers as numbers or strings, whichever the tool declares (OData decimals are usually strings)."""
    t = _declared_type((getattr(tool, "args", {}) or {}).get(name)) if (getattr(tool, "args", {}) or {}).get(name) else "string"
    return float(value) if t in ("number", "integer") else str(value)


async def apply_change(read_tools: Sequence[BaseTool], write_tools: Sequence[BaseTool],
                       draft_id: str, user_confirmation: str) -> dict:
    """Apply a confirmed change draft. Reads S/4HANA uncached before and after writing."""
    with tracer.start_as_current_span("purchasing.apply_change"):
        _purge_drafts(time.time())
        entry = _DRAFTS.get(draft_id)
        if not entry or entry.get("kind") != "change":
            return {"status": "rejected", "reason": f"Change draft {draft_id} does not exist or has expired. Prepare a new one."}
        if entry["created_po"]:
            return {"status": "already_applied", "purchase_order": entry["change"]["purchase_order"],
                    "reason": "This change was already applied; nothing was written again."}
        if not is_confirmation(user_confirmation):
            logger.info("[M7.missed]: change draft %s not confirmed by the user", draft_id)
            return {"status": "rejected",
                    "reason": "The user has not clearly confirmed. Ask them to confirm the change before applying it."}
        c = entry["change"]
        po = c["purchase_order"]

        # Refuse if the order moved on since the draft (another user, a goods receipt, an invoice).
        _, items = await _read_order(DataSource(read_tools), read_tools, po)   # fresh, never cached
        current = {r.get("PurchaseOrderItem"): r for r in items}
        for it, (qty, price) in c["snapshot"].items():
            r = current.get(it)
            if not r or _blocked(r) or abs(num(r.get("OrderQuantity")) - qty) > 1e-9 or abs(num(r.get("NetPriceAmount")) - price) > 0.005:
                logger.info("[M7.missed]: purchase order %s item %s changed since draft %s", po, it, draft_id)
                return {"status": "rejected", "reason": f"Purchase order {po} item {it} changed since the draft was made. "
                                                        "Prepare a new change draft."}
        try:
            if c["action"] == "delete_order":
                _write_ok(await _tool(write_tools, OP_PO_DELETE).ainvoke({"purchaseorder": po, "if_match": "*"}))
            elif c["action"] == "delete_item":
                _write_ok(await _tool(write_tools, OP_PO_ITEM_DELETE).ainvoke(
                    {"purchaseorder": po, "purchaseorderitem": c["items"][0], "if_match": "*"}))
            else:
                tool = _tool(write_tools, OP_PO_ITEM_UPDATE)
                args = {"purchaseorder": po, "purchaseorderitem": c["items"][0], "if_match": "*"}
                if c["action"] == "change_quantity":
                    args["orderquantity"] = _arg(tool, "orderquantity", c["new_quantity"])
                else:
                    args["netpriceamount"] = _arg(tool, "netpriceamount", c["new_price"])
                _write_ok(await tool.ainvoke(args))
        except Exception as e:  # MCP adapter raises ToolException on HTTP errors
            logger.info("[M7.missed]: S/4HANA rejected change %s: %s", draft_id, e)
            return {"status": "failed", "error": str(e)}

        entry["created_po"] = po
        _, after_items = await _read_order(DataSource(read_tools), read_tools, po)   # fresh read of the result
        logger.info("[M7.achieved]: %s applied to purchase order %s from draft %s", c["action"], po, draft_id)
        return {"status": "applied", "purchase_order": po, "action": c["action"], "draft_id": draft_id,
                "items_now": [_item_view(r) for r in after_items], **_explain_applied(c, after_items)}


# --------------------------------------------------------------------------- tool factory

class _ProposeIn(BaseModel):
    material: str = Field(description="Material number, case-sensitive, e.g. TG10")
    plant: str = Field(description="Plant that needs the material, e.g. 1010")
    quantity: float | None = Field(default=None, description="Quantity to order; leave empty to order the shortage")
    supplier: str | None = Field(default=None, description="Supplier number; only if the user gives one")
    purchasing_organization: str | None = Field(default=None, description="Only when asked for (no earlier PO)")
    company_code: str | None = Field(default=None, description="Only when asked for (no earlier PO)")


class _CreateIn(BaseModel):
    draft_id: str = Field(description="The draft_id returned by propose_purchase_order")
    user_confirmation: str = Field(description="The user's own words confirming this draft, quoted exactly")


class _ChangeIn(BaseModel):
    purchase_order: str = Field(description="Purchase order number, e.g. 4500000062")
    action: str = Field(description="One of: change_quantity, change_price, delete_item, delete_order")
    item: str | None = Field(default=None, description="Item number, e.g. 10; may be omitted if the order has one item")
    new_quantity: float | None = Field(default=None, description="New order quantity, for change_quantity")
    new_price: float | None = Field(default=None, description="New net price per price unit, for change_price")


class _ApplyIn(BaseModel):
    draft_id: str = Field(description="The draft_id returned by propose_purchase_order_change")
    user_confirmation: str = Field(description="The user's own words confirming this change, quoted exactly")


def get_purchasing_tools(read_tools: Sequence[BaseTool], write_tools: Sequence[BaseTool]) -> list[StructuredTool]:
    # A new DataSource (and so an empty cache) per call: drafts must reflect S/4HANA as it is now.

    async def _propose(**kw: Any) -> str:
        try:
            return json.dumps(await propose(DataSource(read_tools), read_tools, **kw), ensure_ascii=False, default=str)
        except AnalyticsError as e:
            logger.info("[M4.missed]: %s", e)
            return json.dumps({"status": "error", "error": str(e)})

    async def _create(**kw: Any) -> str:
        try:
            return json.dumps(await create(write_tools, **kw), ensure_ascii=False, default=str)
        except AnalyticsError as e:
            return json.dumps({"status": "error", "error": str(e)})

    async def _propose_change(**kw: Any) -> str:
        try:
            return json.dumps(await propose_change(DataSource(read_tools), read_tools, **kw), ensure_ascii=False, default=str)
        except AnalyticsError as e:
            logger.info("[M6.missed]: %s", e)
            return json.dumps({"status": "error", "error": str(e)})

    async def _apply_change(**kw: Any) -> str:
        try:
            return json.dumps(await apply_change(read_tools, write_tools, **kw), ensure_ascii=False, default=str)
        except AnalyticsError as e:
            return json.dumps({"status": "error", "error": str(e)})

    return [
        StructuredTool(
            name="propose_purchase_order",
            description="Prepare (but do not create) a standard purchase order that replenishes a material in a plant. "
                        "Reads live demand, stock and open purchase orders, orders the shortage by default, and copies "
                        "supplier, organisation and price from the latest purchase order. Returns a draft_id. "
                        "Use when the user wants to reorder, replenish or raise a PO.",
            args_schema=_ProposeIn, coroutine=_propose, handle_tool_error=True),
        StructuredTool(
            name="create_purchase_order",
            description="Create the purchase order of a draft in S/4HANA. ONLY call this after showing the draft and "
                        "the user explicitly confirmed it in their latest message; pass their exact words.",
            args_schema=_CreateIn, coroutine=_create, handle_tool_error=True),
        StructuredTool(
            name="propose_purchase_order_change",
            description="Prepare (but do not apply) a change to an existing purchase order: change_quantity or "
                        "change_price of one item, delete_item, or delete_order. Reads the order live, refuses items "
                        "that are delivered, invoiced or already deleted, and returns before/after with a draft_id.",
            args_schema=_ChangeIn, coroutine=_propose_change, handle_tool_error=True),
        StructuredTool(
            name="apply_purchase_order_change",
            description="Apply a purchase order change draft in S/4HANA. ONLY call this after showing before/after "
                        "and the user explicitly confirmed it in their latest message; pass their exact words.",
            args_schema=_ApplyIn, coroutine=_apply_change, handle_tool_error=True),
    ]
