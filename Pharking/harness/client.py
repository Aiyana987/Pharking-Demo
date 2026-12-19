"""One fixed local MCP subprocess per verification. No shell, network or plugin discovery."""
import asyncio
import os
from pathlib import Path
import sys

from .contract import VERSION, TOOL, MAX_LINE, compact, parse, verify_events

SERVER = str(Path(__file__).with_name("contract.py").resolve())


def check_result(result, args):
    if type(result) is not dict or result.get("isError") is not False:
        raise ValueError("tool_error")
    expected = verify_events(**args)
    if (result.get("structuredContent") != expected
            or result.get("content") != [dict(type="text", text=compact(expected))]):
        raise ValueError("tool_mismatch")
    return expected


async def _exchange(proc, args):
    async def rpc(method, params, rid=None):
        msg = dict(jsonrpc="2.0", method=method, params=params)
        if rid is not None:
            msg["id"] = rid
        line = (compact(msg) + "\n").encode("utf-8")
        if len(line) > MAX_LINE:
            raise ValueError("line_limit")
        proc.stdin.write(line)
        await proc.stdin.drain()
        if rid is None:
            return
        response = parse((await proc.stdout.readline()).decode("utf-8"))
        if (type(response) is not dict or set(response) != {"jsonrpc", "id", "result"}
                or type(response["id"]) is not int or response["id"] != rid
                or response["jsonrpc"] != "2.0" or type(response["result"]) is not dict):
            raise ValueError("protocol")
        return response["result"]

    init = await rpc("initialize", dict(protocolVersion=VERSION, capabilities={},
                                        clientInfo=dict(name="pharking-local", version="1.0")), 1)
    if (init.get("protocolVersion") != VERSION or type(init.get("capabilities")) is not dict
            or type(init["capabilities"].get("tools")) is not dict):
        raise ValueError("capabilities")
    await rpc("notifications/initialized", {})
    listing = await rpc("tools/list", {}, 2)
    if listing != {"tools": [TOOL]}:
        raise ValueError("allowlist")
    result = await rpc("tools/call", dict(name=TOOL["name"], arguments=args), 3)
    return check_result(result, args)


async def _run(args):
    # Windows can reject an empty environment (WinError 87). Keep secrets,
    # PATH and other inherited settings out of the isolated verifier.
    child_env = {"SystemRoot": os.environ["SystemRoot"]} if sys.platform == "win32" else {}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-S", "-B", SERVER, env=child_env, limit=MAX_LINE,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        return await asyncio.wait_for(_exchange(proc, args), timeout=5)
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=1)
        except TimeoutError:
            proc.kill()
            await proc.wait()


def stdio_verify(**args):
    return asyncio.run(_run(args))
