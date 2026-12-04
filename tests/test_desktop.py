import http.client
import json
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

from webcopy.desktop import DesktopServer


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = DesktopServer(data_dir=self.temp.name)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = self.server.url

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def request(self, path, payload=None, headers=None):
        request = urllib.request.Request(self.base + path, None if payload is None else json.dumps(payload).encode(), headers or ({'Content-Type': 'application/json'} if payload is not None else {}))
        try:
            response = urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return response.status, response.read(), response.headers

    def test_packaged_interface_and_request_boundaries(self):
        code, body, headers = self.request('')
        self.assertEqual(code, 200)
        self.assertNotIn(b'<?', body)
        self.assertIn(self.server.csrf.encode(), body)
        self.assertIn(b'id="desktop-stop"', body)
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertEqual(self.request('assets/app.js')[0], 200)
        self.assertEqual(self.request('../webcopy/desktop.py')[0], 404)
        self.assertEqual(self.request('bootstrap.php')[0], 404)
        self.assertEqual(self.request('api.php?action=status&id=../../secret')[0], 404)
        self.assertEqual(self.request('api.php?action=start', {'csrf': 'wrong'})[0], 403)
        self.assertEqual(self.request('', headers={'Origin': 'https://attacker.example'})[0], 403)
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        connection.request('GET', '/', headers={'Host': 'attacker.example'})
        self.assertEqual(connection.getresponse().status, 403)
        connection.close()

    def test_job_progress_download_and_duplicate_start(self):
        gate = threading.Event()
        entered = threading.Event()
        class FakeArchive:
            def __init__(self, options, output, progress):
                self.output = Path(output)
                self.progress = progress
            def run(self):
                self.progress({'status': 'running', 'progress_percent': 20, 'active': [{'url': 'https://example.com/', 'kind': 'Page'}]})
                entered.set()
                gate.wait(timeout=5)
                self.output.mkdir(parents=True)
                with zipfile.ZipFile(self.output / 'archive.zip', 'w') as z:
                    z.writestr('index.html', '<html>archived</html>')
                self.progress({'status': 'complete', 'progress_percent': 100, 'active': []})
        payload = {'csrf': self.server.csrf, 'authorized': True, 'url': 'https://example.com/'}
        with patch('webcopy.desktop.Archive', FakeArchive):
            try:
                code, body, _ = self.request('api.php?action=start', payload)
                self.assertEqual(code, 202)
                job_id = json.loads(body)['id']
                self.assertTrue(entered.wait(timeout=3))
                status = json.loads(self.request('api.php?action=status&id=' + job_id)[1])
                self.assertEqual(status['active'][0]['url'], 'https://example.com/')
                self.assertEqual(self.request('download.php?id=' + job_id)[0], 409)
                self.assertEqual(self.request('api.php?action=start', payload)[0], 409)
                self.assertEqual(self.request('api.php?action=shutdown', {'csrf': self.server.csrf})[0], 409)
            finally:
                gate.set()
            for _ in range(50):
                if self.server.jobs[job_id]['status'] == 'complete':
                    break
                time.sleep(.02)
            code, blob, headers = self.request('download.php?id=' + job_id)
            self.assertEqual(code, 200)
            self.assertEqual(headers['Content-Type'], 'application/zip')
            self.assertTrue(blob.startswith(b'PK'))

    def test_robots_block_is_preserved_by_desktop_worker(self):
        from webcopy.network import Response
        class Client:
            def get(self, url, before_request=None):
                if before_request:
                    before_request(url)
                if url.endswith('/robots.txt'):
                    return Response(url, 200, {'content-type': 'text/plain'}, b'User-agent: *\nDisallow: /')
                raise AssertionError('A robots-denied page must not be downloaded')
        payload = {'csrf': self.server.csrf, 'authorized': True, 'url': 'https://example.com/'}
        with patch('webcopy.engine.SafeClient', return_value=Client()):
            code, body, _ = self.request('api.php?action=start', payload)
            self.assertEqual(code, 202)
            job_id = json.loads(body)['id']
            for _ in range(100):
                state = json.loads(self.request('api.php?action=status&id=' + job_id)[1])
                if state['status'] not in ('queued', 'running'):
                    break
                time.sleep(.02)
            self.assertEqual(state['status'], 'blocked')
            self.assertEqual(state['progress_percent'], 0)
            self.assertEqual(state['skipped'], 1)
            self.assertIn('robots.txt', state['error'])
            self.assertEqual(self.request('download.php?id=' + job_id)[0], 409)

    def test_authorized_robots_override_is_explicit_and_defaults_to_respect(self):
        base = {'csrf': self.server.csrf, 'authorized': True, 'url': 'https://example.com/'}
        captured = []
        finished = threading.Event()
        def capture(job_id, options):
            captured.append(options.respect_robots)
            with self.server.job_lock:
                self.server.jobs[job_id]['status'] = 'complete'
            finished.set()
        with patch.object(self.server, 'run_job', side_effect=capture):
            for extra, expected in [({}, True), ({'ignore_robots': False}, True), ({'ignore_robots': True}, False)]:
                finished.clear()
                code, body, _ = self.request('api.php?action=start', {**base, **extra})
                self.assertEqual(code, 202)
                self.assertTrue(finished.wait(timeout=3))
                self.assertIs(captured[-1], expected)
                state = json.loads(self.request('api.php?action=status&id=' + json.loads(body)['id'])[1])
                self.assertIs(state['respect_robots'], expected)
        for invalid in ['true', 'false', 1, None]:
            self.assertEqual(self.request('api.php?action=start', {**base, 'ignore_robots': invalid})[0], 422)
        self.assertEqual(self.request('api.php?action=start', {**base, 'authorized': False, 'ignore_robots': True})[0], 422)

    def test_bad_inputs_do_not_start_workers(self):
        base = {'csrf': self.server.csrf, 'authorized': True, 'url': 'https://example.com/'}
        for override in [{'authorized': False}, {'depth': 99}, {'url': 'file:///secret'}, {'delay': .01}]:
            self.assertEqual(self.request('api.php?action=start', {**base, **override})[0], 422)
        self.assertEqual(self.server.jobs, {})
