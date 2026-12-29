import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

def share_url(text):
    for url in re.findall(r'https?://[^\s<>，。！？]+', text):
        url = url.rstrip('.,);]')
        p = urlsplit(url)
        if p.scheme == 'https' and p.hostname in {'v.douyin.com', 'www.douyin.com', 'douyin.com'} and not p.username and not p.password and p.port in (None, 443):
            return url
    raise ValueError('No supported Douyin HTTPS link found')

def extract(text, output=None):
    url = share_url(text)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(accept_downloads=True)
            media = []
            def capture(response):
                if response.headers.get('content-type', '').split(';')[0] == 'video/mp4' and response.ok:
                    media.append(response.url)
            page.on('response', capture)
            page.goto(url, wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(5000)
            if urlsplit(page.url).hostname not in {'www.douyin.com', 'douyin.com', 'v.douyin.com'}:
                raise ValueError('Unexpected redirect')
            result = {'page': page.url, 'title': page.title(), 'videos': list(dict.fromkeys(media))}
            if not media:
                raise RuntimeError('No public MP4 observed; page may require login or playback')
            if output:
                directory = Path(output)
                directory.mkdir(parents=True, exist_ok=True)
                response = page.request.get(media[0], timeout=60000)
                if response.status != 200 or not response.headers.get('content-type', '').startswith('video/mp4'):
                    raise RuntimeError('Complete MP4 download unavailable')
                path = directory / 'video.mp4'
                with path.open('xb') as f:
                    f.write(response.body())
                result['saved'] = str(path)
            return result
        finally:
            browser.close()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('share')
    parser.add_argument('--output')
    args = parser.parse_args()
    try:
        print(json.dumps(extract(args.share, args.output), ensure_ascii=False, indent=2))
    except Exception as e:
        parser.exit(1, f'{e}\n')

if __name__ == '__main__':
    main()
