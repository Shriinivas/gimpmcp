#!/usr/bin/env python3
"""
GIMP MCP Client
Command-line interface for executing code in GIMP via bridge plugin

Usage:
    python gimpmcp_client.py execute-code 'code=print("Hello from GIMP")'
    python gimpmcp_client.py execute-code 'code=layer = image.get_active_layer(); print(layer.get_name())'
"""

import argparse
import sys
import json
import tempfile
import os
import subprocess
import time
from typing import Dict, Any


def execute_gimp_command(command: str, params: str = "") -> Dict[str, Any]:
    """
    Execute a GIMP command and return the result.

    This is the main entry point used by both CLI and MCP server.

    Args:
        command: Command name (execute-code, get-info, get-viewport-screenshot)
        params: Parameter string for the command

    Returns:
        Result dictionary with success status and response/error
    """
    client = GimpClient()

    try:
        code = _get_code_for_command(command, params)
        result = client.execute_code(code)
        return result
    except ValueError as e:
        return {
            "success": False,
            "error": str(e)
        }


def _get_code_for_command(command: str, params: str = "") -> str:
    """
    Get Python code to execute for a given command.

    Args:
        command: Command name (execute-code, get-info, get-viewport-screenshot)
        params: Parameter string for the command

    Returns:
        Python code string to execute in GIMP
    """
    if command == "execute-code":
        attributes = parse_attributes(params)
        code = attributes.get('code', '')
        if not code:
            raise ValueError("No code provided")
        return code

    elif command == "get-info":
        return """
images = Gimp.get_images()
if not images:
    print('{"error": "No images open"}')
else:
    img = images[0]
    info = {
        "width": img.get_width(),
        "height": img.get_height(),
        "base_type": str(img.get_base_type()),
        "num_layers": len(img.get_layers()),
        "layers": [{"name": layer.get_name(), "visible": layer.get_visible(), "opacity": layer.get_opacity()} for layer in img.get_layers()]
    }
    import json
    print(json.dumps(info))
"""

    elif command == "get-viewport-screenshot":
        attributes = parse_attributes(params)
        max_size = attributes.get('max_size', '800')
        format_type = attributes.get('format', 'png')
        return_base64 = attributes.get('return_base64', 'true').lower() == 'true'

        return f"""
import tempfile
import base64
import os

images = Gimp.get_images()
if not images:
    print('{{"error": "No images open"}}')
else:
    img = images[0]

    # Create temp file
    temp_file = tempfile.mktemp(suffix='.{format_type}', prefix='gimp_export_')

    # Export using PDB
    pdb = Gimp.get_pdb()

    # Export as {format_type.upper()}
    procedure = pdb.lookup_procedure("file-{format_type}-export")
    config = procedure.create_config()
    config.set_property("image", img)
    config.set_property("file", Gio.File.new_for_path(temp_file))
    config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)

    procedure.run(config)

    # Read file info
    file_size = os.path.getsize(temp_file) if os.path.exists(temp_file) else 0

    result = {{
        "export_path": temp_file,
        "format": "{format_type}",
        "file_size": file_size,
        "width": img.get_width(),
        "height": img.get_height()
    }}

    # Add base64 if requested
    if {str(return_base64)}:
        with open(temp_file, 'rb') as f:
            image_data = f.read()
            base64_data = base64.b64encode(image_data).decode('utf-8')
            result["base64_data"] = base64_data

    import json
    print(json.dumps(result))
"""
    else:
        raise ValueError(f"Unknown command: {command}")


