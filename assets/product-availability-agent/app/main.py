from sap_cloud_sdk.aicore import set_aicore_config

set_aicore_config()

import logging
import os

import click
import uvicorn
from a2a.server.apps import A2AStarletteApplication
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentSkill
from sap_cloud_sdk import bootstrap
from starlette.middleware.base import BaseHTTPMiddleware

from agent_executor import AgentExecutor
from mcp_providers.agw import set_user_token, reset_user_token

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "5000"))


@click.command()
@click.option("--host", default=HOST)
@click.option("--port", default=PORT)
def main(host: str, port: int):
    skill = AgentSkill(
        id="product-availability-agent",
        name="product-availability-agent",
        description="An AI agent that answers product availability questions and runs product analytics on live SAP S/4HANA Cloud data: stock, product 360, best sellers, supply/demand shortage risk, inventory value and portfolio overview. It can also draft purchase orders for shortages, change or delete existing purchase orders, and writes only after you confirm",
        tags=["product", "availability", "analytics", "inventory", "sales"],
        examples=["How much stock of material FG011 do we have in plant 1010?", "Give me an overview of our product portfolio", "Which products are at risk of running out?", "What are our top 5 products by revenue in EUR?", "Tell me everything about P001", "Raise a purchase order for the shortage of TG10 in plant 1010", "Change the quantity of purchase order 4500000062 to 3 PC"],
    )
    agent_card = AgentCard(
        name="product-availability-agent",
        description="An AI agent that answers product availability questions and runs product analytics on live SAP S/4HANA Cloud data: stock, product 360, best sellers, supply/demand shortage risk, inventory value and portfolio overview. It can also draft purchase orders for shortages, change or delete existing purchase orders, and writes only after you confirm",
        url=os.environ.get("AGENT_PUBLIC_URL", f"http://{host}:{port}/"),
        version="1.0.0",
        default_input_modes=["text", "text/plain"],
        default_output_modes=["text", "text/plain"],
        capabilities=AgentCapabilities(streaming=True, push_notifications=False),
        skills=[skill],
    )
    server = A2AStarletteApplication(
        agent_card=agent_card,
        http_handler=DefaultRequestHandler(
            agent_executor=AgentExecutor(),
            task_store=InMemoryTaskStore(),
        ),
    )
    app = server.build()

    class JWTContextMiddleware(BaseHTTPMiddleware):
        """Extracts JWT token from Authorization header and sets it in context."""

        async def dispatch(self, request, call_next):
            auth_header = request.headers.get("authorization", "")
            token = auth_header[7:] if auth_header.lower().startswith("bearer ") else None
            token_ctx = set_user_token(token)
            try:
                return await call_next(request)
            finally:
                reset_user_token(token_ctx)

    app.add_middleware(JWTContextMiddleware)

    bootstrap(app)

    logger.info(f"Starting A2A server at http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()  # pylint: disable=no-value-for-parameter  # type: ignore[call-arg]
