import json
import io
import ssl
import socket
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch, MagicMock

from webcopy.engine import Archive, Options, css_transform
from webcopy.network import FetchError, Response, SafeClient, PinnedHTTPS, HTTPStatusError, normalize, public_addresses


class FixtureClient:
    def __init__(self, fixtures):
        self.fixtures = fixtures
        self.calls = []

    def get(self, url, before_request=None):
        if before_request:
            before_request(url)
        self.calls.append(url)
        if url.endswith('/robots.txt'):
            return Response(url, 200, {'content-type': 'text/plain'}, b'User-agent: *\nDisallow: /private\n')
        if url not in self.fixtures:
            raise FetchError('HTTP 404')
        target, kind, body = self.fixtures[url]
        if before_request and target != url:
            before_request(target)
        return Response(target, 200, {'content-type': kind}, body.encode() if isinstance(body, str) else body)


class ArchiveTests(unittest.TestCase):
    def test_offline_graph_and_queries(self):
        root = 'https://example.com/'
        fixtures = {
            root: (root, 'text/html', '''<html><head><base href="/nested/"><link rel="stylesheet" href="/main.css" integrity="x"><style>.x{background:url('/inline.png')}</style></head><body><a href="/about#section">About</a><a href="/private">private</a><a href="https://other.test/">External</a><img src="/photo?v=1" srcset="/photo?v=1 1x, /photo?v=2 2x"><script src="/app.js"></script></body></html>'''),
            'https://example.com/main.css': ('https://example.com/main.css', 'text/css', '@import "theme.css"; .x{background:url("https://cdn.test/bg.png")}'),
            'https://example.com/theme.css': ('https://example.com/theme.css', 'text/css', '@font-face{src:url("font.woff2")}'),
            'https://cdn.test/bg.png': ('https://cdn.test/bg.png', 'image/png', b'bg'),
            'https://example.com/font.woff2': ('https://example.com/font.woff2', 'font/woff2', b'font'),
            'https://example.com/inline.png': ('https://example.com/inline.png', 'image/png', b'inline'),
            'https://example.com/about': ('https://example.com/about/', 'text/html', '<a id="section" href="/deeper">Deeper</a>'),
            'https://example.com/photo?v=1': ('https://example.com/photo?v=1', 'image/png', b'one'),
            'https://example.com/photo?v=2': ('https://example.com/photo?v=2', 'image/png', b'two'),
            'https://example.com/app.js': ('https://example.com/app.js', 'text/javascript', 'console.log("archived")'),
        }
        client = FixtureClient(fixtures)
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options(root, depth=1, delay=.1), folder, client=client)
            archive.rate_limit = lambda *args: None
            result = archive.run()
            report = json.loads((Path(folder) / 'site/crawl-report.json').read_text())
            mapping = report['resources']
            self.assertNotEqual(mapping['https://example.com/photo?v=1'], mapping['https://example.com/photo?v=2'])
            html = (Path(folder) / 'site' / mapping[root]).read_text()
            self.assertNotIn('<base', html)
            self.assertNotIn('integrity=', html)
            self.assertIn(Path(mapping['https://example.com/about/']).name + '#section', html)
            self.assertIn('https://other.test/', html)
            self.assertNotIn('https://example.com/private', client.calls)
            self.assertNotIn('https://example.com/deeper', client.calls)
            css = (Path(folder) / 'site' / mapping['https://example.com/main.css']).read_text()
            self.assertIn(Path(mapping['https://cdn.test/bg.png']).name, css)
            self.assertIn(Path(mapping['https://example.com/theme.css']).name, css)
            with zipfile.ZipFile(result) as z:
                self.assertIn('index.html', z.namelist())
                self.assertIn('crawl-report.json', z.namelist())
                self.assertFalse(any(name.startswith('/') or '..' in name for name in z.namelist()))

    def test_live_progress_tracks_work_and_only_finishes_after_zip_exists(self):
        root = 'https://example.com/'
        fixtures = {
            root: (root, 'text/html', '<img src="a.png"><script src="app.js"></script><img src="missing.png">'),
            root + 'a.png': (root + 'a.png', 'image/png', b'image'),
            root + 'app.js': (root + 'app.js', 'text/javascript', 'console.log(1)'),
        }
        snapshots = []
        with tempfile.TemporaryDirectory() as folder:
            def observe(state):
                snapshots.append(state)
                self.assertLessEqual(state['processed'], state['discovered'])
                if state['status'] == 'running':
                    self.assertEqual(state['processed'] + state['queued'] + len(state['active']), state['discovered'])
                if state['progress_percent'] == 100:
                    self.assertEqual(state['status'], 'complete')
                    with zipfile.ZipFile(Path(folder) / 'archive.zip') as exported:
                        self.assertIsNone(exported.testzip())
            archive = Archive(Options(root), folder, progress=observe, client=FixtureClient(fixtures))
            archive.rate_limit = lambda *args: None
            archive.run()
            root_active = next(state for state in snapshots if state['active'])
            self.assertEqual(root_active['active'][0]['url'], root)
            self.assertEqual(root_active['active'][0]['kind'], 'Page')
            asset_batch = next(state for state in snapshots if len(state['active']) == 3)
            self.assertEqual({item['kind'] for item in asset_batch['active']}, {'Image', 'Script'})
            self.assertTrue(any(state['status'] == 'rewriting' for state in snapshots))
            self.assertTrue(any(state['status'] == 'packaging' for state in snapshots))
            final = snapshots[-1]
            self.assertEqual(final['processed'], 4)
            self.assertEqual(final['failed'], 1)
            self.assertEqual(final['progress_percent'], 100)
            self.assertEqual(final['active'], [])
            self.assertEqual(final['queued'], 0)
            self.assertEqual({event['kind'] for event in final['logs']}, {'Page', 'Image', 'Script'})
            with zipfile.ZipFile(Path(folder) / 'archive.zip') as exported:
                report = json.loads(exported.read('crawl-report.json'))
                self.assertEqual(report['summary']['status'], 'complete')

    def test_failed_start_and_zip_failure_never_report_success(self):
        root = 'https://example.com/'
        for fixtures, fail_zip in [({}, False), ({root: (root, 'text/html', '<html>ok</html>')}, True)]:
            snapshots = []
            with tempfile.TemporaryDirectory() as folder:
                archive = Archive(Options(root), folder, progress=snapshots.append, client=FixtureClient(fixtures))
                archive.rate_limit = lambda *args: None
                if fail_zip:
                    with patch('webcopy.engine.zipfile.ZipFile', side_effect=OSError('disk full')), self.assertRaises(OSError):
                        archive.run()
                else:
                    with self.assertRaises(FetchError):
                        archive.run()
                self.assertFalse(any(state['status'] == 'complete' or state['progress_percent'] == 100 for state in snapshots))
                self.assertEqual(snapshots[-1]['active'], [])

    def test_robots_denial_is_blocked_at_zero_without_rewrite_or_download(self):
        root = 'https://example.com/'
        class DeniedClient(FixtureClient):
            def get(self, url, before_request=None):
                if url.endswith('/robots.txt'):
                    self.calls.append(url)
                    return Response(url, 200, {'content-type': 'text/plain'}, b'User-agent: archive.org_bot\nAllow: /\nUser-agent: *\nDisallow: /\nCrawl-delay: 10')
                return super().get(url, before_request)
        client = DeniedClient({root: (root, 'text/html', 'should not download')})
        snapshots = []
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options(root), folder, progress=snapshots.append, client=client)
            archive.rate_limit = lambda *args: None
            with self.assertRaisesRegex(FetchError, 'Blocked by robots.txt'):
                archive.run()
            final = snapshots[-1]
            self.assertEqual(final['status'], 'blocked')
            self.assertEqual(final['error_code'], 'robots_denied')
            self.assertEqual(final['skipped'], 1)
            self.assertEqual(final['failed'], 0)
            self.assertEqual(final['copied'], 0)
            self.assertTrue(all(state['progress_percent'] == 0 for state in snapshots))
            self.assertFalse(any(state['status'] in ('rewriting', 'packaging') for state in snapshots))
            self.assertEqual(client.calls, ['https://example.com/robots.txt'])
            self.assertFalse((Path(folder) / 'archive.zip').exists())

    def test_unavailable_robots_has_its_own_reason_and_fails_closed(self):
        root = 'https://example.com/'
        class UnavailableClient(FixtureClient):
            def get(self, url, before_request=None):
                if url.endswith('/robots.txt'):
                    raise FetchError('HTTP 503')
                return super().get(url, before_request)
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options(root), folder, client=UnavailableClient({}))
            with self.assertRaisesRegex(FetchError, 'Could not verify website rules.*HTTP 503'):
                archive.run()
            state = archive.state()
            self.assertEqual(state['status'], 'failed')
            self.assertEqual(state['error_code'], 'robots_unavailable')
            self.assertEqual(state['progress_percent'], 0)
            self.assertNotIn('disallows crawling', state['error'])
            self.assertEqual(archive.client.calls, [])

    def test_explicit_override_skips_robots_fetch_but_keeps_rate_limiting(self):
        root = 'https://example.com/'
        class Client(FixtureClient):
            def get(self, url, before_request=None):
                if url.endswith('/robots.txt'):
                    raise AssertionError('Override must not request robots.txt')
                return super().get(url, before_request)
        client = Client({root: (root, 'text/html', '<html>authorized snapshot</html>')})
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options(root, respect_robots=False), folder, client=client)
            archive.rate_limit = MagicMock()
            archive.run()
            archive.rate_limit.assert_called_once_with(root)
            self.assertEqual(client.calls, [root])
            self.assertFalse(archive.state()['respect_robots'])
            self.assertEqual(archive.state()['status'], 'complete')
            report = json.loads((Path(folder) / 'site/crawl-report.json').read_text())
            self.assertFalse(report['options']['respect_robots'])

    def test_missing_robots_still_allows_archive(self):
        root = 'https://example.com/'
        class MissingClient(FixtureClient):
            def get(self, url, before_request=None):
                if url.endswith('/robots.txt'):
                    raise FetchError('HTTP 404')
                return super().get(url, before_request)
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options(root), folder, client=MissingClient({root: (root, 'text/html', '<html>ok</html>')}))
            archive.rate_limit = lambda *args: None
            archive.run()
            self.assertEqual(archive.state()['status'], 'complete')
            self.assertEqual(archive.state()['progress_percent'], 100)

    def test_binary_asset_content_deduplication(self):
        root = 'https://example.com/'
        fixtures = {
            root: (root, 'text/html', '<img src="a.png"><img src="b.png">'),
            root + 'a.png': (root + 'a.png', 'image/png', b'identical'),
            root + 'b.png': (root + 'b.png', 'image/png', b'identical'),
        }
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options(root), folder, client=FixtureClient(fixtures))
            archive.rate_limit = lambda *args: None
            archive.run()
            self.assertEqual(archive.resources[root+'a.png']['path'], archive.resources[root+'b.png']['path'])

    def test_limits_and_start_failure(self):
        client = FixtureClient({'https://example.com/': ('https://example.com/', 'text/html', '<img src="a"><img src="b">')})
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options('https://example.com/', max_resources=1), folder, client=client)
            archive.rate_limit = lambda *args: None
            archive.run()
            self.assertEqual(len(archive.resources), 1)
            self.assertTrue(any('limit' in event['message'] for event in archive.events))
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options('https://example.com/missing'), folder, client=client)
            archive.rate_limit = lambda *args: None
            with self.assertRaises(FetchError):
                archive.run()
            self.assertFalse((Path(folder) / 'archive.zip').exists())

    def test_page_redirect_cannot_leave_hostname(self):
        client = FixtureClient({'https://example.com/': ('https://elsewhere.test/', 'text/html', 'no')})
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(Options('https://example.com/'), folder, client=client)
            archive.rate_limit = lambda *args: None
            with self.assertRaises(FetchError):
                archive.run()

    def test_css_escaped_urls_and_import(self):
        discovered = []
        result = css_transform(r'@import "nested.css";a{background:url(im\61 ge.png)}', lambda value: discovered.append(value) or 'local/' + value)
        self.assertEqual(discovered, ['nested.css', 'image.png'])
        self.assertIn('local/image.png', result)


