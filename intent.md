# Product Availability Agent

Conversational Joule agent for checking product stock in SAP S/4HANA Cloud.

## Business challenge

Sales reps and customer service agents need to quickly check product (material) stock availability by plant and storage location in SAP S/4HANA Cloud through a conversational Joule agent instead of opening Fiori apps.

## Business Goals & Success Criteria

| Metric | Baseline | Target | Timeline | Process / Capability | Source |
|--------|----------|--------|----------|----------------------|--------|
| Time to answer a stock availability question | ~2–3 min (Fiori app navigation) | < 20 s | At go-live | Manage product availability (BPS-353) | agent-derived |
| Stock questions answered without opening a Fiori app | 0% | ≥ 80% | 3 months after go-live | Manage inventory and warehouse operations (BPS-342) | agent-derived |

## Key Milestones

- **Stock lookup live**: the agent returns unrestricted stock for a material in a plant from the live S/4HANA Cloud system.
- **Breakdown available**: the agent breaks stock down by storage location and stock type on request.
- **Deployed to Joule**: the solution is deployed in Joule Studio and reachable via A2A.

## Business Architecture (RBA)

### End-to-End Process

Plan to Fulfill

### Process Hierarchy

```
Plan to Fulfill
└── Deliver Product to Fulfill (generic)
    └── Perform order promising (BPS-353)
        └── Manage product availability (BA-2904)
└── Manage Fulfillment (generic)
    └── Manage supply chain data and operations (BPS-342)
        └── Manage inventory and warehouse operations (BA-2937)
```

### Summary

Checking material stock by plant and storage location through Joule maps to "Manage product availability" and "Manage inventory and warehouse operations" in Plan to Fulfill.

## Fit Gap Analysis

| Requirement (business) | Standard asset(s) found | API ORD ID | MCP Server ORD ID | MCP Server Version | Webhook API ORD ID | Data Product ORD ID | Gap? | Notes / assumptions |
| ---------------------- | ----------------------- | ---------- | ----------------- | ------------------ | ------------------ | ------------------- | ---- | ------------------- |
| Read stock of a material by plant / storage location / stock type | Material Stock - Read (S/4HANA Cloud Public) | `sap.s4:apiResource:API_MATERIAL_STOCK_SRV:v1` | — | — | — | — | No | No SAP MCP server exists; a new MCP server is generated from the API spec. Verified live against the connected S/4HANA Cloud system. |
| Conversational access in Joule | Joule Studio agent | — | — | — | — | — | Yes | Custom agent built in Joule Studio (pro-code). |

### Key findings
- The connected backend is S/4HANA Cloud Public Edition; the on-premise variant (`OP_API_MATERIAL_STOCK_SRV`) is not reachable.
- No SAP-delivered MCP server exists for the stock APIs, so a customer MCP server is generated from `API_MATERIAL_STOCK_SRV`.
- The scope is read-only: no stock postings or reservations.
- ATP (confirmed availability dates) via Product Availability Info is out of scope for v1.

## Recommendations

### Product Availability Joule Agent

#### Executive Summary

Joule agent answering stock questions via a generated stock MCP server.

#### Recommended Solution

A Joule Studio solution with two assets: (1) an MCP server generated from the S/4HANA Cloud `API_MATERIAL_STOCK_SRV` OData API that exposes read-only stock tools, and (2) a Joule Studio AI agent that interprets questions like "How many FG011 do we have in plant 1010?" and calls the MCP tools to answer with totals and a breakdown by storage location and stock type.

#### Recommended solution category

AI Agent (with MCP server)

#### Intent fit
90%
