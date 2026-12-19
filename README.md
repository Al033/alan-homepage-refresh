# Homepage publication checks

The hourly Actions job checks the X posts and LinkedIn newsletter on
[alanboulhimez.com](https://alanboulhimez.com). Visits can also trigger
updates. The job reuses a recent check unless a retry is due.

## Confirm a post

The public `latest-post.json` records one verified original post. Update it
only after checking the post on the author’s public profile. Use its exact
canonical URL, UTC date, text and the time of the check in UTC. Omit private
information and credentials. Keep the post ID in the URL as a string.
Changing this file starts a check.

The workflow compares the actual saved post ID with this record for 48 hours.
The record is independent of the provider's success flag. When a confirmed
post is missing, the log shows both links. After 24 hours, an apparently
successful provider that still returns an older post fails the check. The
48-hour window prevents an old confirmation from permanently overriding a
later deletion. A compatible site release is required to import the record.
The GitHub job alone cannot modify the site's storage.

## Read a result

- A verified result requires both providers to report success for the same
  refresh and a readable saved feed.
- A warning identifies a provider cooldown or delayed publication.
  The newsletter must still be verified. The site reports HTTP 503 when
  verification reaches 24 hours. The workflow allows up to one additional day
  only for a recognised delay with a valid retry time and saved content.
- Storage errors, unrecognised failures and X verification ages of 48 hours
  or more still fail the workflow.

View [refresh status](https://alanboulhimez.com/api/publication-refresh-status)
and the [saved feed](https://alanboulhimez.com/api/home-feed) without causing
a provider request. After the retry deadline, a manual run on main can request
a fresh check. The site enforces the provider cooldown.

Run the offline checks with `python3 -m unittest discover -s tests`.
