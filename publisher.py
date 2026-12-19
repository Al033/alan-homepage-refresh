"""Official X timeline reader and conditional publisher for Alan's homepage."""

import json
import math
import re
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlencode

HOST = 'alanboulhimez.com'
FEED = '/api/home-feed'
AUTHOR = '1643621101694582791'
PREFIX = 'https://x.com/AlanBoulhimez/status/'
# Stop before the grant expires. Never purchase credits or use paid funds.
STOP = datetime(2027, 9, 26, tzinfo=timezone.utc)


class PublishError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise PublishError(message)


def x_get(path, token):
    require(token and token.isascii() and not re.search(r'\s', token), 'Invalid X secret.')
    conn = HTTPSConnection('api.x.com', timeout=18)
    source = 'credit check' if path == '/2/usage/credits' else 'user timeline'
    try:
        conn.request('GET', path, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
        response = conn.getresponse()
        require(response.status == 200, f'X {source} returned HTTP {response.status}.')
        payload = json.loads(response.read(256_000))
        require(isinstance(payload, dict) and not payload.get('errors') and not payload.get('error'),
                f'X {source} returned an incomplete response.')
        return payload
    except (HTTPException, OSError, ValueError):
        raise PublishError(f'X {source} unavailable.') from None
    finally:
        conn.close()


def created(post_id):
    return datetime.fromtimestamp(((post_id >> 22) + 1288834974657) / 1000, timezone.utc)


SHORTLINK = re.compile(r'(?:^|\s+)https://t\.co/[A-Za-z0-9]+$')


def visible_text(row, text):
    """Keep links in the author's text, omit X's redundant media link."""
    match = SHORTLINK.search(text)
    if not match:
        return text
    media = row.get('attachments') or {}
    links = (row.get('entities') or {}).get('urls', [])
    if not isinstance(media, dict) or not isinstance(links, list):
        return text
    url = match[0].strip()
    link = next((l for l in links if isinstance(l, dict) and l.get('url') == url), {})
    target = link.get('expanded_url') or ''
    if (link.get('media_key') or
            re.fullmatch(r'https://(?:twitter|x)\.com/[^/]+/status/' + row['id'] + r'/(photo|video)/[0-9]+', target)
            or (media.get('media_keys') and not target)):
        return text[:match.start()].rstrip() or 'View media on X'
    return text


def timeline(token, since, now):
    require(now < STOP, 'X free credit deadline reached.')
    balance = x_get('/2/usage/credits', token).get('data')
    require(isinstance(balance, dict), 'No X balance information.')
    free, paid, total = (balance.get(k) for k in ('free_balance', 'prepaid_balance', 'total_balance'))
    require(all(type(n) in (int, float) and math.isfinite(n) for n in (free, paid, total))
            and free >= 1 and paid == 0 and total == free,
            'Free-only X budget cannot be verified. Timeline skipped.')
    query = urlencode({'exclude': 'replies,retweets', 'max_results': 5, 'since_id': since,
                       'tweet.fields': 'author_id,created_at,referenced_tweets,in_reply_to_user_id,note_tweet,attachments,entities,display_text_range'})
    data = x_get(f'/2/users/{AUTHOR}/tweets?{query}', token)
    rows, meta = data.get('data', []), data.get('meta')
    require(not data.get('errors') and not data.get('error') and isinstance(rows, list) and len(rows) <= 5
            and isinstance(meta, dict) and type(meta.get('result_count')) is int
            and meta['result_count'] == len(rows) and (len(rows) >= 2 or not meta.get('next_token')),
            'Incomplete X response.')
    posts = {}
    for row in rows:
        require(isinstance(row, dict), 'Invalid X row.')
        ident, refs = row.get('id'), row.get('referenced_tweets', [])
        require(isinstance(ident, str) and re.fullmatch(r'[1-9][0-9]{0,18}', ident)
                and since < int(ident) < 2**63 and int(ident) not in posts
                and row.get('author_id') == AUTHOR and not row.get('in_reply_to_user_id')
                and isinstance(refs, list) and all(isinstance(r, dict) and r.get('type') == 'quoted' for r in refs),
                'Unexpected X author, ID or post type.')
        try:
            dt = datetime.fromisoformat(row['created_at'].replace('Z', '+00:00'))
            text = (row.get('note_tweet') or {}).get('text', row.get('text'))
            require(dt.tzinfo and abs((dt - created(int(ident))).total_seconds()) < 2 and dt <= now
                    and isinstance(text, str) and text.strip(), 'Invalid X date or post text.')
        except (KeyError, AttributeError, TypeError, ValueError):
            raise PublishError('Malformed post fields.') from None
        text = visible_text(row, text.strip())
        if len(text) > 2500:
            text = text[:2499].rstrip() + '…'
        posts[int(ident)] = {'url': PREFIX + ident, 'text': text, 'date': dt.astimezone(timezone.utc).date().isoformat()}
    ids = sorted(posts, reverse=True)
    if ids:
        require(meta.get('newest_id', str(ids[0])) == str(ids[0])
                and meta.get('oldest_id', str(ids[-1])) == str(ids[-1]), 'Inconsistent X metadata.')
    return [posts[key] for key in ids[:2]]


def post_id(post):
    url = post.get('url', '')
    require(isinstance(url, str) and url.startswith(PREFIX)
            and re.fullmatch(r'[1-9][0-9]{0,18}', url[len(PREFIX):])
            and isinstance(post.get('text'), str) and post['text'].strip(), 'Invalid saved X post.')
    return int(url[len(PREFIX):])


def check_snapshot(saved, etag):
    require(isinstance(etag, str) and re.fullmatch(r'"[a-zA-Z0-9_-]{1,100}"', etag)
            and etag != '"home-seed-v1"', 'A persisted feed with a strong ETag is required.')
    require(isinstance(saved.get('posts'), list) and 1 <= len(saved['posts']) <= 2
            and saved['edition']['url'].startswith('https://www.linkedin.com/pulse/'), 'Incomplete feed.')
    ids = [post_id(p) for p in saved['posts']]
    require(ids == sorted(set(ids), reverse=True), 'Unordered saved posts.')


def put(key, etag, merged):
    require(key and key.isascii() and not re.search(r'\s', key), 'Publishing secret unavailable.')
    body = json.dumps(merged, ensure_ascii=False, separators=(',', ':')).encode()
    require(len(body) <= 16384, 'Feed exceeds the website size limit.')
    conn = HTTPSConnection(HOST, timeout=20)
    try:
        conn.request('PUT', FEED, body=body, headers={
            'If-Match': etag, 'Content-Type': 'application/json', 'X-Homepage-Feed-Key': key,
        })
        return conn.getresponse().status
    except (OSError, HTTPException):
        # A response can be lost after the site persists the update. Read back once.
        return None
    except ValueError:
        raise PublishError('Invalid request configuration.') from None
    finally:
        conn.close()


def snapshot(get):
    status, saved, etag = get(FEED)
    require(status == 200, 'Cannot read back saved posts.')
    check_snapshot(saved, etag)
    return saved, etag


def publish(key, saved, etag, updates, get):
    for attempt in range(3):
        check_snapshot(saved, etag)
        old = post_id(saved['posts'][0])
        newer = {post_id(p): p for p in updates if post_id(p) > old}
        lead = saved['posts'][0]
        # Only change an existing lead to remove a verified X media suffix.
        # An older record can never replace a concurrent update.
        cleaned = next((p for p in updates if post_id(p) == old and p['date'] == lead['date']
                        and p['text'] != lead['text']
                        and p['text'] == SHORTLINK.sub('', lead['text']).rstrip()), None)
        if not newer and not cleaned:
            print('No change needed. No write performed.')
            return saved
        prior = [cleaned or lead] + saved['posts'][1:]
        require(key, 'Direct publishing needs HOMEPAGE_FEED_KEY.')
        merged = {'edition': saved['edition'], 'posts':
                  ([newer[i] for i in sorted(newer, reverse=True)] + prior)[:2]}
        code = put(key, etag, merged)
        require(code in (200, 412, None), f'Publishing returned HTTP {code}.')
        saved, etag = snapshot(get)
        if code == 412:
            continue
        require(saved == merged, 'Readback did not match the submitted feed.')
        print('Saved and read back both the X posts and unchanged newsletter.')
        return saved
    raise PublishError('Homepage changed during all three publish attempts.')


def verify_page(saved):
    conn = HTTPSConnection(HOST, timeout=18)
    try:
        conn.request('GET', '/', headers={'Accept': 'text/html', 'Cache-Control': 'no-cache'})
        response = conn.getresponse()
        require(response.status == 200, 'Public homepage is unavailable.')
        html = response.read(256_000).decode()
        section = html.partition('<!--home:posts-->')[2].partition('<!--/home:posts-->')[0]
        require('class="post-title" href="' + saved['posts'][0]['url'] + '"' in section
                and all('href="' + post['url'] + '"' in section for post in saved['posts'])
                and 'id="edition-link" href="' + saved['edition']['url'] + '"' in html,
                'Homepage HTML does not show the persisted links.')
        print('Verified public homepage, lead post and newsletter links.')
    except (OSError, ValueError, HTTPException):
        raise PublishError('Unable to verify public homepage.') from None
    finally:
        conn.close()
