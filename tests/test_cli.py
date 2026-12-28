import asyncio
import io
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from PIL import Image
from playwright.async_api import async_playwright
import main


def test_identity():
    assert main.product_id('https://www.tiktok.com/view/product/1735932616222541542?a=1') == '1735932616222541542'
    assert main.product_id('https://www.tiktok.com/shop/vn/pdp/ke-bep/1735932616222541542') == '1735932616222541542'
    assert main.slug('Kệ để gia vị / Đa năng') == 'ke_de_gia_vi_da_nang'
    assert main.clean_url('https://www.tiktok.com/a?token=secret#x') == 'https://www.tiktok.com/a'


def test_browser_and_download(tmp_path, monkeypatch):
    async def scenario():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel='chrome')
            context = await browser.new_context()
            page = await context.new_page()
            await page.route('**/img/*', lambda route: route.fulfill(status=404))
            await page.set_content('''<main><h1>Kệ bếp</h1>
            <div class="product-image"><img src="https://example.com/img/one"></div>
            <section class="product-description">Thông số sản phẩm<img src="https://example.com/img/two"></section>
            <section class="recommend"><img src="https://example.com/img/unrelated"></section>
            <script type="application/ld+json">{"@type":"Product","name":"Kệ bếp","offers":{"price":"125000","priceCurrency":"VND"}}</script></main>''')
            data = await page.evaluate(main.EXTRACT)
            assert data['title'] == 'Kệ bếp'
            assert data['price'] == '125000'
            assert len(data['images']) == 2
            assert data['images'][1]['kind'] == 'description'
            buf = io.BytesIO()
            Image.new('RGB', (600, 900)).save(buf, 'PNG')
            calls = {}
            async def get(client, url):
                calls[url] = calls.get(url, 0) + 1
                code = 503 if url.endswith('one') and calls[url] == 1 else 200
                return httpx.Response(code, content=buf.getvalue(), request=httpx.Request('GET', url))
            monkeypatch.setattr(httpx.AsyncClient, 'get', get)
            results = await main.download_images(data['images'], tmp_path, 2, context, 'https://example.com')
            assert calls['https://example.com/img/one'] == 2
            assert sorted(r['status'] for r in results) == ['duplicate', 'success']
            assert len(list(tmp_path.glob('*.png'))) == 1
            assert not list(tmp_path.glob('*.part'))
            await browser.close()
    asyncio.run(scenario())


def test_batch_continues_after_failure(tmp_path, monkeypatch):
    import argparse
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'logs').mkdir()
    class Context:
        pages = []
        async def close(self):
            pass
    async def browser_open(self):
        self.context = Context()
    called = []
    async def process(url, *args):
        called.append(url)
        if len(called) == 1:
            raise RuntimeError('test failure')
        return 'success'
    monkeypatch.setattr(main.Browser, 'open', browser_open)
    monkeypatch.setattr(main, 'process', process)
    args = argparse.Namespace(url=['https://www.tiktok.com/view/product/11111111111', 'https://www.tiktok.com/view/product/22222222222'], file=tmp_path/'absent.txt', login=False, headed=False)
    assert asyncio.run(main.run(args)) == 1
    assert len(called) == 2
    assert json.loads((tmp_path/'logs/errors.jsonl').read_text())['errors'] == ['RuntimeError']


def test_lazy_images_and_persistent_session(tmp_path):
    async def scenario():
        async with async_playwright() as pw:
            profile = tmp_path / 'profile'
            context = await pw.chromium.launch_persistent_context(str(profile), headless=True, channel='chrome')
            page = await context.new_page()
            await page.route('https://fixture.test/**', lambda route: route.fulfill(content_type='text/html', body='''<main><h1>Fixture</h1><div class="product-image"><img src="https://fixture.test/first.png"></div><div style="height:2000px"></div><section class="product-description">Description</section></main><script>addEventListener('scroll',()=>{if(scrollY>500&&!document.querySelector('#lazy')){const img=document.createElement('img');img.id='lazy';img.src='https://fixture.test/lazy.png';document.querySelector('.product-description').append(img);}});</script>'''))
            await page.goto('https://fixture.test/')
            await page.evaluate("localStorage.setItem('session-test','saved')")
            data = await main.collect(page)
            assert any(i['url'].endswith('lazy.png') and i['kind'] == 'description' for i in data['images'])
            assert data['collection_warnings'] == []
            await context.close()
            context = await pw.chromium.launch_persistent_context(str(profile), headless=True, channel='chrome')
            page = await context.new_page()
            await page.route('https://fixture.test/**', lambda route: route.fulfill(body='<html></html>'))
            await page.goto('https://fixture.test/')
            assert await page.evaluate("localStorage.getItem('session-test')") == 'saved'
            await context.close()
    asyncio.run(scenario())


def test_manual_keeps_existing_tab(monkeypatch):
    import argparse
    class Page:
        url = 'https://www.tiktok.com/view/product/1234567890123'
        async def goto(self, *args, **kwargs):
            raise AssertionError('Must preserve the current challenge document')
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr('builtins.input', lambda: '')
    args = argparse.Namespace(headed=True, login=False)
    browser = main.Browser(None, args)
    page = Page()
    assert asyncio.run(browser.manual(page.url, page)) is page
    assert asyncio.run(browser.manual(page.url, page)) is None


