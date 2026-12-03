# main-batata-cloud (public since 2026-12-03: no secrets in files; tokens live in repository secrets)
Posts the Main Batata Hoon channel's approved Reels to Instagram at 12:30 and 19:30 IST, from GitHub's cloud, so the
owner's Mac can be off. YouTube needs nothing here: videos are uploaded with a publish time and YouTube publishes them.

- `schedule.json` is written by the Mac-side `slot_queue.py schedule` (only owner-approved videos), and read here.
- `.github/workflows/post-instagram.yml` is the timer (with a backup run 25 min after each slot).
- Secrets: `IG_ACCESS_TOKEN`, `IG_USER_ID` (Settings → Secrets and variables → Actions). Never commit tokens.
- A failed post fails the run → GitHub e-mails the owner.
