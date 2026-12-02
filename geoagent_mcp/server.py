"""Instancia única del servidor MCP.

Los módulos de `geoagent_mcp.tools` y `geoagent_mcp.prompts` importan `mcp`
desde aquí y registran sus tools/prompts con decoradores.
"""
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("local-duckdb-geo", stateless_http=True)
