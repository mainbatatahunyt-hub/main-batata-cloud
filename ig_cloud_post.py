"""Cloud poster for Main Batata Hoon (runs in GitHub Actions; stdlib only).
schedule.json: [{"slot": "YYYY-MM-DD HH:MM" (IST), "title", "video_url", "cover_url", "caption", "status": "scheduled|posted|failed", ...}]
Posts every entry whose slot has arrived (up to 6 h late), once. The video was approved by the owner before it was
added here (the Mac-side `slot_queue.py schedule` only adds approved videos). Tokens come from repository secrets; never printed.
Exit code 1 on any failure so GitHub e-mails the owner.
"""
import json, os, re, subprocess, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
TOK, IGID = os.environ.get('IG_ACCESS_TOKEN', '').strip(), os.environ.get('IG_USER_ID', '').strip()
FB_PAGE, FB_TOK = os.environ.get('FB_PAGE_ID', '').strip(), os.environ.get('FB_PAGE_TOKEN', '').strip()   # optional: Facebook Page cross-post
FB = 'https://graph.facebook.com/v26.0'
STAGED = {}   # (release, asset) -> 3 h public URL, reused by the Facebook post
API = 'https://graph.facebook.com/v27.0' if TOK.startswith('EAA') else 'https://graph.instagram.com/v27.0'

def call(method, url, params):
    data = urllib.parse.urlencode(params).encode() if method == 'POST' else None
    if method == 'GET': url += '?' + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=120) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'Instagram API {e.code}: ' + re.sub(r'access_token=[^&\s"]+', 'access_token=<hidden>', e.read().decode()[:400]))

def user_id():
    if IGID: return IGID
    return call('GET', f'{API}/me', {'fields': 'user_id', 'access_token': TOK})['user_id']


def stage(e, key, asset=None):
    """the video/cover/slide lives as a PRIVATE release asset in this repo until post time; now put it on a 3-hour public
    host (uguu.se, auto-deletes) so Instagram can fetch it. Falls back to the old direct URL if one is stored."""
    asset = asset or e.get(key + '_asset')
    if not asset: return e.get(key + '_url')
    if (e.get('release'), asset) in STAGED: return STAGED[(e.get('release'), asset)]
    repo = os.environ.get('GITHUB_REPOSITORY') or os.environ.get('GH_REPO') or 'mainbatatahunyt-hub/main-batata-cloud'
    if e.get('release'):    # the repo is public (owner, 2026-12-03): Instagram fetches the release file straight from GitHub
        url = f"https://github.com/{repo}/releases/download/{e['release']}/{asset}"
        head = subprocess.run(['curl', '-4', '-sSIL', '-m', '60', url], capture_output=True, text=True).stdout
        if re.search(r'^HTTP/\S+ 200', head, re.M): STAGED[(e.get('release'), asset)] = url; print(f'using GitHub link for {asset}'); return url
    f = fetch(e, asset); errs = []
    if FB_PAGE and FB_TOK and asset.lower().endswith(('.jpg', '.jpeg', '.png')):   # 2026-12-03: uguu offline, litterbox 403
        try:
            out = subprocess.run(['curl', '-4', '-sS', '-m', '120', '-F', f'source=@{f}', '-F', 'published=false', '-F', f'access_token={FB_TOK}', f'{FB}/{FB_PAGE}/photos'], capture_output=True, text=True).stdout
            pid = json.loads(out)['id']; imgs = fb('GET', pid, {'fields': 'images', 'access_token': FB_TOK})['images']
            url = max(imgs, key=lambda i: i.get('width', 0))['source']; STAGED[(e.get('release'), asset)] = url; print('staged image on the Facebook Page (unpublished)'); return url
        except Exception as x: errs.append(f'fbphoto: {str(x)[:140]}')
    # 3-hour host first (uguu.se); if it refuses the runner (seen 2026-12-02), a 1-hour litterbox link as backup
    hosts = [('uguu', ['curl', '-4', '-sS', '-m', '300', '-F', f'files[]=@{f}', 'https://uguu.se/upload'], lambda o: json.loads(o)['files'][0]['url']),
             ('litterbox', ['curl', '-4', '-sS', '-m', '300', '-F', 'reqtype=fileupload', '-F', 'time=1h', '-F', f'fileToUpload=@{f}', 'https://litterbox.catbox.moe/resources/internals/api.php'],
              lambda o: o.strip() if o.strip().startswith('https://') else (_ for _ in ()).throw(ValueError(o.strip()[:120])))]
    for name, cmd, parse in hosts:
        try:
            url = parse(subprocess.run(cmd, capture_output=True, text=True, timeout=600).stdout)
            head = subprocess.run(['curl', '-4', '-sSIL', url], capture_output=True, text=True, timeout=60).stdout
            if not re.search(r'^HTTP/\S+ 200', head, re.M): raise RuntimeError(f'not reachable: {url}')
            STAGED[(e.get('release'), asset)] = url; print(f'staged on {name}'); return url
        except Exception as x: errs.append(f'{name}: {str(x)[:140]}')
    raise RuntimeError('could not stage the file: ' + ' | '.join(errs))

