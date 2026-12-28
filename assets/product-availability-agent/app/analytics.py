"""Product analytics tools.

These tools turn raw S/4HANA data into decision-ready answers. They never call
SAP APIs directly: every record is read through the solution's MCP tools
(Material Stock, Product Master, Sales Order, Purchase Order), which are passed
in at request time. All arithmetic (sums, rankings, coverage, values) happens
here in code, so the LLM explains numbers instead of computing them.

Milestones (logged as ``[Mx.achieved|missed]``):
  M1  live data retrieved through MCP
  M2  analysis computed
  M3  insight package returned to the agent
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from typing import Any, Awaitable, Callable, Sequence

from langchain_core.tools import BaseTool, StructuredTool
from opentelemetry import trace
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

PAGE_SIZE = 40          # keeps each MCP response well below the response-size cap
MAX_ROWS = 2000         # hard ceiling per dataset
PARALLEL_PAGES = 4

# S/4HANA codes used in the analysis
OPEN_SD_STATUSES = {"A", "B"}          # A = not yet processed, B = partially processed
STOCK_TYPE_LABELS = {
    "01": "unrestricted", "02": "quality inspection", "03": "returns",
    "04": "in transfer", "07": "blocked", "": "unspecified",
}

# Operations the analytics need, matched against the MCP tool name suffix.
OP_STOCK = "list_a_matlstkinacctmod_for_api_material_stock_srv"
OP_PRODUCT = "list_a_product_for_api_product_srv"
OP_PRODUCT_DESC = "list_a_productdescription_for_api_product_srv"
OP_VALUATION = "list_a_productvaluation_for_api_product_srv"
OP_SO_ITEM = "list_a_salesorderitem_for_api_sales_order_srv"
OP_PO_ITEM = "list_a_purchaseorderitem_for_api_purchaseorder_process_srv"


class AnalyticsError(Exception):
    """Raised when a required data source is unavailable."""


# --------------------------------------------------------------------------- helpers

def parse_rows(raw: Any) -> list[dict]:
    """Extract OData v2 rows from an MCP tool result.

    Handles ``{"body":{"d":{"results":[...]}}}`` (MCP server), plain
    ``{"d":{"results":[...]}}`` and OData v4 ``{"value":[...]}`` shapes.
    """
    data = raw
    if isinstance(raw, str):
        data = json.loads(raw)
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if not isinstance(data, dict):
        raise ValueError("unexpected MCP result shape")
    if data.get("statusCode", 200) >= 400:
        raise AnalyticsError(f"S/4HANA returned HTTP {data.get('statusCode')}: {str(data.get('body'))[:300]}")
    body = data.get("body", data)
    if isinstance(body, str):
        body = json.loads(body)
    if "d" in body:
        d = body["d"]
        rows = d.get("results", d if isinstance(d, list) else [])
    else:
        rows = body.get("value", [])
    return [{k: v for k, v in r.items() if k != "__metadata"} for r in rows]


def num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def r2(value: float) -> float:
    return round(value, 2)


def quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def in_filter(field: str, values: Sequence[str]) -> str:
    return " or ".join(f"{field} eq {quote(v)}" for v in values)


class DataSource:
    """Reads complete datasets from MCP list tools, page by page."""

    def __init__(self, tools: Sequence[BaseTool]):
        self._tools = list(tools)
        self._cache: dict[tuple, list[dict]] = {}

    def tool_for(self, operation: str) -> BaseTool:
        for t in self._tools:
            if t.name == operation or t.name.endswith("__" + operation) or t.name.endswith(operation):
                return t
        raise AnalyticsError(
            f"The data source '{operation}' is not available (its MCP server is not connected)."
        )

    async def _page(self, tool: BaseTool, args: dict) -> list[dict]:
        clean = {k: v for k, v in args.items() if v not in (None, "")}
        return parse_rows(await tool.ainvoke(clean))

    async def fetch(self, operation: str, select: str, filter: str | None = None,
                    max_rows: int = MAX_ROWS) -> list[dict]:
        key = (operation, select, filter, max_rows)
        if key in self._cache:
            return self._cache[key]
        tool = self.tool_for(operation)
        with tracer.start_as_current_span(f"analytics.fetch.{operation}"):
            rows: list[dict] = []
            skip = 0
            while len(rows) < max_rows:
                # fetch a batch of pages concurrently
                batch = [skip + i * PAGE_SIZE for i in range(PARALLEL_PAGES)]
                pages = await asyncio.gather(*[
                    self._page(tool, {"select": select, "filter": filter, "top": PAGE_SIZE, "skip": s})
                    for s in batch
                ])
                done = False
                for page in pages:
                    rows.extend(page)
                    if len(page) < PAGE_SIZE:
                        done = True
                        break
                if done:
                    break
                skip += PAGE_SIZE * PARALLEL_PAGES
            rows = rows[:max_rows]
        if not rows:
            logger.info("[M1.missed]: no records returned via MCP (%s)", operation)
        else:
            logger.info("[M1.achieved]: %d live record(s) retrieved via MCP (%s)", len(rows), operation)
        self._cache[key] = rows
        return rows

    async def descriptions(self, products: Sequence[str]) -> dict[str, str]:
        products = [p for p in dict.fromkeys(products) if p]
        if not products:
            return {}
        out: dict[str, str] = {}
        for i in range(0, len(products), 15):
            chunk = products[i:i + 15]
            rows = await self.fetch(
                OP_PRODUCT_DESC, "Product,Language,ProductDescription",
                f"Language eq 'EN' and ({in_filter('Product', chunk)})", max_rows=200)
            out.update({r["Product"]: r.get("ProductDescription", "") for r in rows})
        return out


# --------------------------------------------------------------------------- aggregation (pure)

def summarize_stock(rows: list[dict]) -> dict:
    by_type: dict[str, float] = defaultdict(float)
    by_plant: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    units = set()
    for r in rows:
        qty = num(r.get("MatlWrhsStkQtyInMatlBaseUnit"))
        label = STOCK_TYPE_LABELS.get(r.get("InventoryStockType", ""), r.get("InventoryStockType", ""))
        by_type[label] += qty
        by_plant[r.get("Plant", "")][label] += qty
        if r.get("MaterialBaseUnit"):
            units.add(r["MaterialBaseUnit"])
    return {
        "unit": ", ".join(sorted(units)) or None,
        "unrestricted": r2(by_type.get("unrestricted", 0.0)),
        "total": r2(sum(by_type.values())),
        "by_stock_type": {k: r2(v) for k, v in by_type.items()},
        "by_plant": {p: {k: r2(v) for k, v in t.items()} for p, t in by_plant.items()},
    }


def summarize_sales(rows: list[dict]) -> dict:
    revenue: dict[str, float] = defaultdict(float)
    open_revenue: dict[str, float] = defaultdict(float)
    qty: dict[str, float] = defaultdict(float)
    open_qty: dict[str, float] = defaultdict(float)
    orders, open_orders = set(), set()
    for r in rows:
        cur = r.get("TransactionCurrency", "")
        unit = r.get("RequestedQuantityUnit", "")
        amount, q = num(r.get("NetAmount")), num(r.get("RequestedQuantity"))
        revenue[cur] += amount
        qty[unit] += q
        orders.add(r.get("SalesOrder"))
        if r.get("SDProcessStatus") in OPEN_SD_STATUSES:
            open_revenue[cur] += amount
            open_qty[unit] += q
            open_orders.add(r.get("SalesOrder"))
    return {
        "order_lines": len(rows),
        "orders": len(orders),
        "open_orders": len(open_orders),
        "revenue_by_currency": {k: r2(v) for k, v in sorted(revenue.items(), key=lambda x: -x[1])},
        "open_revenue_by_currency": {k: r2(v) for k, v in open_revenue.items()},
        "quantity_by_unit": {k: r2(v) for k, v in qty.items()},
        "open_quantity_by_unit": {k: r2(v) for k, v in open_qty.items()},
    }


def summarize_supply(rows: list[dict]) -> dict:
    open_rows = [r for r in rows if not r.get("IsCompletelyDelivered")]
    qty: dict[str, float] = defaultdict(float)
    for r in open_rows:
        qty[r.get("PurchaseOrderQuantityUnit", "")] += num(r.get("OrderQuantity"))
    return {
        "purchase_order_lines": len(rows),
        "open_lines": len(open_rows),
        "open_quantity_by_unit": {k: r2(v) for k, v in qty.items()},
        "open_purchase_orders": sorted({r.get("PurchaseOrder") for r in open_rows})[:10],
    }


# Product types fulfilled without inventory (services): never a stock shortage
SERVICE_PRODUCT_TYPES = {"SERV", "DIEN"}
SERVICE_STATUS = "service: no stock needed"


# Colour markers per coverage status, shown to the user.
STATUS_ICON = {"critical: no stock or supply": "🔴", "shortage risk": "🔴", "covered only with incoming supply": "🟠",
               "covered from stock": "🟢", "no open demand": "⚪", "no stock, no open demand": "⚪", SERVICE_STATUS: "🛠️"}
BAR_WIDTH = 10
BAR_CAP_PCT = 200.0


def bar(pct: float | None, width: int = BAR_WIDTH) -> str:
    """Text bar for a percentage, e.g. 70 -> '███████░░░ 70%'. Over 100% shows a full bar with the real figure."""
    if pct is None:
        return ""
    pct = max(pct, 0.0)
    filled = round(min(pct, 100.0) / 100 * width)
    if pct > BAR_CAP_PCT:
        label = f">{BAR_CAP_PCT:.0f}%"          # e.g. 5000% coverage reads better as ">200%"
    elif 0 < pct < 1:
        label = "<1%"                           # small but not zero
    else:
        label = f"{pct:.0f}%"
    return "█" * filled + "░" * (width - filled) + f" {label}"


def coverage_status(available: float, open_demand: float, incoming: float,
                    product_type: str | None = None) -> dict:
    """Classify how well stock plus incoming supply covers open demand."""
    if product_type in SERVICE_PRODUCT_TYPES:
        return {"status": SERVICE_STATUS, "icon": STATUS_ICON[SERVICE_STATUS], "coverage_ratio": None,
                "coverage_bar": "", "gap": 0.0}
    if open_demand <= 0:
        status = "no open demand" if available > 0 else "no stock, no open demand"
        return {"status": status, "icon": STATUS_ICON[status], "coverage_ratio": None, "coverage_bar": "", "gap": 0.0}
    supply = available + incoming
    ratio = supply / open_demand
    if available >= open_demand:
        status = "covered from stock"
    elif supply >= open_demand:
        status = "covered only with incoming supply"
    elif supply > 0:
        status = "shortage risk"
    else:
        status = "critical: no stock or supply"
    return {"status": status, "icon": STATUS_ICON[status], "coverage_ratio": r2(ratio),
            "coverage_bar": bar(ratio * 100), "gap": r2(max(open_demand - supply, 0.0))}


def rank_products(rows: list[dict], metric: str, currency: str | None, open_only: bool,
                  top_n: int) -> tuple[list[dict], dict]:
    """Rank materials from sales order items. Revenue is never summed across currencies."""
    agg: dict[tuple, dict] = {}
    for r in rows:
        mat = r.get("Material") or "(no material)"
        if open_only and r.get("SDProcessStatus") not in OPEN_SD_STATUSES:
            continue
        cur = r.get("TransactionCurrency", "")
        if currency and cur != currency:
            continue
        key = (mat, cur) if metric == "revenue" else (mat, r.get("RequestedQuantityUnit", "") if metric == "quantity" else "")
        a = agg.setdefault(key, {"material": mat, "value": 0.0, "order_lines": 0, "orders": set()})
        a["value"] += num(r.get("NetAmount")) if metric == "revenue" else (
            num(r.get("RequestedQuantity")) if metric == "quantity" else 1)
        a["order_lines"] += 1
        a["orders"].add(r.get("SalesOrder"))
        if metric == "revenue":
            a["currency"] = cur
        elif metric == "quantity":
            a["unit"] = key[1]
    ranked = sorted(agg.values(), key=lambda a: -a["value"])
    totals: dict[str, float] = defaultdict(float)
    for a in ranked:
        totals[a.get("currency") or a.get("unit") or "lines"] += a["value"]
    out = []
    for i, a in enumerate(ranked[:top_n], 1):
        group = a.get("currency") or a.get("unit") or "lines"
        share = a["value"] / totals[group] * 100 if totals[group] else 0.0
        out.append({
            "rank": i, "material": a["material"], "value": r2(a["value"]),
            **({"currency": a["currency"]} if "currency" in a else {}),
            **({"unit": a["unit"]} if "unit" in a else {}),
            "share_pct": r2(share), "share_bar": bar(share), "order_lines": a["order_lines"], "orders": len(a["orders"]),
        })
    return out, {k: r2(v) for k, v in totals.items()}


# --------------------------------------------------------------------------- tool implementations

SO_SELECT = "SalesOrder,Material,RequestedQuantity,RequestedQuantityUnit,NetAmount,TransactionCurrency,SDProcessStatus"
PO_SELECT = "PurchaseOrder,Material,Plant,OrderQuantity,PurchaseOrderQuantityUnit,IsCompletelyDelivered"
STOCK_SELECT = "Material,Plant,StorageLocation,InventoryStockType,MatlWrhsStkQtyInMatlBaseUnit,MaterialBaseUnit"


async def product_360(ds: DataSource, material: str, plant: str | None = None) -> dict:
    with tracer.start_as_current_span("analytics.product_360"):
        mf = f"Product eq {quote(material)}"
        stock_filter = f"Material eq {quote(material)}" + (f" and Plant eq {quote(plant)}" if plant else "")
        master, desc, valuation, stock, sales, supply = await asyncio.gather(
            ds.fetch(OP_PRODUCT, "Product,ProductType,ProductGroup,BaseUnit,CreationDate", mf, 5),
            ds.descriptions([material]),
            ds.fetch(OP_VALUATION, "Product,ValuationArea,StandardPrice,MovingAveragePrice,Currency", mf, 100),
            ds.fetch(OP_STOCK, STOCK_SELECT, stock_filter),
            ds.fetch(OP_SO_ITEM, SO_SELECT, f"Material eq {quote(material)}"),
            ds.fetch(OP_PO_ITEM, PO_SELECT, f"Material eq {quote(material)}" + (f" and Plant eq {quote(plant)}" if plant else "")),
        )
        # keep only rows for this material (defensive: never trust that a filter was applied)
        master = [r for r in master if r.get("Product") == material]
        valuation = [r for r in valuation if r.get("Product") == material]
        stock = [r for r in stock if r.get("Material") == material and (not plant or r.get("Plant") == plant)]
        sales = [r for r in sales if r.get("Material") == material]
        supply = [r for r in supply if r.get("Material") == material and (not plant or r.get("Plant") == plant)]
        if not master and not stock and not sales:
            logger.info("[M2.missed]: material %s not found in product master, stock or sales", material)
            return {"material": material, "found": False,
                    "message": f"Material {material} was not found in the product master, stock or sales orders."}

        stock_s = summarize_stock(stock)
        sales_s = summarize_sales(sales)
        supply_s = summarize_supply(supply)
        prices = [{"valuation_area": v["ValuationArea"], "standard_price": num(v.get("StandardPrice")),
                   "moving_average_price": num(v.get("MovingAveragePrice")), "currency": v.get("Currency")}
                  for v in valuation]
        # stock value: unrestricted qty per plant x standard price of the same valuation area
        values = []
        for p, types in stock_s["by_plant"].items():
            price = next((x for x in prices if x["valuation_area"] == p), None)
            if price and price["standard_price"]:
                values.append({"plant": p, "value": r2(types.get("unrestricted", 0.0) * price["standard_price"]),
                               "currency": price["currency"]})
        open_demand = sum(sales_s["open_quantity_by_unit"].values())
        incoming = sum(supply_s["open_quantity_by_unit"].values())
        m = master[0] if master else {}
        cov = coverage_status(stock_s["unrestricted"], open_demand, incoming, m.get("ProductType"))

        insights = []
        if cov["status"] == SERVICE_STATUS:
            insights.append("This is a service product: open demand is fulfilled by service delivery, not from stock.")
        if cov["status"] in ("shortage risk", "critical: no stock or supply"):
            insights.append(f"Open demand of {r2(open_demand)} exceeds available stock plus incoming supply by {cov['gap']}.")
        if stock_s["unrestricted"] > 0 and open_demand == 0:
            insights.append("Stock is on hand but there is no open sales demand: check for slow-moving inventory.")
        if sales_s["order_lines"] and not stock and cov["status"] != SERVICE_STATUS:
            insights.append("The product sells but has no stock record in any plant.")
        if len(sales_s["revenue_by_currency"]) > 1:
            insights.append("Revenue is booked in several currencies; values are shown per currency, not converted.")
        logger.info("[M2.achieved]: product 360 computed for %s", material)
        return {
            "material": material, "found": True,
            "description": desc.get(material), "product_type": m.get("ProductType"),
            "product_group": m.get("ProductGroup"), "base_unit": m.get("BaseUnit"),
            "stock": stock_s, "stock_value": values, "prices": prices[:10],
            "sales": sales_s, "incoming_supply": supply_s,
            "availability": {"available_unrestricted": stock_s["unrestricted"],
                             "open_demand": r2(open_demand), "incoming_supply": r2(incoming), **cov},
            "insights": insights,
            "units_note": "Quantities are summed in their recorded units; sales and stock units can differ.",
        }


async def top_products(ds: DataSource, metric: str = "revenue", currency: str | None = None,
                       open_only: bool = False, top_n: int = 10) -> dict:
    with tracer.start_as_current_span("analytics.top_products"):
        if metric not in ("revenue", "quantity", "order_lines"):
            raise AnalyticsError("metric must be one of: revenue, quantity, order_lines")
        top_n = max(1, min(top_n, 25))
        rows = await ds.fetch(OP_SO_ITEM, SO_SELECT)
        ranked, totals = rank_products(rows, metric, currency, open_only, top_n)
        names = await ds.descriptions([r["material"] for r in ranked])
        for r in ranked:
            r["description"] = names.get(r["material"])
        conc = {}
        for group, total in totals.items():
            top3 = sum(r["value"] for r in ranked[:3] if (r.get("currency") or r.get("unit") or "lines") == group)
            conc[group] = r2(top3 / total * 100) if total else 0.0
        logger.info("[M2.achieved]: ranked %d product(s) by %s", len(ranked), metric)
        return {"metric": metric, "currency_filter": currency, "open_orders_only": open_only,
                "sales_order_lines_analyzed": len(rows), "ranking": ranked,
                "totals": totals, "top3_share_pct": conc,
                "note": "Revenue is grouped per currency; no currency conversion is applied."}


async def supply_demand_risk(ds: DataSource, top_n: int = 10) -> dict:
    with tracer.start_as_current_span("analytics.supply_demand_risk"):
        sales, stock, supply, products = await asyncio.gather(
            ds.fetch(OP_SO_ITEM, SO_SELECT), ds.fetch(OP_STOCK, STOCK_SELECT), ds.fetch(OP_PO_ITEM, PO_SELECT),
            ds.fetch(OP_PRODUCT, "Product,ProductType"))
        ptype = {p.get("Product"): p.get("ProductType") for p in products}
        demand: dict[str, float] = defaultdict(float)
        open_lines: dict[str, int] = defaultdict(int)
        for r in sales:
            if r.get("SDProcessStatus") in OPEN_SD_STATUSES and r.get("Material"):
                demand[r["Material"]] += num(r.get("RequestedQuantity"))
                open_lines[r["Material"]] += 1
        avail: dict[str, float] = defaultdict(float)
        for r in stock:
            if r.get("InventoryStockType") == "01":
                avail[r["Material"]] += num(r.get("MatlWrhsStkQtyInMatlBaseUnit"))
        incoming: dict[str, float] = defaultdict(float)
        for r in supply:
            if not r.get("IsCompletelyDelivered") and r.get("Material"):
                incoming[r["Material"]] += num(r.get("OrderQuantity"))
        result = []
        for mat in set(demand) | set(avail) | set(incoming):
            cov = coverage_status(avail[mat], demand[mat], incoming[mat], ptype.get(mat))
            result.append({"material": mat, "product_type": ptype.get(mat), "open_demand": r2(demand[mat]), "open_order_lines": open_lines[mat],
                           "available_stock": r2(avail[mat]), "incoming_supply": r2(incoming[mat]), **cov})
        severity = {"critical: no stock or supply": 0, "shortage risk": 1, "covered only with incoming supply": 2,
                    "covered from stock": 3, "no open demand": 4, "no stock, no open demand": 5,
                    SERVICE_STATUS: 6}
        result.sort(key=lambda x: (severity.get(x["status"], 9), -x["gap"], -x["open_demand"]))
        counts: dict[str, int] = defaultdict(int)
        for x in result:
            counts[x["status"]] += 1
        top = result[:max(1, min(top_n, 25))]
        names = await ds.descriptions([x["material"] for x in top])
        for x in top:
            x["description"] = names.get(x["material"])
        logger.info("[M2.achieved]: supply/demand risk computed for %d material(s)", len(result))
        return {"materials_analyzed": len(result), "status_counts": dict(counts), "materials": top,
                "basis": {"sales_order_lines": len(sales), "stock_records": len(stock), "purchase_order_lines": len(supply)},
                "note": "Open demand = sales order lines with status A/B. Available = unrestricted stock (type 01). "
                        "Incoming = purchase order lines not completely delivered. Service products (type SERV/DIEN) "
                        "are fulfilled without stock and are never counted as shortages. Quantities are in recorded units."}


async def inventory_value(ds: DataSource, plant: str | None = None) -> dict:
    with tracer.start_as_current_span("analytics.inventory_value"):
        stock = await ds.fetch(OP_STOCK, STOCK_SELECT, f"Plant eq {quote(plant)}" if plant else None)
        materials = sorted({r["Material"] for r in stock})
        prices: dict[tuple, dict] = {}
        for i in range(0, len(materials), 15):
            for v in await ds.fetch(OP_VALUATION, "Product,ValuationArea,StandardPrice,Currency",
                                    in_filter("Product", materials[i:i + 15]), 500):
                prices[(v["Product"], v["ValuationArea"])] = v
        lines, totals, unpriced = [], defaultdict(float), []
        for r in stock:
            if r.get("InventoryStockType") != "01":
                continue
            qty = num(r.get("MatlWrhsStkQtyInMatlBaseUnit"))
            price = prices.get((r["Material"], r["Plant"]))
            if not price or not num(price.get("StandardPrice")):
                unpriced.append(r["Material"])
                continue
            value = qty * num(price["StandardPrice"])
            totals[price["Currency"]] += value
            lines.append({"material": r["Material"], "plant": r["Plant"], "storage_location": r.get("StorageLocation"),
                          "quantity": r2(qty), "unit": r.get("MaterialBaseUnit"),
                          "standard_price": num(price["StandardPrice"]), "value": r2(value), "currency": price["Currency"]})
        lines.sort(key=lambda x: -x["value"])
        for x in lines:
            x["share_bar"] = bar(x["value"] / totals[x["currency"]] * 100 if totals[x["currency"]] else 0.0)
        logger.info("[M2.achieved]: inventory value computed for %d stock line(s)", len(lines))
        return {"plant_filter": plant, "total_value_by_currency": {k: r2(v) for k, v in totals.items()},
                "top_lines": lines[:15], "stock_records": len(stock),
                "materials_without_standard_price": sorted(set(unpriced)),
                "note": "Value = unrestricted stock x standard price of the plant's valuation area."}


# --------------------------------------------------------------------------- stock analysis (pre-rendered view)

STOCK_TYPE_ICON = {"unrestricted": "🟢", "quality inspection": "🟡", "returns": "↩️", "in transfer": "🚚",
                   "blocked": "⛔", "unspecified": "⚪"}
STOCK_TYPE_TITLE = {"unrestricted": "Available (unrestricted)", "quality inspection": "Quality inspection",
                    "returns": "Returns", "in transfer": "In transfer", "blocked": "Blocked", "unspecified": "Other"}


def fmt_qty(v: float) -> str:
    """1234.5 -> '1,234.5'; 5.0 -> '5'."""
    s = f"{v:,.3f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def fmt_amount(v: float) -> str:
    return f"{v:,.2f}"


def _stock_label(r: dict) -> str:
    return STOCK_TYPE_LABELS.get(r.get("InventoryStockType", ""), r.get("InventoryStockType", "") or "unspecified")


async def _prices(ds: DataSource, materials: Sequence[str]) -> dict[tuple, dict]:
    prices: dict[tuple, dict] = {}
    materials = sorted(set(materials))
    for i in range(0, len(materials), 15):
        for v in await ds.fetch(OP_VALUATION, "Product,ValuationArea,StandardPrice,Currency",
                                in_filter("Product", materials[i:i + 15]), 500):
            if num(v.get("StandardPrice")):
                prices[(v["Product"], v["ValuationArea"])] = v
    return prices


async def stock_analysis(ds: DataSource, material: str | None = None, plant: str | None = None) -> dict:
    """Stock analysis with a ready-to-show markdown view (one material, or all materials)."""
    with tracer.start_as_current_span("analytics.stock_analysis"):
        if material:
            return await _stock_one(ds, material, plant)
        return await _stock_all(ds, plant)


async def _stock_one(ds: DataSource, material: str, plant: str | None) -> dict:
    flt = f"Material eq {quote(material)}" + (f" and Plant eq {quote(plant)}" if plant else "")
    stock, desc, sales, supply, master = await asyncio.gather(
        ds.fetch(OP_STOCK, STOCK_SELECT, flt), ds.descriptions([material]),
        ds.fetch(OP_SO_ITEM, SO_SELECT + ",ProductionPlant", f"Material eq {quote(material)}"),
        ds.fetch(OP_PO_ITEM, PO_SELECT, flt),
        ds.fetch(OP_PRODUCT, "Product,ProductType,BaseUnit", f"Product eq {quote(material)}", 5))
    stock = [r for r in stock if r.get("Material") == material and (not plant or r.get("Plant") == plant)]
    master = [r for r in master if r.get("Product") == material]
    name = desc.get(material) or ""
    ptype = master[0].get("ProductType") if master else None
    unit = next((r.get("MaterialBaseUnit") for r in stock if r.get("MaterialBaseUnit")), None) or \
        (master[0].get("BaseUnit") if master else "") or ""
    where = f" in plant {plant}" if plant else ""
    title = f"### 📦 Stock analysis · {material}" + (f" — {name}" if name else "") + where
    if not stock and not master:
        return {"material": material, "found": False,
                "display_markdown": f"{title}\n\n⚪ No stock records and no product master found for {material}."}

    by_type: dict[str, float] = defaultdict(float)
    loc: dict[tuple, dict] = {}
    for r in stock:
        q = num(r.get("MatlWrhsStkQtyInMatlBaseUnit"))
        label = _stock_label(r)
        by_type[label] += q
        key = (r.get("Plant", ""), r.get("StorageLocation", "") or "—")
        d = loc.setdefault(key, {"available": 0.0, "other": 0.0})
        d["available" if label == "unrestricted" else "other"] += q
    total = sum(by_type.values())
    available = by_type.get("unrestricted", 0.0)

    prices = await _prices(ds, [material]) if stock else {}
    value_by_cur: dict[str, float] = defaultdict(float)
    for (p, _sl), d in loc.items():
        pr = prices.get((material, p))
        if pr:
            d["value"] = d["available"] * num(pr["StandardPrice"])
            d["currency"] = pr["Currency"]
            value_by_cur[pr["Currency"]] += d["value"]

    open_sales = [r for r in sales if r.get("Material") == material and r.get("SDProcessStatus") in OPEN_SD_STATUSES
                  and (not plant or (r.get("ProductionPlant") or plant) == plant)]
    demand = sum(num(r.get("RequestedQuantity")) for r in open_sales)
    incoming = sum(num(r.get("OrderQuantity")) for r in supply
                   if r.get("Material") == material and (not plant or r.get("Plant") == plant)
                   and not r.get("IsCompletelyDelivered"))
    cov = coverage_status(available, demand, incoming, ptype)

    # ---- view
    u = f" {unit}" if unit else ""
    value_txt = " + ".join(f"{fmt_amount(v)} {c}" for c, v in sorted(value_by_cur.items())) or "no standard price"
    if cov["status"] == SERVICE_STATUS:
        headline = f"🛠️ **{material} is a service** — it is delivered without stock."
    elif demand > 0:
        headline = (f"{cov['icon']} **{fmt_qty(available)}{u} available** against **{fmt_qty(demand)}{u}** of open demand"
                    f" — {cov['status']}.")
    else:
        headline = f"{'🟢' if available > 0 else '⚪'} **{fmt_qty(available)}{u} available** — no open sales demand."
    lines = [title, "", f"> {headline}", "",
             "| 📦 Available | 🟡 Quality insp. | ⛔ Blocked | 🚚 Incoming | 💶 Stock value |",
             "|---:|---:|---:|---:|---:|",
             f"| **{fmt_qty(available)}{u}** | {fmt_qty(by_type.get('quality inspection', 0))}{u} | "
             f"{fmt_qty(by_type.get('blocked', 0))}{u} | {fmt_qty(incoming)}{u} | **{value_txt}** |", ""]
    if total > 0:
        lines += [f"**Stock by type**", "", f"| Type | Quantity ({unit}) | Share |", "|:---|---:|:---|"]
        for label, q in sorted(by_type.items(), key=lambda x: -x[1]):
            lines.append(f"| {STOCK_TYPE_ICON.get(label, '⚪')} {STOCK_TYPE_TITLE.get(label, label)} | {fmt_qty(q)} | "
                         f"`{bar(q / total * 100)}` |")
        lines += ["", "**Stock by location**", "",
                  f"| Plant | Storage location | Available ({unit}) | Other ({unit}) | Value | Share of stock |",
                  "|:---|:---|---:|---:|---:|:---|"]
        for (p, sl), d in sorted(loc.items(), key=lambda x: -(x[1]["available"] + x[1]["other"])):
            val = f"{fmt_amount(d['value'])} {d['currency']}" if "value" in d else "—"
            lines.append(f"| {p} | {sl} | {fmt_qty(d['available'])} | {fmt_qty(d['other'])} | {val} | "
                         f"`{bar((d['available'] + d['other']) / total * 100)}` |")
    else:
        lines.append("⚪ No stock on hand" + where + ".")
    if cov["status"] != SERVICE_STATUS and (demand > 0 or incoming > 0):
        lines += ["", "**Supply vs. demand**", "",
                  f"| Open demand ({unit}) | Available ({unit}) | Incoming ({unit}) | Gap ({unit}) | Coverage |",
                  "|---:|---:|---:|---:|:---|",
                  f"| {fmt_qty(demand)} | {fmt_qty(available)} | {fmt_qty(incoming)} | "
                  f"{'🔴 ' if cov['gap'] > 0 else ''}{fmt_qty(cov['gap'])} | "
                  f"{('`' + cov['coverage_bar'] + '`') if cov['coverage_bar'] else '—'} |"]
    logger.info("[M2.achieved]: stock analysis for %s", material)
    return {
        "material": material, "description": name, "plant_filter": plant, "unit": unit,
        "available": r2(available), "total_stock": r2(total), "by_stock_type": {k: r2(v) for k, v in by_type.items()},
        "locations": len(loc), "open_demand": r2(demand), "incoming_supply": r2(incoming), **cov,
        "stock_value_by_currency": {k: r2(v) for k, v in value_by_cur.items()},
        "display_markdown": "\n".join(lines),
    }


async def _stock_all(ds: DataSource, plant: str | None) -> dict:
    stock = await ds.fetch(OP_STOCK, STOCK_SELECT, f"Plant eq {quote(plant)}" if plant else None)
    stock = [r for r in stock if not plant or r.get("Plant") == plant]
    where = f" in plant {plant}" if plant else ""
    title = f"### 📦 Stock analysis · all materials{where}"
    if not stock:
        return {"materials": 0, "display_markdown": f"{title}\n\n⚪ No stock records found{where}."}
    mats: dict[str, dict] = {}
    type_materials: dict[str, set] = defaultdict(set)
    for r in stock:
        q = num(r.get("MatlWrhsStkQtyInMatlBaseUnit"))
        label = _stock_label(r)
        m = mats.setdefault(r["Material"], {"available": 0.0, "other": 0.0, "unit": r.get("MaterialBaseUnit") or "",
                                            "value": 0.0, "currency": None, "plants": set()})
        m["available" if label == "unrestricted" else "other"] += q
        m["plants"].add(r.get("Plant", ""))
        if q > 0:
            type_materials[label].add(r["Material"])
    prices = await _prices(ds, list(mats))
    for r in stock:
        if _stock_label(r) == "unrestricted":
            pr = prices.get((r["Material"], r.get("Plant", "")))
            if pr:
                mats[r["Material"]]["value"] += num(r.get("MatlWrhsStkQtyInMatlBaseUnit")) * num(pr["StandardPrice"])
                mats[r["Material"]]["currency"] = pr["Currency"]
    names = await ds.descriptions(list(mats))
    value_by_cur: dict[str, float] = defaultdict(float)
    for m in mats.values():
        if m["currency"]:
            value_by_cur[m["currency"]] += m["value"]
    with_stock = [k for k, m in mats.items() if m["available"] + m["other"] > 0]
    attention = sorted(k for k, m in mats.items() if m["other"] > 0)
    unpriced = sorted(k for k, m in mats.items() if m["available"] > 0 and not m["currency"])
    ranked = sorted(((k, m) for k, m in mats.items() if m["available"] + m["other"] > 0),
                    key=lambda x: (-(x[1]["value"]), -(x[1]["available"])))
    held = [r for r in stock if num(r.get("MatlWrhsStkQtyInMatlBaseUnit")) > 0]   # ignore empty stock records
    n_plants = len({r.get("Plant") for r in held})
    n_locations = len({(r.get("Plant"), r.get("StorageLocation")) for r in held})
    value_txt = " + ".join(f"{fmt_amount(v)} {c}" for c, v in sorted(value_by_cur.items())) or "—"

    lines = [title, "",
             f"> 🟢 **{_plural(len(with_stock), 'material')}** "
             f"{'holds' if len(with_stock) == 1 else 'hold'} stock in **{_plural(n_plants, 'plant')}**, "
             f"worth **{value_txt}**.", "",
             "| 📦 Materials with stock | 🏭 Plants | 📍 Storage locations | 💶 Stock value | ⚠️ Need attention |",
             "|---:|---:|---:|---:|---:|",
             f"| **{len(with_stock)}** | {n_plants} | {n_locations} | **{value_txt}** | {len(attention)} |", "",
             "**Top materials by stock value**", "",
             "| # | Material | Description | Available | Value | Share of value |",
             "|---:|:---|:---|---:|---:|:---|"]
    for i, (k, m) in enumerate(ranked[:10], 1):
        cur = m["currency"]
        share = m["value"] / value_by_cur[cur] * 100 if cur and value_by_cur[cur] else None
        val = f"{fmt_amount(m['value'])} {cur}" if cur else "no price"
        lines.append(f"| {i} | {k} | {names.get(k, '')} | {fmt_qty(m['available'])} {m['unit']} | {val} | "
                     f"{('`' + bar(share) + '`') if share is not None else '—'} |")
    if type_materials:
        n = len(with_stock) or 1
        lines += ["", "**Where the stock is (materials per stock type)**", "",
                  "| Stock type | Materials | Share of materials |", "|:---|---:|:---|"]
        for label, ms in sorted(type_materials.items(), key=lambda x: -len(x[1])):
            lines.append(f"| {STOCK_TYPE_ICON.get(label, '⚪')} {STOCK_TYPE_TITLE.get(label, label)} | {len(ms)} | "
                         f"`{bar(len(ms) / n * 100)}` |")
    if attention:
        lines += ["", f"⚠️ **Not freely usable stock** (quality inspection, blocked, returns or in transfer): "
                      f"{', '.join(attention[:10])}"]
    if unpriced:
        lines += ["", f"⚪ No standard price, so not valued: {', '.join(unpriced[:10])}"]
    logger.info("[M2.achieved]: stock analysis across %d material(s)", len(mats))
    return {
        "plant_filter": plant, "materials_with_stock": len(with_stock), "stock_value_by_currency":
            {k: r2(v) for k, v in value_by_cur.items()},
        "top_materials": [{"material": k, "available": r2(m["available"]), "unit": m["unit"], "value": r2(m["value"]),
                           "currency": m["currency"]} for k, m in ranked[:10]],
        "not_freely_usable": attention, "without_standard_price": unpriced,
        "display_markdown": "\n".join(lines),
    }


async def portfolio_overview(ds: DataSource) -> dict:
    with tracer.start_as_current_span("analytics.portfolio_overview"):
        products, sales, stock, supply = await asyncio.gather(
            ds.fetch(OP_PRODUCT, "Product,ProductType,ProductGroup"),
            ds.fetch(OP_SO_ITEM, SO_SELECT), ds.fetch(OP_STOCK, STOCK_SELECT), ds.fetch(OP_PO_ITEM, PO_SELECT))
        by_type: dict[str, int] = defaultdict(int)
        for p in products:
            by_type[p.get("ProductType") or "(none)"] += 1
        sold = {r["Material"] for r in sales if r.get("Material")}
        stocked = {r["Material"] for r in stock if num(r.get("MatlWrhsStkQtyInMatlBaseUnit")) > 0}
        sales_s = summarize_sales(sales)
        ranked, totals = rank_products(sales, "revenue", None, False, 5)
        logger.info("[M2.achieved]: portfolio overview computed")
        return {
            "products_in_master": len(products),
            "products_by_type": dict(sorted(by_type.items(), key=lambda x: -x[1])),
            "products_with_sales": len(sold),
            "products_with_stock": len(stocked),
            "sold_without_stock_record": sorted(sold - {r["Material"] for r in stock})[:15],
            "sales": sales_s,
            "top_revenue_products": ranked,
            "open_purchase_order_lines": summarize_supply(supply)["open_lines"],
            "note": "Revenue per currency, no conversion. Open = sales status A/B.",
        }


# --------------------------------------------------------------------------- LangChain wiring

class _Product360In(BaseModel):
    material: str = Field(description="Material / product number, e.g. FG011 (case-sensitive)")
    plant: str | None = Field(default=None, description="Optional plant, e.g. 1010")


class _TopIn(BaseModel):
    metric: str = Field(default="revenue", description="revenue | quantity | order_lines")
    currency: str | None = Field(default=None, description="Optional currency filter, e.g. EUR")
    open_only: bool = Field(default=False, description="Only open sales order lines (status A/B)")
    top_n: int = Field(default=10, description="Number of products to return (1-25)")


class _RiskIn(BaseModel):
    top_n: int = Field(default=10, description="Number of materials to return (1-25), most at risk first")


class _ValueIn(BaseModel):
    plant: str | None = Field(default=None, description="Optional plant, e.g. 1010")


class _StockIn(BaseModel):
    material: str | None = Field(default=None, description="Material number, e.g. FG011 (case-sensitive); empty for all materials")
    plant: str | None = Field(default=None, description="Optional plant, e.g. 1010")


class _NoIn(BaseModel):
    pass


def _wrap(name: str, fn: Callable[..., Awaitable[dict]], ds_factory: Callable[[], DataSource]):
    async def run(**kwargs: Any) -> str:
        try:
            result = await fn(ds_factory(), **kwargs)
            logger.info("[M3.achieved]: %s returned an insight package", name)
            return json.dumps(result, ensure_ascii=False, default=str)
        except AnalyticsError as e:
            logger.info("[M3.missed]: %s: %s", name, e)
            return json.dumps({"error": str(e)})
    return run


def get_analytics_tools(mcp_tools: Sequence[BaseTool]) -> list[StructuredTool]:
    """Build the analytics tools on top of this request's MCP tools."""
    ds = DataSource(mcp_tools)  # one cache per request

    def factory() -> DataSource:
        return ds

    specs = [
        ("analyze_stock",
         "Stock analysis with a ready-made visual answer (display_markdown): for ONE material, stock by type and "
         "location, value, incoming supply and coverage of open demand; with no material, stock across all materials "
         "(top by value, stock types, items needing attention). Use for any stock question: 'how much X do we have', "
         "'stock of X in plant Y', 'stock analysis', 'show our stock'.",
         _StockIn, stock_analysis),
        ("analyze_product_360",
         "Complete 360° analysis of ONE product: master data, stock by plant and stock type, stock value, "
         "sales (orders, revenue per currency, open demand), incoming purchase orders, availability/coverage "
         "status and insights. Use for 'tell me about product X', 'can we deliver X', 'status of X'.",
         _Product360In, product_360),
        ("rank_top_products",
         "Rank products from all sales order lines by revenue (per currency), quantity or number of order lines, "
         "with share of total and top-3 concentration. Use for best sellers, top products, revenue drivers.",
         _TopIn, top_products),
        ("analyze_supply_demand_risk",
         "Across all products: compare open sales demand with unrestricted stock and open purchase orders, "
         "classify each product (critical, shortage risk, covered by incoming supply, covered from stock, no demand) "
         "and rank by risk. Use for shortages, stock-outs, what to reorder or expedite.",
         _RiskIn, supply_demand_risk),
        ("calculate_inventory_value",
         "Value of unrestricted stock (quantity x standard price), per currency, optionally for one plant. "
         "Use for inventory value, capital tied up in stock.",
         _ValueIn, inventory_value),
        ("get_portfolio_overview",
         "Dashboard of the whole product portfolio: products by type, how many sell and how many have stock, "
         "sales KPIs, top revenue products, products sold without stock records. Use for overviews and 'how are we doing'.",
         _NoIn, portfolio_overview),
    ]
    return [
        StructuredTool(name=name, description=desc, args_schema=schema,
                       coroutine=_wrap(name, fn, factory), handle_tool_error=True)
        for name, desc, schema, fn in specs
    ]
