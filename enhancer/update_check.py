"""Optional, metadata-only update notices for the public Windows release."""
import json
import re
import threading
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .package_info import build_info

REPOSITORY = 'SiriYu-2001/genshin-artifact-enhancer'
LATEST = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
DAY = 86400
LIMIT = 512 * 1024
VERSION = re.compile(
    r'[vV]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
    r'(-[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?'
)


def version_key(value):
    # Only compare a local build against a stable tag, never two pre-releases.
    if not isinstance(value, str) or len(value) > 96:
        return None
    match = VERSION.fullmatch(value)
    if not match:
        return None
    return (*map(int, match.groups()[:3]), match[4] is None)


def compare_versions(current, latest):
    installed, published = version_key(current), version_key(latest)
    if not published or not published[-1]:
        raise ValueError('GitHub 未返回可识别的正式版号。')
    if not installed:
        return 'unknown'
    if installed < published:
        return 'available'
    return 'current' if installed == published else 'ahead'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_release():
    # No parameters, cookies, credentials, local version or arbitrary URLs.
    req = Request(LATEST, headers={'Accept': 'application/vnd.github+json',
                                   'User-Agent': 'ArtifactWorkbench-UpdateCheck'})
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(req, timeout=6) as response:
        raw = response.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('GitHub 响应过大，请稍后再试。')
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('draft') is not False or data.get('prerelease') is not False:
        raise ValueError('未找到正式版。')
    tag = data.get('tag_name')
    key = version_key(tag)
    if not key or not key[-1]:
        raise ValueError('无法识别正式版号。')
    return tag


class UpdateCheck:
    """One server-side preference and cooldown per portable installation."""
    def __init__(self, root):
        self.root = root
        self.path = root/'runtime/ui/update-check.json'
        self.lock = threading.Lock()
        self.checking = False
        self.enabled = False
        self.last_attempt = self.checked = 0
        self.latest = None
        try:
            saved = json.loads(self.path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            return
        if not isinstance(saved, dict):
            return
        self.enabled = saved.get('enabled') is True
        for k in ('last_attempt', 'checked'):
            if type(saved.get(k)) is int and 0 <= saved[k] <= time.time():
                setattr(self, k, saved[k])
        tag = saved.get('latest')
        key = version_key(tag)
        if key and key[-1] and self.checked:
            self.latest = tag

    def _save(self):
        data = dict(enabled=self.enabled, last_attempt=self.last_attempt, checked=self.checked, latest=self.latest)
        tmp = self.path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(data), encoding='utf-8')
            tmp.replace(self.path)
        except OSError as exc:
            raise ValueError('无法保存更新设置，请检查工坊目录是否可写。') from exc

    def _state(self):
        current = build_info(self.root)['version']
        status = compare_versions(current, self.latest) if self.latest else 'unchecked'
        return dict(current=current, latest=self.latest, enabled=self.enabled, checked=self.checked,
                    last_attempt=self.last_attempt, status=status, checking=self.checking)

    def state(self):
        with self.lock:
            return self._state()

    def handle(self, data):
        if not isinstance(data, dict):
            raise ValueError('更新检查参数无效。')
        action = data.get('action')
        with self.lock:
            if action == 'settings' and set(data) == {'action','enabled'} and type(data['enabled']) is bool:
                old = self.enabled
                self.enabled = data['enabled']
                try:
                    self._save()
                except ValueError:
                    self.enabled = old
                    raise
                return self._state()
            if action not in ('check', 'startup') or set(data) != {'action'}:
                raise ValueError('更新检查参数无效。')
            now = int(time.time())
            if action == 'startup' and (not self.enabled or 0 <= now - self.last_attempt < DAY):
                return self._state()
            if self.checking:
                return self._state()
            self.last_attempt = now
            self.checking = True

        # A slow or unreachable GitHub must never hold the job or preference lock.
        failure = latest = None
        try:
            latest = fetch_release()
        except HTTPError as exc:
            failure = {403:'GitHub 暂时限制访问，请稍后再试。',429:'检查过于频繁，请稍后再试。',
                       404:'暂未找到公开的正式版。'}.get(exc.code,'无法读取 GitHub 正式版，请稍后再试。')
            exc.close()
        except (ValueError, RecursionError):
            failure = 'GitHub 未返回可识别的正式版信息。'
        except (OSError, HTTPException, RuntimeError):
            failure = '暂时无法连接 GitHub，离线功能仍可正常使用。'
        finally:
            with self.lock:
                self.checking = False
                if latest is not None:
                    self.latest = latest
                    self.checked = int(time.time())
                self._save()
                result = self._state()
        if failure:
            result['error'] = failure
        return result
