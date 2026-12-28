"""Count inference attempts, including transport fallbacks, across one review job."""
from __future__ import annotations

from . import fsops
from .ai_client import AIError, RequestLimit


def request_limit(value) -> int:
    try:
        return min(16, max(1, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 8


class ReviewBudget:
    """One client per job. Leave a turn for later categories when possible.

    Real clients call the guard before every inference POST. A scripted model
    has no transport, so a complete_json call represents one request.
    """
    def __init__(self, client, limit, cancel=None):
        self.client = client
        self.total = request_limit(limit)
        self.cancel = cancel
        self.attempts = 0
        self.failures = 0
        self.stopped = ''
        self.scope_end = self.total

    def __getattr__(self, key):
        return getattr(self.client, key)

    @classmethod
    def for_job(cls, client, limit, cancel):
        return client if isinstance(client, cls) else cls(client, limit, cancel)

    @property
    def exhausted(self):
        return bool(self.stopped) or self.attempts >= self.scope_end

    def allocate(self, later, cap=None):
        left = self.total - self.attempts
        allowance = min(left, max(1, left - later))
        if cap is not None:
            allowance = min(cap, allowance)
        self.scope_end = self.attempts + allowance
        return allowance

    def _claim(self):
        fsops.check_cancel(self.cancel)
        if self.stopped:
            raise RequestLimit(self.stopped)
        if self.attempts >= self.scope_end:
            raise RequestLimit('本轮分配的请求次数已用完，未继续发送或重试')
        self.attempts += 1

    def complete_json(self, system, user):
        transport = hasattr(self.client, 'before_inference')
        if transport:
            previous = self.client.before_inference
            self.client.before_inference = self._claim
        else:
            self._claim()
        try:
            result = self.client.complete_json(system, user)
            self.failures = 0
            return result
        except RequestLimit:
            raise
        except (AIError, ValueError) as exc:
            self.failures += 1
            if getattr(exc, 'status', None) in (401, 402, 403, 404, 429):
                self.stopped = '当前模型或额度不可用，本轮已停止发送。请在设置中测试连接。'
            elif self.failures >= 2:
                self.stopped = '连续两批未获得有效回答，本轮已停止发送。请在设置中试用示例复核。'
            raise
        finally:
            if transport:
                self.client.before_inference = previous
