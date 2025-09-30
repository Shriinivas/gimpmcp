#!/usr/bin/env python3
"""
GIMP MCP Bridge Plugin with D-Bus
Exposes D-Bus interface for executing Python code
"""

import gi

gi.require_version("Gimp", "3.0")
from gi.repository import Gimp

gi.require_version("GimpUi", "3.0")
from gi.repository import GimpUi

gi.require_version("Gegl", "0.4")
gi.require_version("Gio", "2.0")
from gi.repository import GObject, Gio, Gegl, GLib

import sys
import json
import traceback

BUS_NAME = "org.gimp.mcp.Bridge"
OBJECT_PATH = "/org/gimp/mcp/Bridge"
INTERFACE_NAME = "org.gimp.mcp.Bridge"

# D-Bus introspection XML
INTROSPECTION_XML = """
<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.gimp.mcp.Bridge">
    <method name="ExecuteCode">
      <arg type="s" name="code" direction="in"/>
      <arg type="s" name="result" direction="out"/>
    </method>
  </interface>
</node>
"""

# Global variables
_dbus_node_info = None
_dbus_connection = None
_registration_id = None
_name_owner_id = None
# Keep a list of references to prevent garbage collection
_keep_alive = []


class GimpMCPDBus(Gimp.PlugIn):
    """GIMP plugin that exposes D-Bus interface for code execution"""

    def __init__(self):
        super().__init__()

    def do_query_procedures(self):
        return ["gimp-mcp-dbus-start", "gimp-mcp-dbus-stop"]

    def do_set_i18n(self, procname):
        return False, None, None

    def do_create_procedure(self, name):
        if name == "gimp-mcp-dbus-start":
            procedure = Gimp.ImageProcedure.new(
                self, name, Gimp.PDBProcType.PLUGIN, self.start_dbus, None
            )
            procedure.set_sensitivity_mask(Gimp.ProcedureSensitivityMask.ALWAYS)
            procedure.set_menu_label("MCP D-Bus - Start")
            procedure.set_attribution("GIMP MCP", "GIMP MCP", "2025")
            procedure.add_menu_path("<Image>/Filters/Development")
            return procedure
        elif name == "gimp-mcp-dbus-stop":
            procedure = Gimp.ImageProcedure.new(
                self, name, Gimp.PDBProcType.PLUGIN, self.stop_dbus, None
            )
            procedure.set_sensitivity_mask(Gimp.ProcedureSensitivityMask.ALWAYS)
            procedure.set_menu_label("MCP D-Bus - Stop")
            procedure.set_attribution("GIMP MCP", "GIMP MCP", "2025")
            procedure.add_menu_path("<Image>/Filters/Development")
            return procedure

    def start_dbus(self, procedure, run_mode, image, drawables, config, data):
        """Start D-Bus service"""
        global _dbus_node_info, _dbus_connection, _registration_id, _name_owner_id, _keep_alive

        try:
            if _registration_id is not None:
                Gimp.message("MCP D-Bus: Already running")
                return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())

            print("MCP D-Bus: Starting...", flush=True)
            Gimp.message("MCP D-Bus: Starting...")

            # Parse introspection XML
            _dbus_node_info = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML)
            print("MCP D-Bus: Parsed introspection XML", flush=True)

            # Use Gio.bus_own_name which handles the connection lifecycle
            def on_bus_acquired(connection, name):
                global _dbus_connection, _registration_id
                print(f"MCP D-Bus: Bus acquired: {name}", flush=True)
                _dbus_connection = connection

                # Register object
                _registration_id = connection.register_object(
                    OBJECT_PATH,
                    _dbus_node_info.interfaces[0],
                    self.handle_method_call,
                    None,
                    None
                )
                print(f"MCP D-Bus: Object registered at {OBJECT_PATH}", flush=True)

            def on_name_acquired(connection, name):
                print(f"MCP D-Bus: Name acquired: {name}", flush=True)
                Gimp.message(f"MCP D-Bus: Service started on {name}")
                Gimp.message(f"MCP D-Bus: Object path: {OBJECT_PATH}")
                Gimp.message("MCP D-Bus: Ready to receive commands!")

            def on_name_lost(connection, name):
                print(f"MCP D-Bus: Name lost: {name}", flush=True)
                Gimp.message(f"MCP D-Bus: Warning - name lost: {name}")

            # Own the name on the session bus
            _name_owner_id = Gio.bus_own_name(
                Gio.BusType.SESSION,
                BUS_NAME,
                Gio.BusNameOwnerFlags.NONE,
                on_bus_acquired,
                on_name_acquired,
                on_name_lost
            )

            print(f"MCP D-Bus: Requesting name {BUS_NAME}...", flush=True)

            # Keep references alive to prevent garbage collection
            _keep_alive.clear()
            _keep_alive.append(_dbus_node_info)
            _keep_alive.append(self)
            _keep_alive.append(on_bus_acquired)
            _keep_alive.append(on_name_acquired)
            _keep_alive.append(on_name_lost)

            print(f"MCP D-Bus: Name ownership requested", flush=True)
            print("MCP D-Bus: Starting GLib main loop...", flush=True)

            # Create and run a main loop to keep the service running
            # This is the key - we need to block here like gimp-dbus does
            main_loop = GLib.MainLoop()

            # Store the loop so we can quit it later
            _keep_alive.append(main_loop)

            print("MCP D-Bus: Running main loop (plugin will stay active)...", flush=True)
            Gimp.message("MCP D-Bus: Service running (use Stop to terminate)")

            # This blocks until main_loop.quit() is called
            main_loop.run()

            print("MCP D-Bus: Main loop stopped", flush=True)
            return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())

        except Exception as e:
            error_msg = f"Failed to start D-Bus: {str(e)}\n{traceback.format_exc()}"
            Gimp.message(f"MCP D-Bus Error: {error_msg}")
            print(f"MCP D-Bus Error: {error_msg}", file=sys.stderr)
            return procedure.new_return_values(
                Gimp.PDBStatusType.EXECUTION_ERROR, GLib.Error(error_msg)
            )

    def stop_dbus(self, procedure, run_mode, image, drawables, config, data):
        """Stop D-Bus service"""
        global _dbus_connection, _registration_id, _name_owner_id, _keep_alive

        try:
            # Find and quit the main loop
            main_loop = None
            for item in _keep_alive:
                if isinstance(item, GLib.MainLoop):
                    main_loop = item
                    break

            if main_loop and main_loop.is_running():
                print("MCP D-Bus: Stopping main loop...", flush=True)
                main_loop.quit()
                Gimp.message("MCP D-Bus: Stopped")
            else:
                Gimp.message("MCP D-Bus: Not running")

            return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())

        except Exception as e:
            error_msg = f"Failed to stop D-Bus: {str(e)}"
            Gimp.message(f"MCP D-Bus Error: {error_msg}")
            return procedure.new_return_values(
                Gimp.PDBStatusType.EXECUTION_ERROR, GLib.Error(error_msg)
            )

    def handle_method_call(self, connection, sender, object_path, interface_name,
                          method_name, parameters, invocation):
        """Handle D-Bus method calls"""
        try:
            if method_name == "ExecuteCode":
                # Get code parameter
                code = parameters.unpack()[0]

                Gimp.message(f"MCP D-Bus: Executing code...")

                # Get active image and drawables
                images = Gimp.get_images()
                image = images[0] if images else None
                drawables = image.get_selected_drawables() if image else []

                # Execute the code
                result = self._execute_code(code, image, drawables)

                # Return result as JSON
                result_json = json.dumps(result)
                invocation.return_value(GLib.Variant.new_tuple(
                    GLib.Variant.new_string(result_json)
                ))

                if result.get("status") == "success":
                    Gimp.message("MCP D-Bus: Code executed successfully")
                else:
                    error = result.get("data", {}).get("error", "Unknown error")
                    Gimp.message(f"MCP D-Bus Error: {error}")

        except Exception as e:
            error_msg = f"Error handling method call: {str(e)}\n{traceback.format_exc()}"
            Gimp.message(f"MCP D-Bus Error: {error_msg}")
            invocation.return_error_literal(
                Gio.dbus_error_quark(),
                Gio.DBusError.FAILED,
                error_msg
            )

    def _execute_code(self, code, image, drawables):
        """Execute Python code with GIMP context"""
        try:
            # Create execution context with GIMP objects
            exec_globals = {
                "Gimp": Gimp,
                "GimpUi": GimpUi,
                "Gegl": Gegl,
                "GObject": GObject,
                "Gio": Gio,
                "GLib": GLib,
                "image": image,
                "drawables": drawables,
                "pdb": Gimp.get_pdb(),
            }

            # Execute the code
            exec(code, exec_globals)

            return {
                "status": "success",
                "data": {
                    "message": "Code executed successfully",
                    "execution_successful": True,
                },
            }

        except Exception as e:
            error_msg = f"Code execution error: {str(e)}\n{traceback.format_exc()}"
            return {
                "status": "error",
                "data": {"error": error_msg, "execution_successful": False},
            }


Gimp.main(GimpMCPDBus.__gtype__, sys.argv)