class NetworkTests(unittest.TestCase):
    def test_normalize_and_bad_schemes(self):
        self.assertEqual(normalize('../page?q=1#anchor', 'https://EXAMPLE.com:443/a/b'), 'https://example.com/page?q=1')
        for url in ['file:///etc/passwd', 'ftp://example.com', 'http://user:secret@example.com', 'http://example.com:8080/', 'http://example.com/\nsecret', 'http://example.com\\@localhost']:
            with self.subTest(url=url), self.assertRaises(FetchError):
                normalize(url)

    def test_public_dns_blocks_internal_and_mixed_records(self):
        for address in ['127.0.0.1', '10.0.0.1', '169.254.169.254', '192.168.1.1', '100.64.0.1', '0.0.0.0', '::1', 'fc00::1', 'fe80::1', '::ffff:127.0.0.1', '64:ff9b::a00:1', '224.0.0.1', '192.0.0.8', '64:ff9b:1::a00:1', '3fff::1']:
            answer = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, 80))]
            with self.subTest(address=address), patch('socket.getaddrinfo', return_value=answer), self.assertRaises(FetchError):
                public_addresses('example.com', 80)
        answers = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 80)) for ip in ['93.184.216.34', '10.0.0.1']]
        with patch('socket.getaddrinfo', return_value=answers), self.assertRaises(FetchError):
            public_addresses('example.com', 80)

    def test_compression_bomb_and_large_body_rejected(self):
        import gzip
        for body, encoding in [(b'x' * 2048, 'identity'), (gzip.compress(b'x' * 100000), 'gzip')]:
            raw = MagicMock()
            raw.status = 200
            raw.getheaders.return_value = [('Content-Encoding', encoding)]
            raw.read.return_value = body
            connection = MagicMock()
            connection.getresponse.return_value = raw
            with patch('webcopy.network.public_addresses', return_value=['93.184.216.34']), patch('http.client.HTTPConnection', return_value=connection), self.assertRaises(FetchError):
                SafeClient('test', max_bytes=1024, retries=0).get('http://example.com/')

    def test_challenges_are_not_copied_or_retried_even_with_success_status(self):
        for status in (200, 403, 503):
            raw = MagicMock()
            raw.status = status
            raw.getheaders.return_value = [('cf-mitigated', 'challenge')]
            raw.read.return_value = b'<html>Verify you are human</html>'
            connection = MagicMock()
            connection.getresponse.return_value = raw
            with patch('webcopy.network.public_addresses', return_value=['93.184.216.34']), patch('http.client.HTTPConnection', return_value=connection), patch('webcopy.network.time.sleep') as sleep:
                with self.assertRaisesRegex(HTTPStatusError, 'Cloudflare browser verification required'):
                    SafeClient('test').get('http://example.com/')
                self.assertEqual(connection.request.call_count, 1)
                sleep.assert_not_called()

    def test_curl_challenges_are_reported_without_retrying_transport(self):
        client = SafeClient('test')
        connection = MagicMock()
        connection.request.side_effect = ssl.SSLEOFError(8, 'unexpected EOF')
        challenge = Response('https://example.com/', 403, {'cf-mitigated': 'challenge'}, b'challenge')
        with patch('webcopy.network.public_addresses', return_value=['93.184.216.34']), patch('webcopy.network.PinnedHTTPS', return_value=connection), patch('webcopy.network.shutil.which', return_value='/usr/bin/curl'), patch.object(client, '_curl_get', return_value=challenge) as curl:
            with self.assertRaisesRegex(HTTPStatusError, 'Cloudflare browser verification required'):
                client.get('https://example.com/')
            self.assertEqual(curl.call_count, 1)

    def test_error_messages_and_missing_robots_compatibility(self):
        self.assertIn('Access denied by the website', str(HTTPStatusError(403, {})))
        self.assertIn('Login required', str(HTTPStatusError(401, {})))
        self.assertEqual(str(HTTPStatusError(404, {})), 'HTTP 404')
        self.assertEqual(str(HTTPStatusError(410, {})), 'HTTP 410')
        with tempfile.TemporaryDirectory() as folder:
            client = FixtureClient({})
            with patch.object(client, 'get', side_effect=HTTPStatusError(403, {'cf-mitigated': 'challenge'})):
                archive = Archive(Options('https://example.com/', respect_robots=False), folder, client=client)
                with self.assertRaisesRegex(FetchError, 'Starting page could not be copied: HTTP 403: Cloudflare'):
                    archive.run()
            self.assertFalse((Path(folder) / 'archive.zip').exists())

    def test_tls_eof_uses_revalidated_pinned_fallback(self):
        client = SafeClient('test', retries=0)
        fallback = Response('https://example.com/', 200, {'content-type': 'text/html'}, b'ok')
        connection = MagicMock()
        connection.request.side_effect = ssl.SSLEOFError(8, 'unexpected EOF')
        policy = MagicMock()
        with patch('webcopy.network.public_addresses', return_value=['93.184.216.34']) as dns, patch('webcopy.network.PinnedHTTPS', return_value=connection), patch('webcopy.network.shutil.which', return_value='/usr/bin/curl'), patch.object(client, '_curl_get', return_value=fallback) as curl:
            self.assertEqual(client.get('https://example.com/', before_request=policy).body, b'ok')
            self.assertEqual(dns.call_count, 2)
            self.assertEqual(policy.call_count, 2)
            curl.assert_called_once_with('/usr/bin/curl', 'https://example.com/', '93.184.216.34')

    def test_certificate_verification_errors_never_use_fallback(self):
        client = SafeClient('test', retries=0)
        connection = MagicMock()
        connection.request.side_effect = ssl.SSLCertVerificationError(1, 'certificate expired')
        with patch('webcopy.network.public_addresses', return_value=['93.184.216.34']), patch('webcopy.network.PinnedHTTPS', return_value=connection), patch.object(client, '_curl_get') as curl:
            with self.assertRaisesRegex(FetchError, 'certificate verification failed'):
                client.get('https://example.com/')
            curl.assert_not_called()
        tls = PinnedHTTPS('example.com', 443, '93.184.216.34', 20)
        self.assertTrue(tls._context.check_hostname)
        self.assertEqual(tls._context.verify_mode, ssl.CERT_REQUIRED)

    def test_curl_response_and_guard_options(self):
        client = SafeClient('test', retries=0)
        commands = []
        def launch(command, **kwargs):
            commands.append(command)
            self.assertNotIn('shell', kwargs)
            Path(command[command.index('--dump-header')+1]).write_bytes(b'HTTP/2 103\r\nLink: </early.css>\r\n\r\nHTTP/2 200\r\nContent-Type: text/html\r\n\r\n')
            process = MagicMock()
            process.stdout = io.BytesIO(b'<html>ok</html>')
            process.wait.return_value = 0
            process.poll.return_value = 0
            return process
        with patch('webcopy.network.subprocess.Popen', side_effect=launch):
            response = client._curl_get('/usr/bin/curl', 'https://example.com/page', '93.184.216.34')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, b'<html>ok</html>')
        self.assertEqual(response.content_type, 'text/html')
        command = commands[0]
        self.assertEqual(command[1], '--disable')
        self.assertEqual(command[command.index('--resolve')+1], 'example.com:443:93.184.216.34')
        self.assertEqual(command[command.index('--proxy')+1], '')
        self.assertEqual(command[command.index('--noproxy')+1], '*')
        self.assertEqual(command[command.index('--proto')+1], '=https')
        self.assertIn('--globoff', command)
        for option in ['--insecure', '-k', '--location', '-L', '--compressed']:
            self.assertNotIn(option, command)

    def test_curl_fallback_limits_body_even_without_content_length(self):
        client = SafeClient('test', max_bytes=1024, retries=0)
        process = MagicMock()
        process.stdout = io.BytesIO(b'x' * 4096)
        process.poll.return_value = None
        with patch('webcopy.network.subprocess.Popen', return_value=process), self.assertRaisesRegex(FetchError, 'size limit'):
            client._curl_get('/usr/bin/curl', 'https://example.com/', '93.184.216.34')
        process.kill.assert_called_once()

    def test_curl_redirect_cannot_enter_private_network(self):
        client = SafeClient('test', retries=0)
        connection = MagicMock()
        connection.request.side_effect = ssl.SSLEOFError(8, 'unexpected EOF')
        redirect = Response('https://example.com/', 302, {'location': 'https://127.0.0.1/secret'}, b'')
        with patch('webcopy.network.public_addresses', side_effect=[['93.184.216.34'], ['93.184.216.34'], FetchError('Non-public network address blocked')]), patch('webcopy.network.PinnedHTTPS', return_value=connection), patch('webcopy.network.shutil.which', return_value='/usr/bin/curl'), patch.object(client, '_curl_get', return_value=redirect) as curl:
            with self.assertRaisesRegex(FetchError, 'Non-public'):
                client.get('https://example.com/')
            self.assertEqual(curl.call_count, 1)

    def test_pins_socket_and_rechecks_redirect(self):
        raw = MagicMock()
        raw.status = 302
        raw.getheaders.return_value = [('Location', 'http://127.0.0.1/metadata')]
        raw.read.return_value = b''
        connection = MagicMock()
        connection.getresponse.return_value = raw
        answers = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 80))]
        def lookup(host, port, **kwargs):
            if host == '127.0.0.1':
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', port))]
            return answers
        with patch('socket.getaddrinfo', side_effect=lookup), patch('http.client.HTTPConnection', return_value=connection) as construct:
            with self.assertRaises(FetchError):
                SafeClient('test', retries=0).get('http://example.com/')
            construct.assert_called_once_with('93.184.216.34', 80, timeout=20)
            self.assertEqual(connection.request.call_args.kwargs['headers']['Host'], 'example.com')


if __name__ == '__main__':
    unittest.main()
