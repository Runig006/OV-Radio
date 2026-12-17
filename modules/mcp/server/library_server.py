from mcp.server.mcpserver import MCPServer

from ov_radio.version import APP_VERSION

from ..tools.album_tools import ALBUM_TOOLS
from ..tools.artist_tools import ARTIST_TOOLS
from ..tools.song_tools import SONG_TOOLS

SERVER_NAME = "ov-radio"
SERVER_INSTRUCTIONS = (
    "The music library of OV-Radio. Search songs, artists and albums, read them by id, and fix their data. The edit "
    "tools need a user that can manage the library; the others only one that can view it."
)


def build_library_server() -> MCPServer:
    server = MCPServer(name=SERVER_NAME, version=APP_VERSION, instructions=SERVER_INSTRUCTIONS)
    for tool_list in (SONG_TOOLS, ARTIST_TOOLS, ALBUM_TOOLS):
        for tool in tool_list:
            server.add_tool(tool["function"], name=tool["name"], description=tool["description"])
    return server
