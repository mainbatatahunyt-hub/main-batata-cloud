"""YouTube uploads from GitHub's cloud (moved from the Mac 2026-12-03 so the Mac can stay off).
yt-queue.json lists owner-approved videos (title, description, tags written on the Mac from post.md; the files are this
repo's release assets). Each is uploaded as private with publishAt = its slot, so YouTube itself publishes it on time
(if the slot already passed, it goes public now). YouTube allows ~10 uploads a day: on "exceeded" the run stops and the
next run (every 3 h) carries on. Secret YT_TOKEN_JSON (set by the owner with set-youtube-secret.command). Never prints tokens."""
import json, os, re, subprocess, sys, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
IST = timezone(timedelta(hours=5, minutes=30))

def access_token():
    t = json.loads(os.environ['YT_TOKEN_JSON'])
    q = urllib.parse.urlencode({'client_id': t['client_id'], 'client_secret': t['client_secret'], 'refresh_token': t['refresh_token'], 'grant_type': 'refresh_token'}).encode()
    return json.loads(urllib.request.urlopen(t.get('token_uri', 'https://oauth2.googleapis.com/token'), data=q, timeout=60).read())['access_token']

def fetch(rel, asset):
    os.makedirs('/tmp/yt', exist_ok=True)
    subprocess.run(['gh', 'release', 'download', rel, '-p', asset, '-D', '/tmp/yt', '--clobber'], check=True)
    return f'/tmp/yt/{asset}'

def upload(y, tok):
    when = datetime.strptime(y['slot'], '%Y-%m-%d %H:%M').replace(tzinfo=IST); status = {'selfDeclaredMadeForKids': False, 'embeddable': True, 'license': 'youtube'}
    if when > datetime.now(timezone.utc) + timedelta(minutes=20):
        status.update(privacyStatus='private', publishAt=when.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z'))
    else: status['privacyStatus'] = 'public'
    body = {'snippet': {'title': y['title'], 'description': y['description'], 'tags': y['tags'], 'categoryId': '27', 'defaultLanguage': 'hi', 'defaultAudioLanguage': 'hi'}, 'status': status}
    f = fetch(y['release'], y['video_asset']); size = os.path.getsize(f)
    req = urllib.request.Request('https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status&notifySubscribers=true',
                                 data=json.dumps(body).encode(), method='POST', headers={'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json; charset=UTF-8',
                                 'X-Upload-Content-Type': 'video/mp4', 'X-Upload-Content-Length': str(size)})
    try: loc = urllib.request.urlopen(req, timeout=120).headers['Location']
    except urllib.error.HTTPError as e: raise RuntimeError(e.read().decode()[:400])
    r = subprocess.run(['curl', '-sS', '-m', '1200', '-X', 'PUT', loc, '-H', f'Authorization: Bearer {tok}', '-H', 'Content-Type: video/mp4', '--data-binary', f'@{f}'], capture_output=True, text=True)
    try: vid = json.loads(r.stdout)['id']
    except Exception: raise RuntimeError((r.stdout or r.stderr)[:400])
    try:
        c = fetch(y['release'], y['cover_asset'])
        t = subprocess.run(['curl', '-sS', '-m', '120', '-X', 'POST', f'https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}', '-H', f'Authorization: Bearer {tok}', '-H', 'Content-Type: image/jpeg', '--data-binary', f'@{c}'], capture_output=True, text=True)
        y['thumbnail'] = 'set' if '"items"' in t.stdout else t.stdout[:120]
    except Exception as x: y['thumbnail'] = str(x)[:120]
    return f'https://youtube.com/shorts/{vid}'

def main():
    if not os.environ.get('YT_TOKEN_JSON'): print('YT_TOKEN_JSON secret not set yet: double-click set-youtube-secret.command on the Mac'); return 0
    Y = json.load(open('yt-queue.json')); todo = [y for y in Y if y.get('status') == 'pending']
    if not todo: print('nothing to upload'); return 0
    tok = access_token(); S = json.load(open('schedule.json')) if os.path.exists('schedule.json') else []; done = 0; bad = 0
    for y in sorted(todo, key=lambda y: y['slot']):
        try:
            y['yt'] = upload(y, tok); y['status'] = 'uploaded'; y['uploaded_at'] = datetime.now(IST).strftime('%Y-%m-%d %H:%M'); done += 1
            for e in S:
                if e['slot'] == y['slot'] and not e.get('yt'): e['yt'] = y['yt']
            print(f"YouTube ✓ {y['slot']} {y['yt']}")
        except Exception as x:
            msg = str(x)
            if 'exceeded' in msg.lower() or 'uploadLimitExceeded' in msg or 'quotaExceeded' in msg: print(f"YouTube daily limit reached at {y['slot']}; next run continues"); break
            y['last_error'] = msg[:300]; bad += 1; print(f"YouTube ✗ {y['slot']}: {msg[:200]}")
            if bad >= 2: break
    json.dump(Y, open('yt-queue.json', 'w'), ensure_ascii=False, indent=1)
    if S: json.dump(S, open('schedule.json', 'w'), ensure_ascii=False, indent=1)
    print(f'{done} uploaded'); return 1 if bad and not done else 0

if __name__ == '__main__': sys.exit(main())