def wait_ready(cid, limit=30):
    for _ in range(limit):
        time.sleep(15 if limit > 10 else 5); st = call('GET', f'{API}/{cid}', {'fields': 'status_code', 'access_token': TOK}).get('status_code')
        if st == 'FINISHED': return
        if st in ('ERROR', 'EXPIRED'): raise RuntimeError(f'Instagram could not process the media ({st})')
    raise RuntimeError('Instagram still processing')

def post_carousel(e):
    """Instagram carousel: one image container per slide, then a CAROUSEL container, then publish"""
    ig = user_id(); kids = []
    for a in e['slide_assets']:
        kids.append(call('POST', f'{API}/{ig}/media', {'image_url': stage(e, 'slide', a), 'is_carousel_item': 'true', 'access_token': TOK})['id'])
    for k in kids: wait_ready(k, 8)
    cid = call('POST', f'{API}/{ig}/media', {'media_type': 'CAROUSEL', 'children': ','.join(kids), 'caption': e['caption'][:2200], 'access_token': TOK})['id']
    wait_ready(cid, 8)
    mid = call('POST', f'{API}/{ig}/media_publish', {'creation_id': cid, 'access_token': TOK})['id']; e['ig_media_id'] = mid
    return call('GET', f'{API}/{mid}', {'fields': 'permalink', 'access_token': TOK}).get('permalink')

def fetch(e, asset):
    os.makedirs('/tmp/stage', exist_ok=True)
    subprocess.run(['gh', 'release', 'download', e['release'], '-p', asset, '-D', '/tmp/stage', '--clobber'], check=True)
    return f'/tmp/stage/{asset}'

def resumable(ig, e, p):
    """upload the video bytes straight to Instagram (no public host needed): container with upload_type=resumable, then
    POST the file to the returned rupload URI"""
    f = fetch(e, e['video_asset']); size = os.path.getsize(f)
    q = {k: v for k, v in p.items() if k != 'video_url'}; q['upload_type'] = 'resumable'
    r = call('POST', f'{API}/{ig}/media', q); uri = r.get('uri') or f"https://rupload.facebook.com/ig-api-upload/v21.0/{r['id']}"
    res = subprocess.run(['curl', '-4', '-sS', '-m', '900', '-X', 'POST', uri, '-H', f'Authorization: OAuth {TOK}', '-H', 'offset: 0', '-H', f'file_size: {size}', '--data-binary', f'@{f}'], capture_output=True, text=True)
    try: out = json.loads(res.stdout)
    except Exception: raise RuntimeError('resumable upload: ' + (res.stdout or res.stderr)[:300])
    if not out.get('success'): raise RuntimeError(f'resumable upload: {str(out)[:300]}')
    print('video uploaded straight to Instagram (resumable)'); return r['id']

