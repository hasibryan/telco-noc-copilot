# RB-01 Site down after commercial power failure

**Symptoms:** MAINS_FAIL, later BATTERY_LOW, then the site goes silent (HEARTBEAT_LOST). The parent reports ETH_LINK_DOWN on the port to the site. If the site is a hub, every site behind it goes silent too.

**Confirm:** BATTERY_LOW was active on the silent site when the link dropped. MAINS_FAIL alone proves nothing: short dips clear within the hour with no service impact.

**Act:**
1. Check for a wider grid outage with the power utility.
2. Send a generator. Hubs first, as they carry other sites.
3. While on battery, consider shutting down capacity layers to extend runtime.
4. After mains return, check rectifier output and battery charging current.

**Escalate:** battery lasted under 2 hours. Raise a battery replacement request.
