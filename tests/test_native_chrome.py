import asyncio
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_chrome


def test_selects_main_chrome_and_keeps_product_tabs(monkeypatch):
    calls = []
    async def fake_command(program, *args):
        calls.append((program, args))
        if program == '/bin/ps':
            return '355 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome\n999 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/tmp/tool\n'
        q = json.loads(args[-1])
        assert q['pid'] == 355
        if q['operation'] == 'active':
            return '[{"window":10,"tab":20,"url":"https://shop.tiktok.com/vn/pdp/1735932616222541542"}]'
        if q['operation'] == 'eval':
            return '{"title":"Kệ bếp"}'
        raise AssertionError('Must not close the user browser or tabs')
    monkeypatch.setattr(native_chrome, 'command', fake_command)
    monkeypatch.setattr(sys, 'platform', 'darwin')
    async def scenario():
        context = await native_chrome.ChromeContext.connect()
        page = await context.existing_product()
        assert await page.evaluate('() => ({title: "Kệ bếp"})') == {'title': 'Kệ bếp'}
        assert await context.cookies() == []
        await page.close()
        await context.close()
    asyncio.run(scenario())
    assert len(calls) == 3


def test_requires_running_main_chrome(monkeypatch):
    async def fake_command(*args):
        return '999 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/tmp/tool'
    monkeypatch.setattr(native_chrome, 'command', fake_command)
    monkeypatch.setattr(sys, 'platform', 'darwin')
    try:
        asyncio.run(native_chrome.ChromeContext.connect())
    except native_chrome.ChromeAccessError as exc:
        assert 'Chrome chính' in str(exc)
    else:
        raise AssertionError('Must not attach to a separate automation profile')


def test_read_mode_matches_existing_tab_without_opening_or_navigation():
    class Context(native_chrome.ChromeContext):
        async def call(self, operation, **kwargs):
            assert operation in ('product-tabs', 'active')
            return [dict(window=10, tab=20, url='https://shop.tiktok.com/vn/pdp/1735932616222541542')]
    async def scenario():
        context = Context(355)
        page = await context.existing_product('https://www.tiktok.com/view/product/1735932616222541542?share=1')
        assert page.ids == dict(window=10, tab=20)
        assert len(context.pages) == 1
        await page.close()
        assert not context.pages
        page = await context.existing_product()
        assert page.url.endswith('1735932616222541542')
        try:
            await context.existing_product('https://www.tiktok.com/view/product/1111111111111')
        except native_chrome.ChromeAccessError:
            pass
        else:
            raise AssertionError('Missing tab must not open a new page')
    asyncio.run(scenario())
