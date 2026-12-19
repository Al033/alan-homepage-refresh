# Homepage publication sync

GitHub Actions checks [Alan’s homepage](https://alanboulhimez.com) every hour
at minute 17 UTC, on relevant pushes to main and on manual runs. Scheduled
runs can start late. An independent site process also checks the newsletter
and a public syndication provider.

## How updates work

The official X API reads only public posts by @AlanBoulhimez using the fixed
author ID and a cursor from the saved feed. Replies and reposts are excluded.
The workflow keeps the two newest original posts and the current LinkedIn
newsletter. It conditionally saves changes using the live feed ETag, re-reads
the result and verifies the actual links rendered on the public homepage.

Only the main-branch publishing step receives the repository secrets.
HOMEPAGE_FEED_KEY must match the site's FEED_WRITE_TOKEN.
HOMEPAGE_X_API_TOKEN is a dedicated app-only bearer token. Neither token
belongs in this repository or the workflow logs. The job never follows
redirects with credentials and does not have repository write permission.

The reader checks the free credit balance before each timeline call. It
stops if paid credits are present, the balance cannot be verified, less than
one dollar of free credit remains, or the UTC date reaches 26 September 2027.
It cannot buy credits or change billing. The site can continue its own
syndication checks after that. A new grant needs an explicit review.

## Recovery

A fresh owner-confirmed latest-post.json may bridge an outage for 48 hours.
Only publish an original with a confirmed public URL, exact text, UTC date
and UTC confirmation time. A rerun checks the live record on main before
using this fallback. This fallback cannot discover new posts by itself.

View [site refresh status](https://alanboulhimez.com/api/publication-refresh-status)
and [saved posts](https://alanboulhimez.com/api/home-feed). The site status
covers its built-in providers only. GitHub logs separately report X API
results and public-page checks. A failed publication or readback fails the
run. Site-only rate limits with recent verified content carry a warning.

Run offline tests with `python3 -B -m unittest discover -s tests`.
