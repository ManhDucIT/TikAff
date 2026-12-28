#!/usr/bin/env python3
"""TikAff: collect TikTok Shop product pages using a reusable browser session."""
import argparse
import asyncio
import hashlib
import io
import json
import logging
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from PIL import Image
from playwright.async_api import async_playwright
from native_chrome import ChromeAccessError, ChromeContext
from product_urls import clean_url, product_id

LOG = logging.getLogger('tikaff')


def slug(text):
    text = unicodedata.normalize('NFKD', text.replace('đ', 'd').replace('Đ', 'D'))
    text = text.encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '_', text).strip('_')[:100] or 'san_pham'


def fallback(url):
    try:
        return json.loads(parse_qs(urlsplit(url).query).get('og_info', ['{}'])[0])
    except (ValueError, TypeError):
        return {}


def write_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def verification_result(payload):
    """Keep error codes/messages only, excluding challenge and session data."""
    result = {}
    if not isinstance(payload, dict):
        return result
    for prefix, obj in (('', payload), ('data.', payload.get('data'))):
        if not isinstance(obj, dict):
            continue
        for key in ('code', 'error_code', 'status_code', 'message', 'msg', 'error_msg'):
            value = obj.get(key)
            if isinstance(value, (int, float, bool)):
                result[prefix + key] = value
            elif isinstance(value, str) and len(value) <= 160:
                value = re.sub(r'https?://\S+|\S+@\S+|[A-Za-z0-9_+/=-]{24,}', '[redacted]', value)
                result[prefix + key] = value
    return result


# Read only product sections. Avoid collecting every image on the page.
EXTRACT = r'''() => {
 const text = e => e ? e.innerText.trim() : '';
 const first = s => document.querySelector(s);
 const meta = n => first(`meta[property="${n}"],meta[name="${n}"]`)?.content || '';
 const desc = first('[data-e2e="product-description"], [data-testid="product-description"], [class*="product-description"], [class*="ProductDescription"], [id*="product-description"]') || first('[class*="descriptionImage"]')?.closest('[class*="sectionContent"]');
 const root = first('[data-e2e="product-detail"], [data-testid="product-detail"], main') || document.body;
 const excluded = e => !!e.closest('[class*="recommend"],[class*="Recommend"],[class*="review"],[class*="Review"],header,nav,footer');
 const images = [];
 for (const e of root.querySelectorAll('img')) {
   if (excluded(e) || /avatar|logo|icon/i.test(e.className + ' ' + e.alt)) continue;
   const kind = desc?.contains(e) ? 'description' : 'product';
   const scope = e.closest('[class*="gallery"],[class*="Gallery"],[class*="product-image"],[class*="ProductImage"],[data-e2e*="product-image"]');
   if (kind === 'product' && !scope && !e.classList.contains('cursor-zoom-in')) continue;
   if (Math.max(e.naturalWidth, e.naturalHeight) && Math.max(e.naturalWidth, e.naturalHeight) < 200) continue;
   const srcset = (e.getAttribute('srcset') || '').split(',').map(x=>x.trim().split(/\s+/)).filter(x=>x[0]).sort((a,b)=>parseFloat(b[1]||0)-parseFloat(a[1]||0));
   const url = srcset[0]?.[0] || e.currentSrc || e.getAttribute('data-src') || e.src;
   if (url) images.push({url: new URL(url, location.href).href, kind});
 }
 const products = [];
 const walk = o => { if (!o || typeof o !== 'object') return; if ([].concat(o['@type'] || []).includes('Product')) products.push(o); for(const v of Object.values(o)) { if(Array.isArray(v)) v.forEach(walk); else if(v && typeof v === 'object') walk(v); } };
 for (const s of document.querySelectorAll('script[type="application/ld+json"]')) { try {walk(JSON.parse(s.textContent));} catch {} }
 const p = products[0] || {};
 for (const v of [].concat(p.image || [])) {const u = typeof v === 'string' ? v : v.url; if(u) images.push({url:new URL(u,location.href).href,kind:'product'});}
 const offer = [].concat(p.offers || [])[0] || {};
 if(meta('og:image')) images.push({url:meta('og:image'),kind:'product'});
 return {page_product_id:p.productID || p.sku || '', canonical_url:meta('og:url'), title:p.name || text(first('h1')) || meta('og:title'), description:(text(desc).replace(/^(Product description|Mô tả sản phẩm)\s*/i,'').replace(/View more|View less/g,'').trim()) || p.description || '',
 price:offer.price || text(first('[data-e2e="product-price"],[data-testid="product-price"],span.Headline-Semibold')) || null,
 currency:offer.priceCurrency || meta('product:price:currency') || (text(first('span.Headline-Semibold')?.parentElement).includes('₫') ? 'VND' : null), shop_name:offer.seller?.name || text(first('[data-e2e="shop-name"],[data-testid="shop-name"]')) || Array.from(document.querySelectorAll('span')).map(e=>text(e)).find(t=>/^Sold by /i.test(t))?.replace(/^Sold by /i,'') || null,
 rating:p.aggregateRating?.ratingValue || text(first('[data-e2e="product-rating"]')) || null, sold_count:text(first('[data-e2e="product-sold"],[data-testid="product-sold"]')) || Array.from(document.querySelectorAll('span')).map(e=>text(e)).find(t=>/^[0-9.,KM]+ sold$/i.test(t)) || null,
 specifications:Object.fromEntries([].concat(p.additionalProperty || []).filter(x=>x.name).map(x=>[x.name,x.value])),
 images, has_product:!!(products.length || desc || first('[data-e2e="product-price"],[class*="ProductImage"],[class*="product-image"]'))};
}'''


