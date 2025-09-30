#!/usr/bin/env python3
"""
GIMP MCP Server
Model Context Protocol server for controlling GIMP via bridge plugin

Provides access to GIMP operations through code execution interface
"""

import asyncio
import json
import logging
import subprocess
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, Optional

from mcp.server.fastmcp import FastMCP, Context
from mcp.types import ImageContent
import base64

# Import shared client functions
from gimpmcp_client import execute_gimp_command

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("GimpMCP")


# All GIMP communication is handled by gimpmcp_client module


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncIterator[Dict[str, Any]]:
    """Manage server startup and shutdown lifecycle"""
    logger.info("GIMP MCP server starting up")
    logger.info("Make sure GIMP is running with D-Bus service enabled: Filters > Development > MCP D-Bus - Start")

    try:
        yield {}
    finally:
        logger.info("GIMP MCP server shut down")


# Create the MCP server
mcp = FastMCP("GimpMCP", lifespan=server_lifespan)


def format_response(result: Dict[str, Any]) -> str:
    """Format operation result for clean AI client display"""
    # Handle client result format (has "success" and "response" keys)
    if "success" in result:
        if not result.get("success"):
            return f"❌ {result.get('error', 'Unknown error')}"

        # Extract the actual response
        response_data = result.get("response", {})
        if response_data.get("status") == "success":
            data = response_data.get("data", {})
            message = data.get("message", "Operation completed successfully")

            details = []

            # Execution status
            if "execution_successful" in data:
                if data["execution_successful"]:
                    details.append("**Execution**: ✅ Success")
                else:
                    details.append("**Execution**: ❌ Failed")

            # Build final response
            is_failure = "execution_successful" in data and data["execution_successful"] == False
            emoji = "❌" if is_failure else "✅"

            if details:
                return f"{emoji} {message}\n\n" + "\n".join(details)
            else:
                return f"{emoji} {message}"
        else:
            error = response_data.get("data", {}).get("error", "Unknown error")
            return f"❌ {error}"

    # Handle direct response format (legacy)
    elif result.get("status") == "success":
        data = result.get("data", {})
        message = data.get("message", "Operation completed successfully")

        details = []

        # Execution status
        if "execution_successful" in data:
            if data["execution_successful"]:
                details.append("**Execution**: ✅ Success")
            else:
                details.append("**Execution**: ❌ Failed")

        # Build final response
        is_failure = "execution_successful" in data and data["execution_successful"] == False
        emoji = "❌" if is_failure else "✅"

        if details:
            return f"{emoji} {message}\n\n" + "\n".join(details)
        else:
            return f"{emoji} {message}"

    else:
        error = result.get("data", {}).get("error", "Unknown error")
        return f"❌ {error}"


@mcp.tool()
def execute_gimp_code(ctx: Context, code: str) -> str:
    """
    Execute arbitrary Python code in GIMP with access to the GIMP 3 API.

    WORKING EXAMPLE - Create 1920x1080 image with blue rectangle (USE THIS PATTERN):

    img = Gimp.Image.new(1920, 1080, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(img, "Layer", 1920, 1080, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL)
    img.insert_layer(layer, None, 0)
    Gimp.context_set_foreground(Gegl.Color.new("blue"))
    proc = pdb.lookup_procedure("gimp-drawable-fill")
    cfg = proc.create_config()
    cfg.set_property("drawable", layer)
    cfg.set_property("fill-type", Gimp.FillType.FOREGROUND)
    proc.run(cfg)
    Gimp.Display.new(img)
    Gimp.displays_flush()

    CRITICAL RULES (GIMP 3, NOT GIMP 2):

    ✅ Colors: Gegl.Color.new("blue") or Gegl.Color.new("rgb(1.0,0.0,0.0)")
    ❌ NEVER: Gimp.RGB() - Does NOT exist in GIMP 3

    ✅ Context: Gimp.context_set_foreground(Gegl.Color.new("red"))
    ❌ NEVER: pdb "gimp-context-set-foreground" - property names are wrong

    ✅ PDB: proc = pdb.lookup_procedure("name"); cfg = proc.create_config(); proc.run(cfg)
    ❌ NEVER: pdb.run_procedure() or pdb.gimp_* shortcuts - GIMP 2 only

    ✅ Direct methods: layer.set_offsets(x, y) - prefer over PDB when available
    ✅ ALWAYS: Gimp.displays_flush() after changes

    Available: Gimp, GimpUi, Gegl, GObject, Gio, GLib, image, drawables, pdb
    D-Bus required: Filters > Development > MCP D-Bus - Start
    Docs: https://developer.gimp.org/api/3.0/libgimp/

    Parameter:
        code (str): Python code to execute in GIMP
    """
    try:
        # Use client function with code parameter
        params = f"code='{code}'"
        result = execute_gimp_command("execute-code", params)
        return format_response(result)

    except Exception as e:
        logger.error(f"Error in execute_gimp_code: {e}")
        return f"❌ Operation failed: {str(e)}"


@mcp.tool()
def get_gimp_info(ctx: Context) -> str:
    """
    Get information about the current GIMP document.

    Returns document properties including:
    - Image dimensions (width, height)
    - Base type (RGB, Grayscale, Indexed)
    - Number of layers
    - Layer information (name, visibility, opacity)

    Returns:
        Formatted string with document information
    """
    try:
        result = execute_gimp_command("get-info", "")
        return format_response(result)
    except Exception as e:
        logger.error(f"Error in get_gimp_info: {e}")
        return f"❌ Operation failed: {str(e)}"


@mcp.tool()
def get_gimp_viewport_screenshot(
    ctx: Context, format: str = "png", max_size: int = 800
) -> str:
    """
    Capture a screenshot of the current GIMP viewport/image.

    Parameters:
        format (str): Output format (default: "png")
        max_size (int): Maximum size in pixels for the largest dimension (default: 800)

    Returns:
        Formatted string with export information including base64 image data
    """
    try:
        params = f"format={format} max_size={max_size} return_base64=true"
        result = execute_gimp_command("get-viewport-screenshot", params)
        return format_response(result)
    except Exception as e:
        logger.error(f"Error in get_gimp_viewport_screenshot: {e}")
        return f"❌ Operation failed: {str(e)}"


def main():
    """Run the GIMP MCP server"""
    logger.info("Starting GIMP MCP Server...")
    mcp.run()


if __name__ == "__main__":
    main()