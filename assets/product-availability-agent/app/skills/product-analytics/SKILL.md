---
name: product-analytics
description: |
  [WHAT] Playbook for product analytics answers: which analytics tool to use, how to chain them, and how to present KPIs, insights and next actions.
  [WHEN] Use for any analytical product question: overviews, best sellers, revenue drivers, shortage or stock-out risk, reorder decisions, inventory value, or a deep dive on one product.
  [NOT] Do not use for a simple stock lookup of one material in one plant; answer that directly with the stock tool.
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
| Simple "how much X in plant Y" | stock MCP tool directly | No playbook needed |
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

Use this structure, in markdown, and keep it scannable:

```
## <Headline: the single most important finding>

**Key figures**
| KPI | Value |
|---|---|
| ... | ... |

**What this means**
- 2–4 bullets of insight, each tied to a number from the tools.

**Recommended actions**
1. Concrete, data-backed action (e.g. "Expedite PO 4500000012 for P001: open demand exceeds stock by 40 AU").

**Explore next**
- 2–3 follow-up questions the user can ask, specific to this result.
```

Use a ranked table for rankings and risk lists (rank, material, description, value/status). Status
labels: 🔴 critical / shortage risk, 🟠 covered only with incoming supply, 🟢 covered from stock,
⚪ no open demand, 🛠️ service: no stock needed.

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
**New purchase order (draft)**
I can order **5 PC of TG0013** for plant 1010 from supplier 10300002 at 20.00 EUR each (**100.00 EUR**).

Why: 5 PC are on open sales orders, there is no stock and nothing is on order.
The supplier and price are copied from the last order for this material.

Shall I create this purchase order?
```

4. After the yes, report the result from `what_happened` and `what_it_means`, e.g.
   "Done. Purchase order 4500000064 is created and released to the supplier. The 5 PC now count as incoming supply."

### Changing or deleting

Actions: `change_quantity` (new_quantity), `change_price` (new_price), `delete_item`, `delete_order`.

1. `propose_purchase_order_change` with the purchase order number, the action and the new value. Pass `item` only
   if the user names one. If it lists items because more than one is open, ask which one.
2. `not_possible` or `no_change`: explain in one or two sentences why (already deleted, delivered, invoiced, or
   already that value) and stop.
3. Show the change like this:

```
**Change to purchase order 4500000063 (draft)**
| | Before | After |
|---|---|---|
| Quantity | 1 PC | 5 PC |
| Value | 20.00 EUR | 100.00 EUR |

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
