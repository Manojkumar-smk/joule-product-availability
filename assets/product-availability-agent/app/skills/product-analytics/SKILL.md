---
name: product-analytics
description: |
  [WHAT] Playbook for product analytics answers: which analytics tool to use, how to chain them, and how to present KPIs, insights and next actions.
  [WHEN] Use for any analytical product question: overviews, best sellers, revenue drivers, shortage or stock-out risk, reorder decisions, inventory value, or a deep dive on one product.
  [NOT] Do not use for questions unrelated to products, stock, sales or purchase orders.
  Key terms: analytics, top products, shortage, coverage, inventory value, product 360, portfolio.
metadata:
  author: product-availability
  version: 1.0.0
  tags:
    - analytics
    - inventory
    - sales
  user-context-dependent: false
  requires-rbac-scope: false
---

# Product Analytics Playbook

## Purpose

Turn live S/4HANA data into decisions. The analytics tools fetch the data through MCP and do every
calculation in code; your job is to pick the right analysis, chain steps when needed, and explain the
result so a planner or sales rep can act on it.

## Instructions

### Step 1 — Pick the analysis

| User intent | Tool | Then |
|---|---|---|
| "How are we doing", overview, dashboard | `get_portfolio_overview` | Offer risk analysis or top products |
| Best sellers, top products, revenue drivers | `rank_top_products` (metric revenue, quantity or order_lines) | Offer a 360 on the #1 product |
| Shortages, stock-outs, what to reorder or expedite | `analyze_supply_demand_risk` | Run `analyze_product_360` on the most critical product |
| Everything about one product, "can we deliver X" | `analyze_product_360` | Point out the single biggest risk or opportunity |
| Inventory value, capital tied up in stock | `calculate_inventory_value` | Name materials without a standard price |
| Stock: "how much X", "stock of X in plant Y", stock analysis, "show our stock" | `analyze_stock` (material optional) | Show `display_markdown` exactly, then insights |
| Reorder, replenish, "raise a PO for X" | `propose_purchase_order` | Show the draft, wait for a yes, then `create_purchase_order` |
| Change quantity or price of a PO item, delete an item or a whole PO | `propose_purchase_order_change` | Show before/after, wait for a yes, then `apply_purchase_order_change` |

If the question combines intents (e.g. "top products and whether we can deliver them"), call the tools
in sequence: rank first, then `analyze_product_360` for the top 1–3 products.

### Step 2 — Respect the data rules

- Use only numbers returned by the tools. Never estimate, extrapolate or convert currencies.
- Revenue is per currency. Never add EUR, USD, INR or PHP together; show them side by side.
- Quantities are in their recorded unit (e.g. PC, AU, H); mention the unit.
- "Open demand" means sales order lines with status A (not processed) or B (partially processed).
- If a tool returns `{"error": ...}`, report that error verbatim and stop that branch.
- If a dataset is empty, say so plainly; do not fill gaps.

### Step 3 — Present the answer

Keep it short and visual. Structure:

```
## 🔴 1 product will run out: TG0013

| KPI | Value |
|:---|---:|
| 🔴 Critical | 1 |
| 🟠 Covered only by incoming orders | 2 |
| 🟢 Covered from stock | 1 |

| Status | Material | Description | Open demand (PC) | Stock (PC) | Incoming (PC) | Coverage |
|:---:|:---|:---|---:|---:|---:|:---|
| 🔴 | TG0013 | Trading Good 0013 | 5 | 0 | 0 | `░░░░░░░░░░ 0%` |
| 🟠 | TG10 | Trad.Good 10 | 24 | 0 | 26 | `██████████ 108%` |

**What this means**
- One line per insight, each with a number.

**What to do**
1. One concrete action per line.

**Ask next**
- 2–3 short follow-up questions.
```

Tools that return `display_markdown` (e.g. `analyze_stock`) already contain the finished, aligned view: show it
exactly as returned: copy it character for character (same column alignment markers, no added backslashes or
separators), then add **What this means** and **Ask next**.

Formatting rules:
- **Numbers line up:** every numeric column is right-aligned (`---:`); text columns are left-aligned (`:---`).
- Same format in a column: amounts with 2 decimals and thousands separators (1,234.50); quantities without
  trailing zeros (5, not 5.0); percentages as whole numbers (70%).