def test_diagnostics_redact_tokens(tmp_path, monkeypatch):
    import argparse
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'logs').mkdir()
    request = argparse.Namespace(url='https://verify.example/captcha/secret?token=private', resource_type='xhr', method='POST', failure='net::ERR_CONNECTION_RESET')
    browser = main.Browser(None, argparse.Namespace(headed=True, login=False))
    browser.request_failed(request)
    record = json.loads((tmp_path / 'logs/network.jsonl').read_text())
    assert record['host'] == 'verify.example'
    assert record['error'] == 'net::ERR_CONNECTION_RESET'
    assert 'secret' not in json.dumps(record)
    assert 'private' not in json.dumps(record)


def test_verification_result_keeps_only_error_information():
    payload = {'code': 500, 'message': 'Verification failed',
               'data': {'error_code': 12, 'message': 'Try again', 'token': 'private'},
               'challenge': {'answer': 'private'}, 'cookie': 'private'}
    assert main.verification_result(payload) == {
        'code': 500, 'message': 'Verification failed',
        'data.error_code': 12, 'data.message': 'Try again'}
    assert main.verification_result({'message': 'a' * 200}) == {}
    assert main.verification_result({'code': {'token': 'private'}}) == {}
    assert main.verification_result({'message': 'https://example.com/?token=private'}) == {'message': '[redacted]'}


def test_blocked_batch_stops_without_touching_later_links(tmp_path, monkeypatch):
    import argparse
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'logs').mkdir()
    class Context:
        pages = []
        async def close(self):
            pass
    async def browser_open(self):
        self.context = Context()
    called = []
    async def process(url, *args):
        called.append(url)
        if len(called) == 2:
            raise main.UnusualActivityError('unusual_activity')
        return 'success'
    monkeypatch.setattr(main.Browser, 'open', browser_open)
    monkeypatch.setattr(main, 'process', process)
    urls = [f'https://www.tiktok.com/view/product/{i}' for i in (11111111111, 22222222222, 33333333333)]
    args = argparse.Namespace(url=urls, file=None, login=False, headed=False)
    assert asyncio.run(main.run(args)) == 1
    assert called == urls[:2]


def test_complete_product_cache_never_touches_browser(tmp_path):
    import argparse
    directory = tmp_path / '1735932616222541542_ke_bep'
    (directory / 'images').mkdir(parents=True)
    (directory / 'images/one.png').write_bytes(b'existing')
    main.write_json(directory / 'metadata.json', dict(status='success', product_images=[dict(path='images/one.png')], description_images=[]))
    args = argparse.Namespace(output=tmp_path, force=False)
    assert asyncio.run(main.process('https://www.tiktok.com/view/product/1735932616222541542', None, args, set())) == 'skipped'


def test_cached_image_does_not_make_http_request(tmp_path, monkeypatch):
    class Page:
        async def evaluate(self, expression):
            return 'Chrome'
    class Context:
        pages = [Page()]
        async def cookies(self):
            return []
    async def get(*args, **kwargs):
        raise AssertionError('Cached image must not make a request')
    monkeypatch.setattr(httpx.AsyncClient, 'get', get)
    directory = tmp_path / 'images'
    directory.mkdir()
    Image.new('RGB', (600, 900)).save(directory / 'cached.png')
    item = dict(url='https://example.com/image.png', kind='product')
    cached = {item['url']: {**item, 'path': 'images/cached.png', 'status': 'success'}}
    results = asyncio.run(main.download_images([item], directory, 2, Context(), 'https://example.com', cached))
    assert results[0]['from_cache'] is True


def test_missing_product_tab_logs_actionable_reason(tmp_path, monkeypatch, caplog):
    import argparse
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'logs').mkdir()
    class Context:
        pages = []
        async def close(self):
            pass
    async def browser_open(self):
        self.context = Context()
    async def process(*args):
        raise main.ChromeAccessError('Không tìm thấy tab sản phẩm phù hợp')
    monkeypatch.setattr(main.Browser, 'open', browser_open)
    monkeypatch.setattr(main, 'process', process)
    args = argparse.Namespace(url=['https://www.tiktok.com/view/product/1735932616222541542'], file=None, login=False, headed=False)
    assert asyncio.run(main.run(args)) == 1
    assert 'Không tìm thấy tab sản phẩm phù hợp' in caplog.text
    record = json.loads((tmp_path / 'logs/errors.jsonl').read_text())
    assert record['errors'] == ['ChromeAccessError', 'Không tìm thấy tab sản phẩm phù hợp']


def test_download_by_product_id_and_id_list(tmp_path, monkeypatch):
    import argparse
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'logs').mkdir()

    class Context:
        pages = []

        async def close(self):
            pass

    async def browser_open(self):
        self.context = Context()

    received = []

    async def process(url, *args):
        received.append(url)
        return 'success'

    monkeypatch.setattr(main.Browser,'open',browser_open)
    monkeypatch.setattr(main,'process',process)
    file = tmp_path/'products.txt'
    file.write_text('# URL hoặc Product ID\n1735932616222541542\n'
                    'https://www.tiktok.com/view/product/1735932616222541543\n\n',encoding='utf-8')
    first = main.product_url('1735932616222541542')
    args = argparse.Namespace(product=[first], url=None, file=file, login=False, headed=False)
    assert asyncio.run(main.run(args)) == 0
    assert received == [first,'https://www.tiktok.com/view/product/1735932616222541543']
    received.clear()
    args.product, args.file = None, None
    assert asyncio.run(main.run(args)) == 0
    assert received == [first,'https://www.tiktok.com/view/product/1735932616222541543']
