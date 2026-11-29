"""STY-5303: the app's log (tm/applog.py) — what goes wrong, with its date, read back in Settings → Diagnostics.

Every test writes to a temp folder: nothing here opens the log where the installed app keeps it.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server
from tm import applog
from tm.store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LogBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = os.path.join(tmp.name, 'logs')
        self.addCleanup(applog.close)
        self.assertEqual(applog.setup(self.folder), os.path.join(self.folder, 'app.log'))

    def texts(self):
        return [e['text'] for e in applog.tail()['entries']]


class AppLogTest(LogBase):
    def run_python(self, code, home, **env):
        """`code` in a fresh interpreter from the checkout, with HOME at `home` and no TM_LOG_DIR unless given."""
        full = {k: v for k, v in os.environ.items() if k != 'TM_LOG_DIR'}
        full.update(HOME=home, **env)
        return subprocess.Popen([sys.executable, '-c', code], cwd=ROOT, env=full, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def test_an_import_of_the_server_writes_nowhere(self):
        # What the suites and every script do: import it, never run main(). Not a file anywhere under HOME.
        home = os.path.join(self.folder, 'home')
        os.makedirs(home)
        self.assertEqual(self.run_python("import server; server.applog.info('x')", home).wait(60), 0)
        self.assertEqual([f for _, _, files in os.walk(home) for f in files], [])
        applog.close()
        self.assertIn('not open', applog.tail()['error'])
        applog.info('nowhere')  # a line while it is not open is simply not kept: no error

    def test_entries_come_back_newest_first_with_their_date_and_level(self):
        applog.started('1.7.0', 'a' * 40, 'started by hand')
        applog.warning('two\nlines')  # a message is one line
        entries = applog.tail()['entries']
        self.assertEqual([e['text'] for e in entries], ['two lines', 'started: version 1.7.0, engine aaaaaaaaaaaa, started by hand'])
        self.assertEqual([e['level'] for e in entries], ['WARNING', 'INFO'])
        self.assertRegex(entries[0]['at'], r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$')

    def test_an_exception_keeps_its_traceback_under_its_line(self):
        try:
            {}['missing']
        except KeyError:
            applog.exception('GET /api/x answered 500: KeyError')
        (entry,) = applog.tail()['entries']
        self.assertTrue(entry['text'].startswith('GET /api/x answered 500: KeyError\nTraceback'))
        self.assertIn("KeyError: 'missing'", entry['text'])

    def test_it_rotates_and_keeps_a_few_files(self):
        applog.close()
        with mock.patch.object(applog, 'MAX_BYTES', 2000):
            applog.setup(self.folder)
            for n in range(400):
                applog.info(f'line {n:04d} ' + 'x' * 40)
        files = sorted(os.listdir(self.folder))
        self.assertEqual(files, ['app.log', 'app.log.1', 'app.log.2', 'app.log.3'])  # BACKUPS older ones, no more
        self.assertTrue(all(os.path.getsize(os.path.join(self.folder, f)) <= 2000 for f in files))
        texts = [e['text'] for e in applog.tail(1000)['entries']]
        self.assertTrue(texts[0].startswith('line 0399'))  # the newest
        self.assertNotIn('line 0000 ' + 'x' * 40, texts)  # the oldest went
        self.assertEqual(texts, sorted(texts, reverse=True))  # read across the files, still newest first

    def test_a_folder_that_cannot_be_written_leaves_the_app_without_its_log(self):
        applog.close()
        blocked = os.path.join(self.folder, 'a-file')
        os.makedirs(self.folder, exist_ok=True)
        open(blocked, 'w').close()
        self.assertIsNone(applog.setup(os.path.join(blocked, 'logs')))
        self.assertTrue(applog.error())
        applog.info('still runs')  # no handler: nothing raises
        self.assertTrue(applog.tail()['error'])

    def test_on_an_iphone_the_import_opens_it_in_the_app_s_container(self):
        # The iOS app imports server.py with HOME set to its container and never runs main() (its python/ios_main.py).
        home = os.path.join(self.folder, 'container')
        self.assertEqual(self.run_python("import sys; sys.platform = 'ios'; import server", home).wait(60), 0)
        with open(os.path.join(home, 'Library', 'Logs', 'TaskManager', 'app.log'), encoding='utf-8') as f:
            self.assertRegex(f.read(), r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d INFO started: version .+, the iPhone app\n$')

    def test_the_server_says_when_it_starts_and_when_it_stops(self):
        # main() itself, on a free port, with a config of no vaults (nothing to read, nothing to ring), stopped as
        # launchd stops the installed app.
        home = os.path.join(self.folder, 'home')
        os.makedirs(home)
        config = os.path.join(home, 'config.json')
        with open(config, 'w', encoding='utf-8') as f:
            json.dump({'vaults': []}, f)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        logs = os.path.join(home, 'logs')
        code = f"import server; server.CONFIG_PATH = {config!r}; server.APP.config = server.load_config(); server.main()"
        proc = self.run_python(code, home, TM_PORT=str(port), TM_LOG_DIR=logs)
        path = os.path.join(logs, 'app.log')
        try:
            for _ in range(200):
                if os.path.exists(path):
                    with open(path, encoding='utf-8') as f:
                        if 'started' in f.read():
                            break
                time.sleep(0.05)
            proc.send_signal(signal.SIGTERM)
            self.assertEqual(proc.wait(30), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        texts = [e['text'] for e in applog.tail(folder=logs)['entries']]
        self.assertEqual(texts[0], 'stopped: SIGTERM')
        self.assertRegex(texts[1], rf'^started: version .+, engine .+, started by hand on port {port}$')

    def test_the_log_s_folder(self):
        with mock.patch.dict(os.environ, {'HOME': '/h', 'TM_LOG_DIR': ''}):
            os.environ.pop('TM_LOG_DIR')
            self.assertEqual(applog.default_folder('darwin'), '/h/Library/Logs/TaskManager')
            self.assertEqual(applog.default_folder('ios'), '/h/Library/Logs/TaskManager')  # HOME is the app's container
            with mock.patch.dict(os.environ, {'XDG_STATE_HOME': '/s'}):
                self.assertEqual(applog.default_folder('linux'), '/s/task-manager/logs')
        with mock.patch.dict(os.environ, {'TM_LOG_DIR': '/tmp/somewhere'}):
            self.assertEqual(applog.default_folder('darwin'), '/tmp/somewhere')


class PageLogTest(LogBase):
    def limit(self, per_minute=3):
        now = [0.0]
        return applog._Limit(per_minute, clock=lambda: now[0]), now

    def test_a_page_error_is_one_line_with_where_and_its_stack(self):
        out = applog.page({'kind': 'error', 'message': 'x is undefined', 'source': '/js/views/today.js?v=3', 'line': 12,
                           'col': 4, 'stack': 'at a (today.js:12)\nat b (main.js:3)', 'where': '#/today'})
        self.assertEqual(out, {'written': True})
        (text,) = self.texts()
        self.assertEqual(text, 'page: error: x is undefined at /js/views/today.js:12:4 (on #/today)\n    at a (today.js:12)\n    at b (main.js:3)')

    def test_a_failed_call_names_its_route_never_its_query(self):
        applog.page({'kind': 'api', 'method': 'GET', 'source': '/api/files/search?q=my secret words', 'status': 500,
                     'message': 'internal error', 'where': '#/find?q=my secret words'})
        (text,) = self.texts()
        self.assertEqual(text, 'page: GET /api/files/search answered 500: internal error (on #/find)')
        self.assertNotIn('secret', applog.tail()['entries'][0]['text'])

    def test_at_most_a_few_a_minute_and_the_rest_counted(self):
        limit, now = self.limit(3)
        written = [applog.page({'message': f'loop {n}'}, limit)['written'] for n in range(10)]
        self.assertEqual(written, [True] * 3 + [False] * 7)
        self.assertEqual(len(self.texts()), 3)
        now[0] = 61.0  # the next minute
        self.assertTrue(applog.page({'message': 'later'}, limit)['written'])
        self.assertEqual(self.texts()[:2], ['page: error: later', 'page: 7 more of its errors were not written (at most 3 a minute)'])

    def test_a_long_field_is_cut_and_a_bad_entry_refused(self):
        applog.page({'message': 'x' * 5000}, self.limit(5)[0])
        self.assertLess(len(self.texts()[0]), applog.FIELD_MAX + 40)
        with self.assertRaises(ValueError):
            applog.page(['not', 'an', 'object'], self.limit(5)[0])


class ServerLogTest(LogBase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.base = f'http://127.0.0.1:{cls.httpd.server_address[1]}'
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.saved_store = server.APP.store

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.APP.store = cls.saved_store

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        server.APP.store = Store(tmp.name)

    def request(self, method, path, body=None):
        headers = {'Content-Type': 'application/json', 'X-Task-Manager': '1', 'X-TM-Vault': server.APP.config['default_vault']}
        req = Request(self.base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
        try:
            with urlopen(req) as res:
                return res.status, json.loads(res.read())
        except HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_a_request_that_raises_still_answers_and_leaves_its_line(self):
        def boom(s, q, b):
            raise RuntimeError('a bug')
        with mock.patch.dict(server.ROUTES, {('GET', '/api/config'): boom}), mock.patch('traceback.print_exc'):
            status, out = self.request('GET', '/api/config?secret=1')
        self.assertEqual((status, out['error']), (500, 'internal error: RuntimeError: a bug'))  # as today
        (entry,) = applog.tail()['entries']
        self.assertEqual(entry['level'], 'ERROR')
        self.assertTrue(entry['text'].startswith('GET /api/config answered 500: RuntimeError: a bug\nTraceback'), entry['text'])
        self.assertNotIn('secret', entry['text'])

    def test_a_refusal_is_not_a_failure(self):
        self.request('GET', '/api/no-such-route')
        self.request('POST', '/api/create', {'type': 'nope'})
        self.assertEqual(applog.tail()['entries'], [])

    def test_the_page_writes_and_reads_it_back(self):
        status, out = self.request('POST', '/api/log', {'kind': 'rejection', 'message': 'TypeError: nope', 'where': '#/inbox'})
        self.assertEqual((status, out), (200, {'written': True}))
        status, out = self.request('GET', '/api/log?limit=5')
        self.assertEqual(status, 200)
        self.assertEqual(out['path'], os.path.join(self.folder, 'app.log'))
        self.assertEqual(out['platform'], server.platform())
        self.assertEqual(out['entries'][0]['text'], 'page: unhandled rejection: TypeError: nope (on #/inbox)')

    def test_it_is_the_app_s_and_no_vault_s(self):
        # Not about a vault: no X-TM-Vault needed, and no line in a vault's activity journal.
        req = Request(self.base + '/api/log', data=b'{"message": "m"}', headers={'Content-Type': 'application/json', 'X-Task-Manager': '1'}, method='POST')
        with urlopen(req) as res:
            self.assertEqual(json.loads(res.read()), {'written': True})
        with urlopen(Request(self.base + '/api/log')) as res:
            self.assertEqual(json.loads(res.read())['entries'][0]['text'], 'page: error: m')

    def test_the_page_s_line_needs_the_app_s_header(self):
        req = Request(self.base + '/api/log', data=b'{"message": "forged"}', headers={'Content-Type': 'application/json'}, method='POST')
        with self.assertRaises(HTTPError) as cm:
            urlopen(req)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 403)
        self.assertEqual(applog.tail()['entries'], [])

    def test_start_and_stop_say_the_version_and_the_engine(self):
        with mock.patch.object(server, 'app_version', return_value='1.7.0'), \
                mock.patch.object(server, 'app_build', return_value={'commit': 'b' * 40}), \
                mock.patch.dict(os.environ, {'TM_LOG_DIR': self.folder}):
            server.log_started('started by hand', 3100)
        applog.stopped('Ctrl-C')
        self.assertEqual(self.texts(), ['stopped: Ctrl-C', 'started: version 1.7.0, engine bbbbbbbbbbbb, started by hand on port 3100'])


if __name__ == '__main__':
    unittest.main()
