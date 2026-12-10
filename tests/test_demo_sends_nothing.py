"""Demo mode must never load the Telegram library or touch the network."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = r'''
import asyncio, socket, sys, tempfile
_real_connect = socket.socket.connect
def no_net(self, address, *a, **k):
    # Windows asyncio builds its event loop on a loopback socket pair; that is not real network use.
    host = address[0] if isinstance(address, tuple) else address
    if isinstance(host, str) and (host.startswith("127.") or host in ("::1", "localhost")):
        return _real_connect(self, address, *a, **k)
    raise AssertionError(f"network used in demo mode: {address!r}")
socket.socket.connect = no_net
def no_conn(address, *a, **k):
    raise AssertionError(f"network used in demo mode: {address!r}")
socket.create_connection = no_conn
from tgbroadcast.storage import Storage, KIND_ANNOUNCEMENT
from tgbroadcast.demo_service import DemoTelegramService
from tgbroadcast.sender import BroadcastRunner
from tgbroadcast.throttle import ThrottlePolicy
st = Storage(tempfile.mktemp(suffix=".db"))
svc = DemoTelegramService(st, fail_rate=0.0)
r = svc.submit(svc.sync_dialogs()).result(10)
ids = [c.id for c in st.open_chats()]
bid, n, _ = st.create_broadcast(KIND_ANNOUNCEMENT, "demo", ids, confirmed=True)
p = ThrottlePolicy(min_delay=1, max_delay=1, rest_every=0, daily_cap=1000)
async def fast(_): pass
status = svc.submit(BroadcastRunner(st, svc, bid, policy=p, sleep=fast).run()).result(60)
assert status == "completed" and len(svc.sent) == n == 20, (status, len(svc.sent), n)
assert "telethon" not in sys.modules, "demo imported Telethon"
print("DEMO_OK")
'''


def test_demo_mode_loads_no_telegram_and_no_network(tmp_path):
    out = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, capture_output=True, text=True, timeout=120,
                         env={**os.environ, "TGB_HOME": str(tmp_path)})
    assert "DEMO_OK" in out.stdout, out.stderr
