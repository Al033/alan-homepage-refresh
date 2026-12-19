# alan-homepage-refresh

Checks the public X posts and LinkedIn newsletter on [alanboulhimez.com](https://alanboulhimez.com).
The GitHub schedule requests one check per hour at minute 17 UTC. Homepage visits
can also refresh these feeds. A scheduled run reuses a recent check if both
sources are current or the X provider is still asking the site to wait.

## Reading the Actions log

- **Verified** means both feeds were checked successfully in the same refresh.
- **Warning** means X is rate limited. The newsletter check must be successful,
  the stored feed must be readable, and the last X verification must be less
  than 48 hours old. The log shows the earliest retry time in UTC.
- **Failure** means a check needs attention. This includes storage errors,
  unexpected responses, missing verification and cooldowns that exceed the limits.

The site reports HTTP 503 after 24 hours without successful X verification.
The workflow permits up to one extra day only for the verified cooldown case.
A warning does not guarantee that the latest post has appeared.

Check [refresh status](https://alanboulhimez.com/api/publication-refresh-status)
and the [saved feed](https://alanboulhimez.com/api/home-feed) without starting
a refresh. If a retry is due, use **Actions → Refresh homepage publications →
Run workflow** on main. The site enforces the provider's retry time.

Run the offline checks with `python3 -m unittest discover -s tests`.
