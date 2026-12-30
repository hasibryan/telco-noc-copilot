# RB-02 Backhaul fiber cut

**Symptoms:** ETH_LINK_DOWN on the parent, and within minutes HEARTBEAT_LOST for the far-end site and all sites behind it. No BATTERY_LOW beforehand.

**Confirm:** the link stays down. A flap that clears in a few minutes, with no HEARTBEAT_LOST, is not a cut.

**Act:**
1. Find the failed span: the silent site closest to the core, and its parent.
2. Check optical receive power at the parent, then run an OTDR test for the distance to the break.
3. Send the splicing team with that distance.
4. Reroute over microwave or a ring path if one exists.

**Do not** send teams to the sites behind the break. They recover with the link.
