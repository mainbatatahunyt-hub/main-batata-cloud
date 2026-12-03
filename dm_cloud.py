"""Comment keyword → private DM, in GitHub's cloud (moved from the Mac 2026-12-03 so the Mac can stay off).
Someone comments the keyword (PILOT / TRAIN, short comment) on a recent post → ONE private DM with the free checklist
(official API, within 7 days) + a short public reply. Texts: dm-keywords.json (owner-approved). State: dm-state.json
(comment ids + a one-way hash of the username, never the name itself: this repo is public). Never prints tokens."""
import hashlib, json, os, re, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
TOK, IG = os.environ.get('IG_ACCESS_TOKEN', '').strip(), os.environ.get('IG_USER_ID', '').strip()
G = 'https://graph.facebook.com/v21.0'

def call(method, path, **q):
    q['access_token'] = TOK; url = f'{G}/{path}'; data = None
    if method == 'GET': url += '?' + urllib.parse.urlencode(q)
    else: data = urllib.parse.urlencode(q).encode()
    try: return json.loads(urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60).read())
    except urllib.error.HTTPError as e:
        try: return {'error': re.sub(r'access_token=[^&\s"]+', '<hidden>', json.loads(e.read()).get('error', {}).get('message', ''))[:200]}
        except Exception: return {'error': f'HTTP {e.code}'}
    except Exception as e: return {'error': str(e)[:160]}

def matches(text, kw):
    t = ' ' + ''.join(ch.lower() if ch.isalnum() or ord(ch) > 127 else ' ' for ch in (text or '')) + ' '
    return len(t.split()) <= 3 and any(f' {m.lower()} ' in t for m in kw['match'])

def main():
    if not TOK or not IG: print('IG secrets missing'); return 1
    cfg = json.load(open('dm-keywords.json')); state = json.load(open('dm-state.json')) if os.path.exists('dm-state.json') else {}
    if not cfg.get('live'): print('test mode (live=false): nothing sent'); return 0
    me = call('GET', IG, fields='username').get('username', '')
    cutoff = datetime.now(timezone.utc) - timedelta(days=7); sent = 0
    for m in call('GET', f'{IG}/media', fields='id,timestamp,comments_count', limit=25).get('data', []):
        if not m.get('comments_count'): continue
        for c in call('GET', f"{m['id']}/comments", fields='id,text,username,timestamp', limit=50).get('data', []):
            if c['id'] in state or c.get('username') == me: continue
            if datetime.strptime(c['timestamp'][:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc) < cutoff: continue
            kw = next((k for k in cfg['keywords'] if matches(c.get('text'), k)), None)
            if not kw: continue
            ukey = f"user:{hashlib.sha256(c.get('username', '?').encode()).hexdigest()[:16]}:{kw['keyword']}"
            if ukey in state: state[c['id']] = 'dup'; continue
            r = call('POST', f'{IG}/messages', recipient=json.dumps({'comment_id': c['id']}), message=json.dumps({'text': kw['dm']}))
            if 'error' in r:
                print(f"DM failed ({kw['keyword']}): {r['error']}")
                if 'window' in r['error'].lower(): state[c['id']] = 'skip'
                continue
            state[c['id']] = state[ukey] = datetime.now(timezone.utc).isoformat(timespec='seconds'); sent += 1
            print(f"DM sent ({kw['keyword']})")
            if cfg.get('public_reply') and kw.get('public_reply_text'):
                rr = call('POST', f"{c['id']}/replies", message=kw['public_reply_text'])
                if 'error' in rr: print('public reply failed:', rr['error'])
            time.sleep(2)
    json.dump(state, open('dm-state.json', 'w'), indent=1)
    print(f'{sent} DM(s) sent'); return 0

if __name__ == '__main__': sys.exit(main())
