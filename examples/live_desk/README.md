# SignalDesk Live

A separate application imports only `aheaddb.live.client.Client` and public wire
contracts. It has no source database credentials or private engine cache. It uses
the v1 HTTP service for customer-return and revenue-planning features over shared
orders. The source is explicitly synthetic and historical.

From an installation with `aheaddb[live]`, start an owned PostgreSQL database and
set `AHEAD_LIVE_DSN` in the API/worker terminals (the application does not need it):

```sh
ahead live demo
ahead live worker
# second terminal
ahead live serve
# third terminal, no AHEAD_LIVE_DSN needed
python examples/live_desk/app.py
```

Open http://127.0.0.1:8791. Record an order. Stop the worker, record another, check
that current estimates are unavailable, then restart the worker and check the
source revision. Old results require the explicit checkbox. One grouped read returns both
features from a single publication. Check its revision and freshness. If the
publication predates the last confirmation on this page, SignalDesk hides the
numbers until you explicitly choose older estimates or the publication catches up.

This warning lasts until you reload the page. A restored source can reuse a
revision for a different order. SignalDesk’s integer confirmation cannot prove
a specific order was included. For that guarantee, use the
[SDK or CLI receipt workflow](../../docs/live-quickstart.md#read-after-one-specific-edit)
from the start of the edit.

The app accepts only local origins, has bounded edit bodies and suppresses access
logs containing customer IDs. It is a local example, without production auth.
It sends no outreach, places no purchases and changes only the owned synthetic
source. See the [release quickstart](../../docs/live-quickstart.md) and
[verification record](../../docs/live-verification.md) for installed SDK and
actual worker-loss checks. Public release verification is a separate gate.

The browser expires its receipt after 60 seconds and hides values unless the
older-result checkbox is selected. Returning to the tab checks elapsed monotonic
time and clock discrepancies. Recording new source orders remains available for
known customers while prediction results are unavailable; prediction downtime
must not prevent recording the underlying event.
