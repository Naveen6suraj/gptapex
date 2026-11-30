import pytest
import json
from unittest.mock import AsyncMock, patch

from src.agent_tools import ToolBlock, parse_tool_blocks
from src.tool_schemas import function_call_to_tool_block
from src.tool_execution import execute_tool_block

def test_browser_tool_parsing():
    # 1. Test parsing bare browser fenced code block
    text_bare = """
Some reasoning.
```browser_tabs
{"action": "new", "url": "https://example.com"}
```
Prose.
"""
    blocks = parse_tool_blocks(text_bare)
    assert len(blocks) == 1
    # Note: tag browser_tabs maps to qualified or bare depending on how it's handled.
    # In function_call_to_tool_block we map browser_ to mcp__builtin_browser__.
    # For fenced blocks, tag is parsed as "browser_tabs" first.
    assert blocks[0].tool_type == "browser_tabs"
    assert json.loads(blocks[0].content)["url"] == "https://example.com"

    # 2. Test parsing qualified browser fenced code block
    text_qual = """
```mcp__builtin_browser__browser_tabs
{"action": "new", "url": "https://example.com"}
```
"""
    blocks_qual = parse_tool_blocks(text_qual)
    assert len(blocks_qual) == 1
    assert blocks_qual[0].tool_type == "mcp__builtin_browser__browser_tabs"


def test_browser_tool_schema_conversion():
    # Test function_call_to_tool_block converts bare browser tool name to qualified MCP name
    block = function_call_to_tool_block("browser_tabs", '{"action": "new", "url": "https://example.com"}')
    assert block is not None
    assert block.tool_type == "mcp__builtin_browser__browser_tabs"
    assert json.loads(block.content)["url"] == "https://example.com"

    # Test function_call_to_tool_block handles already qualified name
    block_qual = function_call_to_tool_block("mcp__builtin_browser__browser_tabs", '{"action": "new", "url": "https://example.com"}')
    assert block_qual is not None
    assert block_qual.tool_type == "mcp__builtin_browser__browser_tabs"


@pytest.mark.asyncio
async def test_browser_tool_execution_routing():
    # Mock MCP Manager
    mock_mcp = AsyncMock()
    mock_mcp.call_tool.return_value = {"output": "Browser opened", "exit_code": 0}
    
    with patch("src.tool_execution.get_mcp_manager", return_value=mock_mcp), \
         patch("src.tool_execution.owner_is_admin_or_single_user", return_value=True):
        # 1. Execute bare browser tool
        block_bare = ToolBlock("browser_tabs", '{"action": "new", "url": "https://example.com"}')
        desc, result = await execute_tool_block(block_bare)
        
        assert desc == "browser: browser_tabs"
        assert result["exit_code"] == 0
        mock_mcp.call_tool.assert_called_once_with(
            "mcp__builtin_browser__browser_tabs",
            {"action": "new", "url": "https://example.com"}
        )
        
        # 2. Execute qualified browser tool
        mock_mcp.reset_mock()
        block_qual = ToolBlock("mcp__builtin_browser__browser_tabs", '{"action": "new", "url": "https://example.com"}')
        desc_qual, result_qual = await execute_tool_block(block_qual)
        
        assert desc_qual == "mcp: mcp__builtin_browser__browser_tabs"
        assert result_qual["exit_code"] == 0
        mock_mcp.call_tool.assert_called_once_with(
            "mcp__builtin_browser__browser_tabs",
            {"action": "new", "url": "https://example.com"}
        )
