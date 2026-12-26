"""Drive a running server with the official MCP client over Streamable HTTP.

    python scripts/mcp_smoke.py --url http://localhost:8000
"""
import argparse
import asyncio
import json
import urllib.request

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client


async def main(base: str) -> None:
    profile = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    request = urllib.request.Request(f"{base}/api/eval/token", json.dumps(profile).encode(), {"Content-Type": "application/json"})
    token = json.load(urllib.request.urlopen(request, timeout=30))["token"]
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http:
        async with Client(streamable_http_client(f"{base}/mcp", http_client=http)) as mcp:
            print("tools:", ", ".join(t.name for t in (await mcp.list_tools()).tools))

            async def call(name, **args):
                result = await mcp.call_tool(name, args)
                if result.is_error:
                    print(f"{name}: refused -> {result.content[0].text}")
                    return None
                print(f"{name}: ok")
                return result.structured_content

            found = await call("search_restaurants", max_price=300, max_eta_minutes=30, min_spice=4)
            dish = found["restaurants"][0]["matching_dishes"][0]
            await call("get_menu", restaurant_id=found["restaurants"][0]["id"])
            await call("add_to_cart", dish_id=dish["id"])
            await call("view_cart")
            await call("place_order", confirmation_id="made-up")
            preview = await call("preview_order", max_total=300)
            order = await call("place_order", confirmation_id=preview["confirmation_id"])
            await call("track_order", order_id=order["order_id"])
            await call("cancel_order", order_id=order["order_id"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    asyncio.run(main(parser.parse_args().url.rstrip("/")))
