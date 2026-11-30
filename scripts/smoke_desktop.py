"""Check a built CLI's bundled UI and local shutdown API without opening a browser."""
import json
import queue
import re
import subprocess
import sys
import threading
import urllib.request

executable = sys.argv[1]
subprocess.run([executable, '--version'], check=True, timeout=60)
process = subprocess.Popen([executable, '--serve', '--no-browser'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
lines = queue.Queue()
def read():
    for line in process.stdout:
        lines.put(line)
threading.Thread(target=read, daemon=True).start()
try:
    line = lines.get(timeout=60)
    match = re.search(r'http://127\.0\.0\.1:[0-9]+/', line)
    if not match:
        raise RuntimeError('App failed to start: ' + line)
    url = match.group()
    html = urllib.request.urlopen(url, timeout=10).read().decode()
    assert 'id="activity"' in html and 'id="desktop-stop"' in html and '<?php' not in html
    token = re.search(r'name="csrf-token" content="([a-f0-9]+)"', html).group(1)
    assert b'resourceRow' in urllib.request.urlopen(url + 'assets/app.js', timeout=10).read()
    request = urllib.request.Request(url + 'api.php?action=shutdown', json.dumps({'csrf': token}).encode(), {'Content-Type': 'application/json'})
    assert json.load(urllib.request.urlopen(request, timeout=10))['status'] == 'stopped'
    assert process.wait(timeout=10) == 0
    print('Bundled desktop server and interface: PASS')
finally:
    if process.poll() is None:
        process.kill()
        process.wait()