class Browser:
    def __init__(self, pw, args):
        self.pw, self.args, self.context = pw, args, None
        self.headed = args.headed or args.login
        self.prompted = False
        self.cookies_loaded = False

    async def open(self):
        LOG.info('Mở %s với profile %s', self.args.channel, self.args.profile)
        self.context = await self.pw.chromium.launch_persistent_context(
            str(self.args.profile.resolve()), headless=not self.headed,
            locale='vi-VN', viewport={'width': 1440, 'height': 1000},
            channel=self.args.channel)
        self.args.profile.chmod(0o700)
        if getattr(self.args, 'diagnostics', False):
            self.context.on('requestfailed', self.request_failed)
            self.context.on('response', self.response_received)
        if self.args.cookies and not self.cookies_loaded:
            data = json.loads(self.args.cookies.read_text())
            await self.context.add_cookies(data if isinstance(data, list) else data['cookies'])
            self.cookies_loaded = True

    def diagnostic(self, event, request, **fields):
        # Do not record challenge answers, tokens, cookies, or response bodies.
        record = dict(time=datetime.now(timezone.utc).isoformat(), event=event,
                      host=urlsplit(request.url).hostname,
                      resource_type=request.resource_type, method=request.method, **fields)
        with Path('logs/network.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + '\n')

    def request_failed(self, request):
        failure = request.failure or ''
        code = re.search(r'net::ERR_[A-Z0-9_]+', failure)
        self.diagnostic('request_failed', request, error=code[0] if code else 'network_error')

    async def response_received(self, response):
        verification = bool(re.search(r'captcha|verify|challenge', urlsplit(response.url).path, re.I))
        if response.status >= 400 or verification:
            fields = {}
            host = urlsplit(response.url).hostname or ''
            trusted = any(host == domain or host.endswith('.' + domain)
                          for domain in ('tiktok.com', 'tiktokshop.com'))
            if verification and trusted and response.request.resource_type in ('xhr', 'fetch'):
                try:
                    payload = await asyncio.wait_for(response.json(), timeout=5)
                    fields['application_result'] = verification_result(payload)
                except Exception:
                    fields['application_result_unavailable'] = True
            self.diagnostic('response', response.request, status=response.status,
                            verification_endpoint=verification, **fields)

    async def manual(self, url, page=None):
        if self.prompted or not sys.stdin.isatty():
            return None
        self.prompted = True
        if not self.headed:
            await self.context.close()
            self.headed = True
            await self.open()
            page = None
        page = page or await self.context.new_page()
        if page.url == 'about:blank':
            await page.goto(url, wait_until='domcontentloaded', timeout=60000)
        print('Hãy đăng nhập / xác minh trong trình duyệt. Quay lại terminal và nhấn Enter để tiếp tục.')
        await asyncio.to_thread(input)
        return page


class ExistingChromeBrowser(Browser):
    async def open(self):
        self.headed = True
        if self.args.cookies:
            raise ChromeAccessError('--cookies chỉ dùng với --browser playwright. Chrome hiện tại tự giữ phiên đăng nhập của bạn.')
        self.context = await ChromeContext.connect()
        LOG.info('Kết nối Chrome chính đang chạy, PID %s. Dùng profile của cửa sổ Chrome trước cùng.', self.context.pid)
        if getattr(self.args, 'diagnostics', False):
            LOG.info('Chế độ Chrome hiện tại không ghi được request mạng bằng Playwright. Log mạng cũ không thuộc phiên này.')
        LOG.info('Chỉ đọc tab sản phẩm đã mở. Không mở tab mới hoặc điều hướng trang.')
        return None

    async def manual(self, url, page=None):
        # Read mode never opens login pages or starts another verification attempt.
        LOG.warning('Trang chưa sẵn sàng. Hãy xử lý đăng nhập/xác minh thủ công trước khi chạy lại.')
        return None


class UnusualActivityError(RuntimeError):
    pass


async def check_activity(page):
    if await page.evaluate('document.body.innerText.includes("Request blocked due to unusual activity")'):
        raise UnusualActivityError('unusual_activity')


async def collect(page):
    await page.wait_for_timeout(2000)
    images = {}
    previous, stable = None, 0
    start = time.monotonic()
    while time.monotonic() - start < 60:
        await check_activity(page)
        for label in ('Xem thêm', 'See more', 'Show more', 'View more'):
            button = page.get_by_text(label, exact=True)
            if await button.count() and await button.first.is_visible():
                try:
                    await button.first.click(timeout=1000)
                except Exception:
                    pass
        data = await page.evaluate(EXTRACT)
        for item in data['images']:
            images.setdefault(item['url'], item)
        state = (await page.evaluate('document.documentElement.scrollHeight'), len(images))
        stable = stable + 1 if state == previous else 0
        at_bottom = await page.evaluate('scrollY + innerHeight >= document.documentElement.scrollHeight - 10')
        if stable >= 3 and at_bottom:
            break
        previous = state
        await page.evaluate('window.scrollBy(0, Math.max(400, innerHeight * .8))')
        await page.wait_for_timeout(700)
    # Activate gallery thumbnails, including images hidden in a carousel.
    thumbs = page.locator('[class*="thumbnail"] img, [class*="Thumbnail"] img, [data-e2e*="thumbnail"]')
    for index in range(min(await thumbs.count(), 40)):
        await check_activity(page)
        try:
            await thumbs.nth(index).click(timeout=1000)
            await page.wait_for_timeout(200)
            for item in (await page.evaluate(EXTRACT))['images']:
                images.setdefault(item['url'], item)
        except Exception:
            pass
    await check_activity(page)
    data['collection_warnings'] = [] if stable >= 3 else ['Đã hết thời gian cuộn, nội dung có thể chưa đầy đủ']
    data['images'] = list(images.values())
    return data


async def challenge_visible(page):
    # Pause collection while the user completes the site's own verification.
    selectors = ('iframe[src*="captcha"], iframe[src*="verify"], '
                 '[id*="captcha"], [class*="captcha-verify"], '
                 '[role="dialog"]:has-text("Verify to continue")')
    for element in await page.locator(selectors).all():
        if await element.is_visible():
            return True
    if await page.get_by_text('Unable to verify. Please try again.', exact=True).first.is_visible():
        return True
    return False


async def download_images(items, directory, workers, context, referer, cached=None):
    semaphore, hashes = asyncio.Semaphore(workers), {}
    ua = await context.pages[-1].evaluate('navigator.userAgent')
    cookies = httpx.Cookies()
    for cookie in await context.cookies():
        cookies.set(cookie['name'], cookie['value'], domain=cookie['domain'], path=cookie['path'])
    async with httpx.AsyncClient(follow_redirects=True, timeout=30, cookies=cookies,
                                headers={'User-Agent': ua, 'Referer': referer}) as client:
        async def one(index, item):
            result = dict(item)
            previous = (cached or {}).get(item['url'])
            if previous and previous.get('path'):
                path = directory.parent / previous['path']
                if path.resolve().is_relative_to(directory.parent.resolve()) and path.is_file():
                    try:
                        with Image.open(path) as im:
                            im.verify()
                        return {**previous, **item, 'status': 'success', 'from_cache': True}
                    except Exception:
                        pass
            async with semaphore:
                for attempt in range(4):
                    try:
                        response = await client.get(item['url'])
                        response.raise_for_status()
                        content = response.content
                        with Image.open(io.BytesIO(content)) as im:
                            width, height = im.size
                            fmt = im.format.lower()
                            im.verify()
                        if max(width, height) < 200:
                            return {**result, 'status': 'filtered'}
                        digest = hashlib.sha256(content).hexdigest()
                        if digest in hashes:
                            return {**result, 'status': 'duplicate', 'path': hashes[digest]}
                        suffix = hashlib.sha256(item['url'].encode()).hexdigest()[:8]
                        name = f"{item['kind']}_{index:03d}_{suffix}.{dict(jpeg='jpg').get(fmt, fmt)}"
                        target = directory / name
                        temp = target.with_suffix(target.suffix + '.part')
                        temp.write_bytes(content)
                        temp.replace(target)
                        hashes[digest] = 'images/' + name
                        return {**result, 'status': 'success', 'path': hashes[digest], 'width': width, 'height': height}
                    except Exception as exc:
                        if attempt == 3:
                            return {**result, 'status': 'failed', 'error': type(exc).__name__}
                        await asyncio.sleep(2 ** attempt)
        return await asyncio.gather(*(one(i, item) for i, item in enumerate(items, 1)))


async def process(url, browser, args, seen):
    pid = product_id(url)
    if pid in seen:
        return 'skipped'
    if pid and not args.force:
        for path in args.output.glob(f'{pid}_*/metadata.json'):
            try:
                old = json.loads(path.read_text())
                records = old['product_images'] + old['description_images']
                if old['status'] == 'success' and records and all((path.parent / i['path']).is_file() for i in records if i.get('path')):
                    seen.add(pid)
                    return 'skipped'
            except (ValueError, KeyError):
                pass
    data, errors = {}, []
    resolved = clean_url(url)
    try:
        if isinstance(browser, ExistingChromeBrowser):
            page = await browser.context.existing_product(url)
            response = None
        else:
            page = await browser.context.new_page()
            response = await page.goto(url, wait_until='domcontentloaded', timeout=60000)
        if response and response.status >= 400:
            errors.append(f'HTTP {response.status}')
        resolved = clean_url(page.url)
        pid = product_id(page.url) or pid
        await page.wait_for_timeout(1500)
        await check_activity(page)
        if await challenge_visible(page):
            # Allow a transient verification/loading overlay to finish naturally.
            await page.wait_for_timeout(4000)
        if await challenge_visible(page):
            manual_page = await browser.manual(url, page)
            if manual_page:
                page = manual_page
            if await challenge_visible(page):
                raise RuntimeError('verification_incomplete')
        data = await collect(page)
        if not data['has_product']:
            manual_page = await browser.manual(url, page)
            if manual_page:
                page = manual_page
                data = await collect(page)
                resolved = clean_url(page.url)
                pid = product_id(page.url) or pid
        if not data.get('has_product'):
            errors.append('Không xác nhận được nội dung sản phẩm. Có thể trang bị chặn hoặc yêu cầu ứng dụng.')
    except UnusualActivityError:
        record_error(url, pid, ['unusual_activity'])
        raise
    except ChromeAccessError:
        raise
    except Exception as exc:
        errors.append(str(exc) if str(exc) in ('verification_incomplete', 'unusual_activity') else type(exc).__name__)
    candidate = str(data.pop('page_product_id', ''))
    canonical = data.pop('canonical_url', '')
    pid = pid or product_id(canonical) or (candidate if candidate.isdigit() else None)
    pid = pid or hashlib.sha256(clean_url(url).encode()).hexdigest()[:16]
    if pid in seen:
        return 'skipped'
    seen.add(pid)
    existing = next(iter(args.output.glob(f'{pid}_*/metadata.json')), None)
    if existing and not args.force:
        try:
            old = json.loads(existing.read_text())
            if old['status'] == 'success' and all((existing.parent / i['path']).is_file() for i in old['product_images'] + old['description_images'] if i.get('path')):
                return 'skipped'
        except (ValueError, KeyError):
            pass
    errors.extend(data.pop('collection_warnings', []))
    backup = fallback(url)
    title = data.get('title') or backup.get('title') or 'san_pham'
    directory = existing.parent if existing else args.output / f'{pid}_{slug(title)}'
    (directory / 'images').mkdir(parents=True, exist_ok=True)
    items = data.pop('images', [])
    if not items and backup.get('image'):
        items.append({'url': backup['image'], 'kind': 'product'})
    items = list({i['url']: i for i in items if urlsplit(i['url']).scheme in ('http', 'https')}.values())
    cached = {}
    if existing and not args.force:
        try:
            old = json.loads(existing.read_text())
            cached = {i['url']: i for i in old.get('product_images', []) + old.get('description_images', []) if i.get('status') in ('success', 'duplicate')}
        except (ValueError, KeyError):
            pass
    images = await download_images(items, directory / 'images', args.workers, browser.context, resolved, cached)
    errors.extend('Tải ảnh thất bại' for i in images if i['status'] == 'failed')
    image_description = any(i['kind'] == 'description' and i['status'] in ('success', 'duplicate') for i in images)
    if not data.get('description') and not image_description:
        errors.append('Không tìm thấy mô tả')
    data['description_format'] = 'text' if data.get('description') else ('images' if image_description else None)
    if not any(i['status'] == 'success' for i in images):
        errors.append('Không tải được ảnh sản phẩm')
    status = 'partial' if errors else 'success'
    if not data.get('has_product') and not images:
        status = 'failed'
    data.pop('has_product', None)
    metadata = dict(product_id=pid, title=title, url=resolved, source_url=clean_url(url),
                    price=None, currency=None, shop_name=None, rating=None, sold_count=None,
                    specifications={}, description='')
    metadata.update(data)
    metadata.update(title=title, status=status, errors=errors,
                    downloaded_at=datetime.now(timezone.utc).isoformat(),
                    product_images=[i for i in images if i['kind'] == 'product'],
                    description_images=[i for i in images if i['kind'] == 'description'])
    (directory / 'description.txt').write_text(metadata['description'] or ('Mô tả sản phẩm được cung cấp dưới dạng ảnh. Xem các file ảnh mô tả trong images/ và metadata.json.' if image_description else ''), encoding='utf-8')
    write_json(directory / 'metadata.json', metadata)
    if errors:
        record_error(url, pid, errors)
    LOG.info('%s %s — %s ảnh', pid, status, sum(i['status'] == 'success' for i in images))
    return status


def record_error(url, pid, errors):
    with Path('logs/errors.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(), url=clean_url(url), product_id=pid, errors=errors), ensure_ascii=False) + '\n')


def product_url(value):
    if not re.fullmatch(r'[0-9]{10,}', value):
        raise argparse.ArgumentTypeError('Product ID phải gồm ít nhất 10 chữ số ASCII.')
    return f'https://www.tiktok.com/view/product/{value}'


async def run(args):
    urls = [*(args.url or []), *(getattr(args, 'product', None) or [])]
    read_mode = getattr(args, 'browser', 'playwright') == 'current-chrome'
    file = args.file or (Path('products.txt') if not read_mode and not urls else None)
    if file is not None and file.exists():
        for raw in file.read_text(encoding='utf-8-sig').splitlines():
            line = raw.strip()
            if line and not line.startswith('#'):
                urls.append(product_url(line) if re.fullmatch(r'[0-9]{10,}', line) else line)
    elif file is not None and not file.exists() and not urls and not args.login:
        raise ValueError(f'Không tìm thấy {file}')
    urls = list(dict.fromkeys(urls))
    if args.login and not sys.stdin.isatty():
        raise ValueError('--login cần terminal tương tác')
    counts, seen = {}, set()
    async with async_playwright() as pw:
        browser_class = ExistingChromeBrowser if getattr(args, 'browser', 'playwright') == 'current-chrome' else Browser
        browser = browser_class(pw, args)
        try:
            await browser.open()
            if args.login:
                if read_mode:
                    raise ChromeAccessError('Chế độ đọc tab không mở trang đăng nhập. Hãy đăng nhập thủ công trong Chrome trước.')
                await browser.manual('https://www.tiktok.com/login')
            if read_mode and not urls and args.file is None:
                active = await browser.context.existing_product()
                urls = [active.url]
                await active.close()
            for index, url in enumerate(urls, 1):
                LOG.info('[%d/%d] %s', index, len(urls), clean_url(url))
                try:
                    p = urlsplit(url)
                    if p.scheme not in ('http', 'https') or not (p.hostname == 'tiktok.com' or (p.hostname or '').endswith('.tiktok.com')):
                        raise ValueError('URL phải là link HTTP(S) TikTok')
                    status = await process(url, browser, args, seen)
                except UnusualActivityError:
                    counts['failed'] = counts.get('failed', 0) + 1
                    counts['not_processed'] = len(urls) - index
                    LOG.error('TikTok báo unusual_activity. Dừng toàn bộ lô, còn %d link chưa xử lý. Giữ nguyên dữ liệu đã lưu.', len(urls) - index)
                    break
                except ChromeAccessError as exc:
                    status = 'failed'
                    record_error(url, product_id(url), [type(exc).__name__, str(exc)])
                    LOG.error('Link thất bại — %s', exc)
                except Exception as exc:
                    status = 'failed'
                    record_error(url, product_id(url), [type(exc).__name__])
                    LOG.error('Link thất bại (%s), tiếp tục', type(exc).__name__)
                counts[status] = counts.get(status, 0) + 1
                for page in list(browser.context.pages):
                    await page.close()
            LOG.info('Kết quả %s', counts)
        finally:
            if browser.context:
                await browser.context.close()
    return 1 if counts.get('failed') or counts.get('partial') else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', action='append')
    parser.add_argument('--product', action='append', type=product_url, metavar='ID',
                        help='Product ID TikTok Shop. Có thể truyền nhiều lần.')
    parser.add_argument('--file', type=Path, help='Danh sách URL hoặc Product ID, ví dụ products.txt')
    parser.add_argument('--output', type=Path, default=Path('output'))
    parser.add_argument('--profile', type=Path, default=Path('.browser-profile-chrome'),
                        help='Profile riêng để lưu phiên, mặc định .browser-profile-chrome')
    parser.add_argument('--cookies', type=Path)
    parser.add_argument('--workers', type=int, default=5)
    parser.add_argument('--browser', choices=['current-chrome', 'playwright'], default='current-chrome',
                        help='Mặc định chỉ đọc tab sản phẩm đã mở trong Chrome chính trên macOS')
    parser.add_argument('--channel', choices=['chrome', 'chromium'], default='chrome',
                        help='Trình duyệt, mặc định Google Chrome đã cài trên máy')
    for name in ('headed', 'login', 'force', 'diagnostics'):
        parser.add_argument('--' + name, action='store_true')
    args = parser.parse_args()
    if args.workers < 1:
        parser.error('--workers phải lớn hơn 0')
    Path('logs').mkdir(exist_ok=True)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s', handlers=[logging.StreamHandler(), logging.FileHandler('logs/run.log', encoding='utf-8')])
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except ChromeAccessError as exc:
        LOG.error('%s', exc)
        return 2
    except Exception as exc:
        LOG.error('Không khởi chạy được (%s). Kiểm tra dependencies và profile đang mở.', type(exc).__name__)
        return 2


if __name__ == '__main__':
    if sys.argv[1:2] == ['video']:
        from video_studio.cli import main as video_main
        sys.exit(video_main(sys.argv[2:]))
    sys.exit(main())
