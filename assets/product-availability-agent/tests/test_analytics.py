"""Unit tests for the product analytics tools (offline, mocked MCP tools from mcp-mock.json)."""
import json

import pytest

pytestmark = pytest.mark.usefixtures("add_agent_to_path")


@pytest.fixture
async def tools():
    from mcp_providers.agw import get_mcp_tools
    from analytics import get_analytics_tools

    mcp = await get_mcp_tools()
    assert mcp, "mcp-mock.json must provide mock MCP tools"
    return {t.name: t for t in get_analytics_tools(mcp)}


async def run(tools, name, **args):
    return json.loads(await tools[name].ainvoke(args))


# --------------------------------------------------------------------- one test per tool

async def test_analyze_product_360(tools):
    r = await run(tools, "analyze_product_360", material="P001")
    assert r["found"] is True
    assert r["description"] == "Product 1"
    assert r["stock"]["unrestricted"] == 30.0
    assert r["sales"]["open_quantity_by_unit"] == {"AU": 50.0}
    assert r["sales"]["revenue_by_currency"] == {"EUR": 6000.0}
    assert r["incoming_supply"]["open_quantity_by_unit"] == {"AU": 10.0}
    assert r["availability"]["status"] == "shortage risk"
    assert r["availability"]["gap"] == 10.0
    assert r["stock_value"] == [{"plant": "1010", "value": 3000.0, "currency": "EUR"}]


async def test_analyze_product_360_unknown_material(tools):
    r = await run(tools, "analyze_product_360", material="ZZZ999")
    assert r["found"] is False


async def test_rank_top_products_by_revenue(tools):
    r = await run(tools, "rank_top_products", metric="revenue", top_n=5)
    first = r["ranking"][0]
    assert (first["material"], first["currency"], first["value"]) == ("P002", "USD", 10000.0)
    eur = [x for x in r["ranking"] if x["currency"] == "EUR"]
    assert eur[0]["material"] == "P001" and eur[0]["share_pct"] == pytest.approx(93.75)
    assert r["totals"] == {"USD": 10000.0, "EUR": 6400.0}


async def test_rank_top_products_rejects_bad_metric(tools):
    r = await run(tools, "rank_top_products", metric="profit")
    assert "error" in r


async def test_analyze_supply_demand_risk(tools):
    r = await run(tools, "analyze_supply_demand_risk", top_n=10)
    by = {m["material"]: m for m in r["materials"]}
    assert by["P002"]["status"] == "critical: no stock or supply"
    assert by["P001"]["status"] == "shortage risk"
    assert by["FG011"]["status"] == "covered from stock"
    assert r["materials"][0]["material"] == "P002"  # most severe first


async def test_calculate_inventory_value(tools):
    r = await run(tools, "calculate_inventory_value")
    assert r["total_value_by_currency"] == {"EUR": 4250.0}   # 100 x 12.50 + 30 x 100
    assert r["top_lines"][0]["material"] == "P001"


async def test_get_portfolio_overview(tools):
    r = await run(tools, "get_portfolio_overview")
    assert r["products_in_master"] == 4
    assert r["products_by_type"] == {"FERT": 3, "SERV": 1}
    assert r["products_with_sales"] == 3
    assert r["sold_without_stock_record"] == ["P002"]


# --------------------------------------------------------------------- pure helpers

def test_parse_rows_shapes():
    from analytics import parse_rows

    rows = [{"__metadata": {"uri": "x"}, "Material": "A"}]
    assert parse_rows(json.dumps({"body": {"d": {"results": rows}}, "statusCode": 200})) == [{"Material": "A"}]
    assert parse_rows({"value": [{"Material": "B"}]}) == [{"Material": "B"}]
    assert parse_rows([{"Material": "C"}]) == [{"Material": "C"}]


def test_parse_rows_http_error():
    from analytics import AnalyticsError, parse_rows

    with pytest.raises(AnalyticsError):
        parse_rows({"body": "Forbidden", "statusCode": 403})


@pytest.mark.parametrize("stock,demand,incoming,status", [
    (100, 20, 0, "covered from stock"),
    (10, 20, 15, "covered only with incoming supply"),
    (5, 20, 5, "shortage risk"),
    (0, 20, 0, "critical: no stock or supply"),
    (10, 0, 0, "no open demand"),
])
def test_coverage_status(stock, demand, incoming, status):
    from analytics import coverage_status

    assert coverage_status(stock, demand, incoming)["status"] == status


async def test_missing_data_source_reports_error():
    from analytics import get_analytics_tools

    tool = {t.name: t for t in get_analytics_tools([])}["get_portfolio_overview"]
    r = json.loads(await tool.ainvoke({}))
    assert "not available" in r["error"]


def test_coverage_status_service_product():
    from analytics import SERVICE_STATUS, coverage_status

    result = coverage_status(0, 10, 0, "SERV")
    assert result["status"] == SERVICE_STATUS
    assert result["gap"] == 0.0
    assert coverage_status(0, 10, 0, "FERT")["status"] == "critical: no stock or supply"


@pytest.mark.parametrize("pct,expected", [
    (0, "░░░░░░░░░░ 0%"), (70, "███████░░░ 70%"), (100, "██████████ 100%"),
    (170, "██████████ 170%"), (200, "██████████ 200%"), (5000, "██████████ >200%"),
    (0.3, "░░░░░░░░░░ <1%"), (None, ""), (-5, "░░░░░░░░░░ 0%"),
])
def test_bar(pct, expected):
    from analytics import bar

    assert bar(pct) == expected


def test_coverage_carries_icon_and_bar():
    from analytics import coverage_status

    r = coverage_status(0, 10, 7)
    assert r["icon"] == "🔴" and r["coverage_bar"] == "███████░░░ 70%"
    assert coverage_status(10, 10, 0)["icon"] == "🟢"
    assert coverage_status(0, 10, 10)["icon"] == "🟠"
    assert coverage_status(0, 0, 0)["coverage_bar"] == ""
