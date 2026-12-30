# RB-03 Cell congestion

**Symptoms:** DL PRB utilisation above 95% for hours, user throughput collapses, RRC setup success dips. Usually no alarm. Customers report slow data.

**Confirm:** uplink interference is normal. Compare with the same hour last week to separate an event from steady growth.

**Act:**
1. Check whether neighbours on other layers have spare PRBs.
2. Tune load balancing and idle-mode offsets to push users towards them.
3. For a planned event, request a temporary cell.
4. If it repeats weekly, pass to capacity planning: add a carrier or split the sector.