- Put the unit or currency in the column header ("Stock (PC)", "Revenue (EUR)"), not in every cell.
- **Colours:** start each status cell and the headline with the tool's `icon` (🔴 critical or shortage, 🟠 covered
  only by incoming orders, 🟢 covered from stock, ⚪ no open demand, 🛠️ service, no stock needed).
- **Charts:** show `coverage_bar` (risk, 360) and `share_bar` (rankings, inventory value) exactly as the tools return
  them, inside backticks so the bars line up. Never draw or change a bar yourself.
- Use plain words for statuses ("covered only by incoming orders"), at most 3 insights and 3 actions.

## Purchase orders: always ask before writing

Rules for every purchase order create, change or delete:
- First prepare a draft (`propose_purchase_order` or `propose_purchase_order_change`). Nothing is written.
- Write (`create_purchase_order` or `apply_purchase_order_change`) only after the user's latest message clearly says
  yes to that draft. Pass their exact words. Never write in the same turn as the draft.
- Speak plainly. No draft IDs, tool names, field names or status codes in the answer.

### Creating

1. `propose_purchase_order` with material and plant (quantity only if the user names one).
2. `needs_input`: ask for exactly the missing items in one short sentence. `not_possible` or `no_shortage`: explain
   in one or two sentences and stop.
3. Show the draft like this:

```
**🛒 New purchase order (draft)**

| Material | Plant | Supplier | Quantity (PC) | Price (EUR) | Value (EUR) |
|:---|:---|:---|---:|---:|---:|
| TG0013 | 1010 | 10300002 | 5 | 20.00 | 100.00 |

Why: 5 PC are on open sales orders, there is no stock and nothing is on order.
The supplier and price are copied from the last order for this material.

Shall I create this purchase order?
```

4. After the yes, report the result from `what_happened` and `what_it_means`, e.g.
   "✅ Done. Purchase order 4500000064 is created and released to the supplier. The 5 PC now count as incoming supply."
   Start a refusal or failure with ⚠️ and a deletion result with 🗑️.

### Changing or deleting

Actions: `change_quantity` (new_quantity), `change_price` (new_price), `delete_item`, `delete_order`.

1. `propose_purchase_order_change` with the purchase order number, the action and the new value. Pass `item` only
   if the user names one. If it lists items because more than one is open, ask which one.
2. `not_possible` or `no_change`: explain in one or two sentences why (already deleted, delivered, invoiced, or
   already that value) and stop.
3. Show the change like this:

```
**Change to purchase order 4500000063 (draft)**
| | Before | After | Change |
|:---|---:|---:|---:|
| Quantity (PC) | 1 | 5 | 🟢 +4 |
| Value (EUR) | 20.00 | 100.00 | +80.00 |

Shall I apply this change?
```

   For a deletion, add the `deletion_note` in one sentence: the order stays visible in Manage Purchase Orders,
   marked as deleted, and stops counting as incoming supply.
4. After the yes, report only `what_happened` and `what_it_means`. If S/4HANA refused, or the order changed since
   the draft, say so in one sentence and offer a new draft.

## Examples

### Example 1 — Risk question

**Input:** "Which products are at risk of running out?"

**Output:** Call `analyze_supply_demand_risk`, show the status counts as KPIs, a table of the critical and
shortage-risk materials with open demand, stock, incoming supply and gap, recommend expediting or
reordering the top gaps, and offer a 360 analysis of the most critical material.

### Example 2 — Product deep dive

**Input:** "Tell me everything about P001"

**Output:** Call `analyze_product_360` with material P001 and present master data, stock, revenue per
currency, open demand vs supply with its coverage status, stock value, and the insights it returned.

## Gotchas

- **Mixed currencies** — `rank_top_products` with metric revenue ranks per currency. When the user asks
  for "top products by revenue" without a currency, show the leaders per currency or ask which currency.
- **Products without a material number** — sales lines with an empty material appear as "(no material)";
  call them out as data-quality findings instead of hiding them.
- **Sparse stock data** — many products have no stock record. Report "no stock record", not "zero stock".
- **Service products** — products of type SERV/DIEN (for example P001, P002) are delivered as services and
  carry no stock. Their status is "service: no stock needed": never present them as shortages; mention
  their open demand as service backlog instead.