def post(e):
    if e.get('kind') == 'carousel': return post_carousel(e)
    ig = user_id(); p = {'media_type': 'REELS', 'caption': e['caption'][:2200], 'share_to_feed': 'true', 'access_token': TOK}
    try: cov = stage(e, 'cover')
    except Exception as x: cov = None; print(f'cover not staged ({str(x)[:120]}); using the hook frame'); p['thumb_offset'] = '1200'
    if cov: p['cover_url'] = cov
    try: p['video_url'] = stage(e, 'video'); cid = call('POST', f'{API}/{ig}/media', p)['id']     # public GitHub link
    except Exception as x:
        print(f'hosted link failed ({str(x)[:160]}); uploading straight to Instagram'); p.pop('video_url', None); cid = resumable(ig, e, p)
    for _ in range(30):
        time.sleep(15); st = call('GET', f'{API}/{cid}', {'fields': 'status_code', 'access_token': TOK}).get('status_code')
        if st == 'FINISHED': break
        if st in ('ERROR', 'EXPIRED'): raise RuntimeError(f'Instagram could not process the video ({st})')
    else: raise RuntimeError('Instagram still processing after 7.5 minutes')
    mid = call('POST', f'{API}/{ig}/media_publish', {'creation_id': cid, 'access_token': TOK})['id']; e['ig_media_id'] = mid
    return call('GET', f'{API}/{mid}', {'fields': 'permalink', 'access_token': TOK}).get('permalink')

# Comment keyword → DM (owner, 2026-12-02: "post them and set up all"): right after a post goes live, our account adds the
# keyword comment; the owner pins it in the app (the API can't pin). The Mac's dm_keyword.py answers the keyword with a DM.
# An entry can set "first_comment": "<text>" or null to override.
KW_PILOT = "Pehli flight ki poori checklist chahiye?\n\nComment mein PILOT likhiye, hum aapko DM mein bhej denge."
KW_TRAIN = "Train safar ki zaroori checklist chahiye?\n\nComment mein TRAIN likhiye, hum aapko DM mein bhej denge."
def first_comment(e):
    if 'first_comment' in e: return e['first_comment']
    if '-gu-' in (e.get('folder') or ''): return None
    TR = ('train', 'railway', 'loco', 'tatkal', 'irctc', 'vande bharat', 'rajdhani', 'patri', 'e-ticket', '🚆')
    PL = ('plane', 'flight', 'airport', 'runway', 'turbulence', 'black box', 'aviation', 'cockpit', 'aeroplane', 'jet', '✈')
    head = ' '.join([e.get('title') or '', e.get('folder') or '']).lower()     # title + folder decide first ("loco pilot" is a train)
    if any(w in head for w in TR): return KW_TRAIN
    if any(w in head for w in PL) or 'pilot' in head: return KW_PILOT
    body = (e.get('caption') or '')[:300].lower(); nt = sum(body.count(w) for w in TR); np_ = sum(body.count(w) for w in PL)
    return KW_TRAIN if nt > np_ and nt else KW_PILOT if np_ else None

def add_first_comment(e):
    fc = first_comment(e)
    if not fc or not e.get('ig_media_id'): return ''
    try: e['first_comment_id'] = call('POST', f"{API}/{e['ig_media_id']}/comments", {'message': fc, 'access_token': TOK})['id']; return '\n- 💬 Keyword comment added. **Pin it**: open the post → comments → long-press our comment → 📌'
    except Exception as x: e['first_comment_error'] = str(x)[:200]; return f"\n- ⚠️ Keyword comment failed: {e['first_comment_error']}"

def fb(method, path, params, headers=None, url=None):
    data = urllib.parse.urlencode(params).encode() if method == 'POST' else None
    u = url or (f'{FB}/{path}' + ('?' + urllib.parse.urlencode(params) if method == 'GET' else ''))
    try:
        with urllib.request.urlopen(urllib.request.Request(u, data=data if not url else b'', method=method, headers=headers or {}), timeout=180) as r: return json.loads(r.read())
    except urllib.error.HTTPError as x:
        raise RuntimeError(f'Facebook API {x.code}: ' + re.sub(r'access_token=[^&\s"]+', 'access_token=<hidden>', x.read().decode()[:400]))