class GimpClient:
    """Client for communicating with GIMP via D-Bus"""

    def __init__(self):
        self.bus_name = "org.gimp.mcp.Bridge"
        self.object_path = "/org/gimp/mcp/Bridge"
        self.interface_name = "org.gimp.mcp.Bridge"

    def execute_code(self, code: str) -> Dict[str, Any]:
        """Execute Python code in GIMP via D-Bus"""
        try:
            # Call D-Bus method
            cmd = [
                "gdbus", "call",
                "--session",
                "--dest", self.bus_name,
                "--object-path", self.object_path,
                "--method", f"{self.interface_name}.ExecuteCode",
                code
            ]

            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)

            if result.returncode != 0:
                return {
                    "success": False,
                    "error": f"D-Bus call failed: {result.stderr}"
                }

            # Parse response (gdbus returns format like "('result',)")
            output = result.stdout.strip()
            if output.startswith("('") and output.endswith("',)"):
                # Extract JSON from D-Bus tuple format
                json_str = output[2:-3]
                response = json.loads(json_str)
                return {"success": True, "response": response}
            else:
                return {
                    "success": False,
                    "error": f"Unexpected D-Bus response format: {output}"
                }

        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": "D-Bus call timed out. Make sure GIMP is running and MCP D-Bus service is started."
            }
        except Exception as e:
            return {
                "success": False,
                "error": f"Client error: {str(e)}"
            }

    def format_response(self, result: Dict[str, Any]) -> str:
        """Format response for display"""
        if not result.get("success"):
            return f"❌ Error: {result.get('error', 'Unknown error')}"

        response_data = result.get("response", {})
        if response_data.get("status") == "success":
            data = response_data.get("data", {})
            message = data.get("message", "Code executed successfully")

            if data.get("execution_successful"):
                return f"✅ {message}"
            else:
                return f"❌ {message}"
        else:
            error = response_data.get("data", {}).get("error", "Unknown error")
            return f"❌ {error}"


def parse_attributes(param_str: str) -> Dict[str, Any]:
    """Parse parameter string into attributes dictionary"""
    if not param_str.strip():
        return {}

    attributes = {}

    # Simple key=value parsing
    # Handle code='...' specially for multiline code
    if 'code=' in param_str:
        # Extract code value (can be quoted)
        if "code='" in param_str:
            start = param_str.index("code='") + 6
            # Find matching quote
            end = start
            while end < len(param_str):
                if param_str[end] == "'" and (end == start or param_str[end-1] != '\\'):
                    break
                end += 1
            code = param_str[start:end]
            attributes['code'] = code
        elif 'code="' in param_str:
            start = param_str.index('code="') + 6
            end = start
            while end < len(param_str):
                if param_str[end] == '"' and (end == start or param_str[end-1] != '\\'):
                    break
                end += 1
            code = param_str[start:end]
            attributes['code'] = code
        else:
            # Unquoted code (up to next space or end)
            start = param_str.index('code=') + 5
            end = param_str.find(' ', start)
            if end == -1:
                end = len(param_str)
            code = param_str[start:end]
            attributes['code'] = code

    return attributes


def main():
    parser = argparse.ArgumentParser(
        description="GIMP MCP Client",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Execute simple code
  python gimpmcp_client.py execute-code "code='print(\"Hello GIMP\")'"

  # Get active layer info
  python gimpmcp_client.py execute-code "code='layer = image.get_active_layer(); print(layer.get_name() if layer else \"No active layer\")'"

  # Create a new layer
  python gimpmcp_client.py execute-code "code='new_layer = Gimp.Layer.new(image, \"Test Layer\", image.get_width(), image.get_height(), Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL); image.insert_layer(new_layer, None, 0)'"
        """
    )

    parser.add_argument("command", help="Command to execute (e.g., execute-code, get-info)")
    parser.add_argument("params", nargs="?", default="", help="Parameters string")
    parser.add_argument("-f", "--file", help="Read code from file")
    parser.add_argument("--parse-out", action="store_true", help="Parse and return structured JSON response")
    parser.add_argument("--pretty", action="store_true", help="Pretty print JSON output")

    args = parser.parse_args()

    client = GimpClient()

    try:
        # Handle file input for execute-code
        if args.file:
            if not os.path.exists(args.file):
                print(f"❌ File not found: {args.file}", file=sys.stderr)
                return 1
            with open(args.file, 'r') as f:
                code = f.read()
            # Execute code directly
            result = client.execute_code(code)
        else:
            # Use the shared function to execute command
            result = execute_gimp_command(args.command, args.params)

        # Format response
        if args.parse_out:
            # Structured JSON output
            output = {
                "command": args.command,
                "result": result
            }
            if args.pretty:
                print(json.dumps(output, indent=2))
            else:
                print(json.dumps(output))
        else:
            # Human-readable format
            print(client.format_response(result))

        return 0 if result.get("success") else 1

    except Exception as e:
        print(f"❌ Client error: {str(e)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())