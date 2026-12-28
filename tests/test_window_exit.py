"""Exercise the same closing handler that pywebview calls for Alt+F4 and the caption."""
import threading
import unittest

from panxu.jobs import JobManager, UserError
from panxu.tray import caption
from panxu.window_exit import WindowExit
from panxu.windowing import WindowControls


class WindowExitTest(unittest.TestCase):
    def setUp(self):
        self.jobs = JobManager()
        self.calls = []
        self.tray = True
        self.exit = WindowExit(self.jobs, self)
        self.addCleanup(self.jobs.stop, timeout=2)

    def state(self):
        return {'tray': self.tray}

    def perform(self, action):
        if not self.tray and action == 'tray':
            raise UserError('托盘不可用')
        self.calls.append(action)
        if action == 'close':
            self.assertTrue(self.exit.closing())

    def start(self, kind='plan_execute', blocked=None, stage='junk'):
        began = threading.Event()

        def work(job):
            job.update(done=12, detail='private/path', stage=stage)
            began.set()
            (blocked or job.cancel).wait(8)
            return {'result': 12}
        job_id = self.jobs.start(kind, work)
        self.assertTrue(began.wait(2))
        return self.jobs.get(job_id)

    def prompt(self):
        self.assertFalse(self.exit.closing())
        request = self.exit.pending()
        self.assertTrue(request)
        self.assertNotIn('private/path', str(request))
        self.assertFalse(self.exit.closing())
        self.assertEqual(self.exit.pending(), request)
        return request['ticket']

    def test_idle_close_reserves_exit(self):
        self.assertTrue(self.exit.closing())
        self.assertIsNone(self.exit.pending())
        with self.assertRaises(UserError):
            self.jobs.start('delete', lambda j: True)

    def test_job_results_are_released_only_after_delivery(self):
        job = self.start('checkup')
        self.assertFalse(self.jobs.received(job.id))
        self.assertTrue(self.jobs.stop())
        snapshot = self.jobs.status(job.id)
        self.assertEqual(snapshot['result'], {'result': 12})
        self.assertTrue(self.jobs.received(job.id))
        self.assertEqual(snapshot['result'], {'result': 12})
        self.assertIsNone(self.jobs.status(job.id)['result'])
        self.assertEqual(self.jobs.status(job.id)['status'], 'done')
        self.assertFalse(job.progress)
        job.finished -= self.jobs.KEEP_SECONDS + 1
        self.assertFalse(self.jobs.running())
        self.assertEqual(self.jobs.status(job.id)['status'], 'missing')

    def test_stay_and_tray_then_stop_after_recording_progress(self):
        job = self.start()
        ticket = self.prompt()
        self.assertEqual(self.exit.pending()['jobs'], [{'kind': job.kind, 'id': job.id, 'done': 12}])
        with self.assertRaises(UserError):
            self.exit.reply('unknown', 'stop')
        with self.assertRaises(UserError):
            self.exit.reply(ticket, 'force')
        self.assertEqual(self.exit.reply(ticket, 'stay'), {'state': 'open'})
        with self.assertRaises(UserError):
            self.exit.reply(ticket, 'stop')
        self.assertEqual(self.exit.reply(self.prompt(), 'tray')['state'], 'tray')
        self.assertFalse(job.cancel.is_set())
        self.assertEqual(self.exit.reply(self.prompt(), 'stop')['state'], 'closing')
        self.assertTrue(job.cancel.is_set())
        self.assertEqual(job.result, {'result': 12})
        self.assertEqual(self.calls, ['tray', 'close'])

    def test_expire_after_finish_and_never_stop_an_unseen_job(self):
        job = self.start('checkup', stage='ai')
        ticket = self.prompt()
        self.assertTrue(self.exit.pending()['jobs'][0]['reviewing'])
        self.assertTrue(self.jobs.stop())
        self.assertEqual(job.status, 'done')
        self.assertFalse(self.exit.closing())
        self.assertIsNone(self.exit.pending())
        with self.assertRaises(UserError):
            self.exit.reply(ticket, 'stop')
        self.start('checkup', stage='space')
        ticket = self.prompt()
        self.assertNotIn('reviewing', self.exit.pending()['jobs'][0])
        other = self.start('ai_ask')
        with self.assertRaises(UserError):
            self.exit.reply(ticket, 'stop')
        self.assertFalse(other.cancel.is_set())
        self.assertFalse(self.calls)

    def test_timeout_keeps_window_and_allows_another_submission(self):
        blocked = threading.Event()
        self.addCleanup(blocked.set)
        job = self.start('delete', blocked)
        self.assertEqual(self.exit.reply(self.prompt(), 'stop', timeout=.01)['state'], 'waiting')
        self.assertTrue(job.cancel.is_set())
        self.assertFalse(self.calls)
        self.start('ai_ask')

    def test_close_during_synchronous_submission_cannot_block_the_ui(self):
        ready, release = threading.Event(), threading.Event()

        def submit():
            with self.jobs.submission():
                ready.set()
                release.wait(3)
        worker = threading.Thread(target=submit)
        worker.start()
        try:
            self.assertTrue(ready.wait(2))
            ticket = self.prompt()
            self.assertFalse(self.exit.pending()['jobs'])
            with self.assertRaises(UserError):
                self.exit.reply(ticket, 'stop')
        finally:
            release.set()
            worker.join()
        self.assertTrue(self.exit.closing())

    def test_tray_failure_preserves_window_and_login_task(self):
        job = self.start('chatgpt_login')
        ticket = self.prompt()
        self.tray = False
        with self.assertRaises(UserError):
            self.exit.reply(ticket, 'tray')
        self.assertFalse(job.cancel.is_set())
        self.assertFalse(self.calls)
        self.assertFalse(self.exit.closing())
        self.assertFalse(self.exit.pending()['tray'])
        with self.assertRaises(UserError):
            WindowControls(provider=object).perform('tray')
        self.assertIn('等待浏览器授权', caption('盘序', self.jobs.running()))
        self.assertNotIn('private/path', caption('盘序', self.jobs.running()))
        self.assertIn('点击打开', caption('盘序', []))