def post_facebook(e):
    """same video/carousel on the Facebook Page: a Reel (video_reels, hosted file_url) or a multi-photo post"""
    if e.get('kind') == 'carousel':
        ids = [fb('POST', f'{FB_PAGE}/photos', {'url': stage(e, 'slide', a), 'published': 'false', 'access_token': FB_TOK})['id'] for a in e['slide_assets']]
        p = {'message': e['caption'][:5000], 'access_token': FB_TOK}
        for i, x in enumerate(ids): p[f'attached_media[{i}]'] = json.dumps({'media_fbid': x})
        return 'https://www.facebook.com/' + fb('POST', f'{FB_PAGE}/feed', p)['id']
    st = fb('POST', f'{FB_PAGE}/video_reels', {'upload_phase': 'start', 'access_token': FB_TOK}); vid = st['video_id']
    up = st.get('upload_url') or f'https://rupload.facebook.com/video-upload/v26.0/{vid}'
    try: fb('POST', None, {}, headers={'Authorization': f'OAuth {FB_TOK}', 'file_url': stage(e, 'video')}, url=up)
    except Exception:
        f = fetch(e, e['video_asset'])
        res = subprocess.run(['curl', '-4', '-sS', '-m', '900', '-X', 'POST', up, '-H', f'Authorization: OAuth {FB_TOK}', '-H', 'offset: 0', '-H', f'file_size: {os.path.getsize(f)}', '--data-binary', f'@{f}'], capture_output=True, text=True)
        if '"success":true' not in res.stdout.replace(' ', ''): raise RuntimeError('facebook upload: ' + (res.stdout or res.stderr)[:200])
    fb('POST', f'{FB_PAGE}/video_reels', {'upload_phase': 'finish', 'video_id': vid, 'video_state': 'PUBLISHED', 'description': e['caption'][:5000], 'access_token': FB_TOK})
    return f'https://www.facebook.com/reel/{vid}'

def notify(body):
    """owner's update e-mail: a comment on the open issue labelled "updates" (the owner opened it, so GitHub e-mails
    every new comment to the owner). Best effort: a notification problem never fails the run."""
    try:
        n = subprocess.run(['gh', 'issue', 'list', '--label', 'updates', '--state', 'open', '--json', 'number', '-q', '.[0].number'], capture_output=True, text=True, timeout=60).stdout.strip()
        if not n: print('no open "updates" issue: update not sent'); return
        r = subprocess.run(['gh', 'issue', 'comment', n, '--body', body], capture_output=True, text=True, timeout=60)
        print('update sent' if r.returncode == 0 else f'update not sent: {r.stderr[-200:]}')
    except Exception as x: print(f'update not sent: {x}')

def next_up(S):
    nxt = next((x for x in sorted(S, key=lambda x: x['slot']) if x.get('status') == 'scheduled'), None)
    return f"\n\nNext: **{nxt['slot']} IST** · {nxt.get('title', '')}" if nxt else '\n\n⚠️ Nothing else is scheduled. Approve more videos on the Mac.'

