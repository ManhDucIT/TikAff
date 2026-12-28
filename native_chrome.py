"""macOS Apple Events adapter for tabs in the user's running Google Chrome."""
import asyncio
import json
import re
import sys
from product_urls import clean_url, product_id


class ChromeAccessError(RuntimeError):
    pass


async def command(program, *args):
    process = await asyncio.create_subprocess_exec(program, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(), 30)
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        raise ChromeAccessError('Chrome không phản hồi Apple Events trong 30 giây.')
    if process.returncode:
        message = err.decode(errors='replace')
        if 'JavaScript' in message or 'javascript' in message:
            raise ChromeAccessError('Trong Chrome, bật View > Developer > Allow JavaScript from Apple Events rồi chạy lại.')
        raise ChromeAccessError('Không điều khiển được Chrome. Kiểm tra System Settings > Privacy & Security > Automation và cho terminal/Codex điều khiển Google Chrome.')
    return out.decode().strip()


class ChromeContext:
    def __init__(self, pid):
        self.pid = pid
        self.pages = []

    @classmethod
    async def connect(cls):
        if sys.platform != 'darwin':
            raise ChromeAccessError('Chế độ Chrome hiện tại cần macOS. Dùng --browser playwright trên hệ điều hành khác.')
        processes = await command('/bin/ps', '-axo', 'pid=,command=')
        candidates = []
        for line in processes.splitlines():
            match = re.match(r'\s*(\d+)\s+(.+)', line)
            if match and match[2].startswith('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome') and '--user-data-dir' not in match[2]:
                candidates.append(int(match[1]))
        if len(candidates) != 1:
            raise ChromeAccessError('Hãy mở Chrome chính bằng biểu tượng ứng dụng trước khi chạy tool. Cần xác định duy nhất một tiến trình Chrome chính.')
        return cls(candidates[0])

    async def call(self, operation, **kwargs):
        # JSON arguments are passed directly to osascript, never through a shell.
        script = r'''function run(argv) {
            const q = JSON.parse(argv[0]);
            const app = Application(q.pid);
            if (q.operation === 'product-tabs' || q.operation === 'active') {
                if (!app.windows.length) throw Error('Open a Chrome window first');
                const w = app.windows[0];
                const active = w.activeTab();
                const tabs = q.operation === 'active' ? [active] : [active].concat(w.tabs().filter(t => t.id() !== active.id()));
                return JSON.stringify(tabs.map(t => ({window:w.id(), tab:t.id(), url:t.url()}))
                    .filter(t => /^https?:\/\/([a-z0-9-]+\.)*tiktok\.com\//i.test(t.url)));
            }
            const w = app.windows.byId(q.window);
            const t = w.tabs.byId(q.tab);
            if (q.operation === 'url') return JSON.stringify(t.url());
            if (q.operation === 'eval') return t.execute({javascript:q.script});
        }'''
        raw = await command('/usr/bin/osascript', '-l', 'JavaScript', '-e', script,
                            json.dumps(dict(pid=self.pid, operation=operation, **kwargs)))
        return json.loads(raw) if raw else None

    async def existing_product(self, url=None):
        tabs = await self.call('product-tabs' if url else 'active')
        wanted = product_id(url) if url else None
        for item in tabs:
            candidate = product_id(item['url'])
            if not candidate:
                continue
            if url and not (candidate == wanted if wanted else clean_url(item['url']) == clean_url(url)):
                continue
            page = ChromeTab(self, dict(window=item['window'], tab=item['tab']))
            page.url = item['url']
            self.pages.append(page)
            return page
        raise ChromeAccessError('Không tìm thấy tab sản phẩm phù hợp trong cửa sổ Chrome trước cùng. Hãy mở sản phẩm thủ công và chờ trang tải xong. Link rút gọn cần được mở thủ công trước, rồi dùng URL cuối cùng.')

    async def cookies(self):
        # Image downloads use public CDN URLs. Browser cookies stay in Chrome.
        return []

    async def close(self):
        # The user's Chrome and product tabs remain open.
        self.pages.clear()


class ChromeTab:
    def __init__(self, context, ids):
        self.context, self.ids = context, ids
        self.url = 'about:blank'

    async def evaluate(self, expression):
        code = expression.strip()
        if code.startswith('() =>'):
            code = '(' + code + ')()'
        value = await self.context.call('eval', **self.ids,
                                        script='JSON.stringify((' + code + ') ?? null)')
        return value

    async def wait_for_timeout(self, milliseconds):
        await asyncio.sleep(milliseconds / 1000)
        self.url = await self.context.call('url', **self.ids)

    def locator(self, selector):
        # Translate the one Playwright text pseudo selector used by challenge_visible.
        selector = selector.replace('[role="dialog"]:has-text("Verify to continue")', '[role="dialog"]')
        return ChromeLocator(self, 'Array.from(document.querySelectorAll(' + json.dumps(selector) + ')).filter(e => e.getAttribute("role") !== "dialog" || e.textContent.includes("Verify to continue"))')

    def get_by_text(self, text, exact=False):
        condition = f'e.textContent.trim() === {json.dumps(text)}' if exact else f'e.textContent.includes({json.dumps(text)})'
        return ChromeLocator(self, 'Array.from(document.querySelectorAll("body *")).filter(e => !e.children.length && (' + condition + '))')

    async def close(self):
        # Release ownership without closing the user's product tab.
        if self in self.context.pages:
            self.context.pages.remove(self)


class ChromeLocator:
    def __init__(self, page, expression):
        self.page, self.expression = page, expression

    @property
    def first(self):
        return self.nth(0)

    def nth(self, index):
        return ChromeLocator(self.page, '(' + self.expression + f').slice({index},{index+1})')

    async def count(self):
        return await self.page.evaluate('(' + self.expression + ').length')

    async def all(self):
        return [self.nth(i) for i in range(await self.count())]

    async def is_visible(self):
        return await self.page.evaluate('(() => {const e=(' + self.expression + ')[0];return !!e && !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length) && getComputedStyle(e).visibility !== "hidden";})()')

    async def click(self, **kwargs):
        await self.page.evaluate('(() => {const e=(' + self.expression + ')[0];if(e)e.click();})()')
