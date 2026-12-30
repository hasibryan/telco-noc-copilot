# RB-06 Sleeping cell

**Symptoms:** the cell reports KPIs and has no alarm, but carries almost no users at a time of day when it normally does.

**Confirm:** KPI rows are present. Missing rows mean the site is unreachable: use RB-01 or RB-02. Check that neighbours carry more traffic than usual.

**Act:**
1. Check that the cell is not barred and that no parameter was changed recently.
2. Lock and unlock the cell.
3. If traffic doesn't return within 30 minutes, restart the radio unit.
4. If it still fails, send a technician to check the RF path.
