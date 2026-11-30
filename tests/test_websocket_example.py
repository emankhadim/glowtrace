"""Exercise the dependency-free Node example against the actual local hub."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess

from aiohttp.test_utils import TestServer
from aiohttp import ClientSession
import pytest

from glowtrace.server import make_app


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js is not installed')
def test_node_websocket_example():
    major = int(subprocess.check_output(['node', '--version'], text=True).strip().lstrip('v').split('.')[0])
    if major < 22:
        pytest.skip('Node.js 22 or newer is required')

    async def run():
        import os

        async with TestServer(make_app()) as server:
            url = server.make_url('/ws')
            env = {**os.environ, 'GLOWTRACE_URL': str(url).replace('http:', 'ws:', 1)}
            script = Path(__file__).resolve().parents[1] / 'examples' / 'websocket_run.mjs'
            proc = await asyncio.create_subprocess_exec('node', str(script), env=env,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=10)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                raise
            assert proc.returncode == 0, stderr.decode()
            assert b'Sent a session' in stdout
            async with ClientSession() as client:
                async with client.ws_connect(url) as viewer:
                    events = json.loads(await asyncio.wait_for(viewer.receive_str(), timeout=5))
            nodes = [e for e in events if e['type'] == 'node']
            assert [n['kind'] for n in nodes] == ['session', 'agent', 'tool']
            session, agent, tool = nodes
            assert agent['parent'] == session['id'] and tool['parent'] == agent['id']
            updates = {e['id']: e for e in events if e['type'] == 'update'}
            assert set(updates) == {n['id'] for n in nodes}
            assert all(e['status'] == 'done' for e in updates.values())
            assert updates[tool['id']]['result'] == 2
            assert updates[session['id']]['output'] == 'Two items'

    asyncio.run(run())
