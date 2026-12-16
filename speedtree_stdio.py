"""Codex stdio transport for the installed dcc-mcp-speedtree file tools."""
import asyncio, json, os, runpy
from pathlib import Path
import yaml
import dcc_mcp_speedtree
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, ToolAnnotations, TextContent, CallToolResult

root = Path(dcc_mcp_speedtree.__file__).parent / "skills"
content = Path(os.environ["DCC_MCP_SPEEDTREE_EXECUTABLE"]).parents[1]
server = Server("speedtree", instructions=f"SpeedTree Modeler. Installed content (speedtree_root): {content}. Use absolute paths. File editing creates new files and does not modify live documents. Inspect before editing. Verify changes via official export.")
tools, scripts = {}, {}
for group in ("discovery", "nodes", "export", "production"):
    folder = root / ("speedtree-" + group)
    for item in yaml.safe_load((folder / "tools.yaml").read_text(encoding="utf8"))["tools"]:
        name = item["name"]
        path = folder / "scripts" / (name + ".py")
        if not path.is_file() or path.parent != folder / 'scripts':
            raise RuntimeError(name)
        hints = item.get("annotations", {})
        desc = item["description"]
        if "speedtree_root" in item["input_schema"].get("properties", {}):
            desc += f" Installed content directory: {content}"
        if name == "edit_graph":
            desc += " " + (folder / "SKILL.md").read_text(encoding="utf8").split("Each operation has",1)[1].split("No operation edits",1)[0].strip().replace("an `op` selector","Each operation has an `op` selector")
        tools[name] = Tool(name=name, description=desc, inputSchema=item["input_schema"],
            annotations=ToolAnnotations(readOnlyHint=hints.get("read_only_hint",False),
              destructiveHint=hints.get("destructive_hint",True), idempotentHint=hints.get("idempotent_hint",False),
              openWorldHint=hints.get("open_world_hint",False)))
        scripts[name] = path

@server.list_tools()
async def list_tools():
    return list(tools.values())

def execute(name, args):
    return runpy.run_path(str(scripts[name]), run_name="speedtree_entry")["main"](**args)

@server.call_tool()
async def call_tool(name, arguments):
    result = await asyncio.to_thread(execute, name, arguments)
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False, default=str))],
                          isError=result.get("success") is False)

async def serve():
    async with stdio_server() as (rx, tx):
        await server.run(rx, tx, server.create_initialization_options())

if __name__ == "__main__":
    asyncio.run(serve())
