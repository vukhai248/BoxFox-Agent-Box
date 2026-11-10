"""GitHub CLI operations with short-lived authentication capability caching."""
import json
import time

from . import PrError
from .git import command, executable


class Gh:
    def __init__(self):
        self.cached = {}

    async def capabilities(self, cwd):
        try:
            key = tuple(executable('gh'))
        except PrError:
            return {'ghAvailable': False, 'authenticated': False}
        cached = self.cached.get(key)
        if cached and time.monotonic() - cached[0] < 60:
            return dict(cached[1])
        version = await command('gh', ['--version'], cwd, timeout=15)
        available = version.returncode == 0
        auth = await command('gh', ['auth', 'status'], cwd, timeout=15) if available else None
        result = {'ghAvailable': available, 'authenticated': bool(auth and auth.returncode == 0)}
        self.cached[key] = (time.monotonic(), result)
        return dict(result)

    async def require(self, cwd):
        caps = await self.capabilities(cwd)
        if not caps['ghAvailable']:
            raise PrError('GH_MISSING', 'Install GitHub CLI (gh) to ship a pull request.', 409)
        if not caps['authenticated']:
            raise PrError('GH_NOT_AUTHENTICATED', 'Sign in with gh auth login, then try again.', 409)

    async def run(self, cwd, *args, check=True):
        result = await command('gh', args, cwd)
        if check and result.returncode:
            raise PrError('GH_FAILED', 'GitHub CLI operation failed. Check access and try again.', 502)
        return result

    async def view(self, cwd, ref, *, optional=False, fields='url,number'):
        result = await self.run(cwd, 'pr', 'view', str(ref), '--json', fields, check=not optional)
        if result.returncode:
            return None
        try:
            doc = json.loads(result.stdout)
            if not isinstance(doc, dict) or not isinstance(doc.get('number'), int) or not doc.get('url'):
                raise ValueError()
            return doc
        except (ValueError, TypeError):
            raise PrError('GH_FAILED', 'GitHub CLI returned invalid pull request data.', 502) from None