def main():
    if not TOK: print('IG_ACCESS_TOKEN secret is missing'); notify('❌ **Instagram token missing** in the cloud poster. Nothing can post until it is set again.'); return 1
    if os.environ.get('CHECK_ONLY') == '1':   # connection test: reads the account name, posts nothing
        ig = user_id(); u = call('GET', f'{API}/{ig}', {'fields': 'username', 'access_token': TOK}).get('username'); print(f'Instagram OK from the cloud: @{u} (nothing posted)')
        nxt = next((x for x in json.load(open('schedule.json')) if x.get('status') == 'scheduled' and x.get('cover_asset')), None)
        if nxt:
            try: print(f"staging test ({nxt['slot']} cover): {stage(nxt, 'cover')} reachable, nothing posted")
            except Exception as x: print(f"staging test FAILED ({str(x)[:200]}); reels will upload straight to Instagram, carousels need the Mac")
        fbline = ''
        if FB_PAGE and FB_TOK:
            n = fb('GET', FB_PAGE, {'fields': 'name', 'access_token': FB_TOK}).get('name'); print(f'Facebook OK from the cloud: Page "{n}" (nothing posted)'); fbline = f' Facebook Page "{n}" is connected too.'
        else: print('Facebook: not connected yet (no FB_PAGE_ID / FB_PAGE_TOKEN secrets)')
        if os.environ.get('NOTIFY_TEST') == '1': notify(f'✅ **Test update.** The cloud poster is connected to Instagram @{u}.{fbline} Nothing was posted.' + next_up(json.load(open('schedule.json'))))
        return 0
    S = json.load(open('schedule.json')); now = datetime.now(IST); bad = 0; did = 0; msgs = []
    for e in S:
        if e.get('status') != 'scheduled': continue
        when = datetime.strptime(e['slot'], '%Y-%m-%d %H:%M').replace(tzinfo=IST)
        if when > now: continue
        yt = f"\n- YouTube: {e['yt']}" if e.get('yt') else ''
        if e.get('kind') == 'carousel' and e.get('after_slot'):
            v = next((x for x in S if x['slot'] == e['after_slot']), None)
            if not v or v.get('status') != 'posted':
                e['status'] = 'held'; e['note'] = f"video {e['after_slot']} is not posted yet"; bad += 1
                msgs.append(f"⏸️ **Carousel held: {e['slot']} IST** · {e.get('title', '')}\nThe video it recaps ({e['after_slot']}) is not posted, so the carousel would point to a missing video. Post it from the Mac when ready."); continue
        if now - when > timedelta(hours=6):
            e['status'] = 'missed'; e['note'] = f'not posted: runner was {now - when} late'; bad += 1
            msgs.append(f"⚠️ **Missed on Instagram: {e['slot']} IST** · {e.get('title', '')}\nGitHub's timer ran too late. On the Mac: `python3 slot_queue.py sync`, then post it with publish_ig.py.{yt}"); continue
        try:
            e['ig'] = post(e); e['status'] = 'posted'; e['posted_at'] = now.strftime('%Y-%m-%d %H:%M'); did += 1; print(f"posted {e['slot']} {e['title']}: {e['ig']}")
            fcl = add_first_comment(e)
            fbl = ''
            if FB_PAGE and FB_TOK:
                try: e['fb'] = post_facebook(e); fbl = f"\n- Facebook: {e['fb']}"; print(f"facebook {e['slot']}: {e['fb']}")
                except Exception as x: e['fb_error'] = str(x)[:300]; bad += 1; fbl = f"\n- ❌ Facebook failed: {e['fb_error']}"; print(f"FACEBOOK FAILED {e['slot']}: {x}")
            if e.get('release'): subprocess.run(['gh', 'release', 'delete', e['release'], '-y', '--cleanup-tag'], capture_output=True)   # private copy no longer needed
            msgs.append(f"✅ **Posted: {e['slot']} IST** · {e.get('title', '')}\n- Instagram: {e['ig']}{fcl}{fbl}{yt}\n\n" + ('Carousel is live. Pin the question as the first comment.' if e.get('kind') == 'carousel' else 'Reply to the first comments and pin the question from post.md.'))
        except Exception as x:
            e['status'] = 'failed'; e['error'] = str(x)[:400]; bad += 1; print(f"FAILED {e['slot']} {e['title']}: {x}")
            msgs.append(f"❌ **Instagram post failed: {e['slot']} IST** · {e.get('title', '')}\nError: {e['error']}{yt}")
    json.dump(S, open('schedule.json', 'w'), ensure_ascii=False, indent=1)
    if msgs: notify('\n\n---\n\n'.join(msgs) + next_up(S))
    if not did and not bad: print(f'nothing due at {now:%Y-%m-%d %H:%M} IST')
    return 1 if bad else 0

if __name__ == '__main__': sys.exit(main())
