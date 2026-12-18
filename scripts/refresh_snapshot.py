#!/usr/bin/env python3
"""Refresh the Monday snapshot embedded in index.html.

Pulls the "2026 Yearly Calendar - Brand" and "2027 Yearly Calendar - Brand" boards, replaces SNAPSHOT_DATA_JSON,
keeps manual `local-*` items, and bumps the "Updated" chip only if data changed.

Usage:
  MONDAY_API_TOKEN=... python3 scripts/refresh_snapshot.py
  python3 scripts/refresh_snapshot.py --from-file response.json   # offline/testing
"""
import argparse, datetime, json, os, re, sys, urllib.request

BOARD_2026 = 8798824140
BOARD_2027 = 18425262672
YEAR_2027 = 2027
# Order matters: brand, launch, campaign, photoshoot, liveshopping, event, sale, nationalday
GROUP_IDS = ["group_mkw2dr49", "new_group40901", "new_group35240", "new_group_mkkzvjmv",
             "group_mkxerf23", "group_mkygtnt3", "new_group20103", "group_mkws3yx4"]
# 2027 board: same group ids, plus TRADESHOWS (folded into Events). Webinars, MBR/town halls,
# offsites and video shoots are deliberately NOT pulled.
TRADESHOW_GROUP = "new_group35545"
NOT_ON_2027 = {"new_group35240"}                  # 2027 board has no Campaigns group
GROUPS_2027 = [g for g in GROUP_IDS if g not in NOT_ON_2027] + [TRADESHOW_GROUP]


def make_query(board_id, group_ids):
    return """query { boards(ids: [%d]) { groups(ids: [%s]) { id title items_page(limit: 200) {
  cursor items { id name column_values(ids: ["timeline"]) { id text } } } } } }""" % (
        board_id, ",".join('"%s"' % g for g in group_ids))

HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "index.html")


def fetch_live(token, board_id, group_ids):
    req = urllib.request.Request(
        "https://api.monday.com/v2",
        data=json.dumps({"query": make_query(board_id, group_ids)}).encode(),
        headers={"Authorization": token, "Content-Type": "application/json",
                 "API-Version": "2024-10"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = json.load(r)
    if body.get("errors") or "data" not in body:
        sys.exit("Monday API error: %s" % json.dumps(body.get("errors") or body)[:500])
    return body["data"]


MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def fill_seasonal_dates(items, year):
    """2027 seasonal themes have no dates on Monday ("JAN: ..."). Treat each as the whole month,
    same as the 2026 board does. Only fills blanks, so real dates on Monday always win."""
    for it in items:
        cv = it["column_values"][0] if it.get("column_values") else None
        m = re.match(r"\s*(%s)\b" % "|".join(MONTHS), it["name"], re.I)
        if cv is not None and not cv.get("text") and m:
            mo = MONTHS.index(m.group(1).upper()) + 1
            last = (datetime.date(year + (mo == 12), mo % 12 + 1, 1) - datetime.timedelta(days=1)).day
            cv["text"] = "%d-%02d-01 - %d-%02d-%02d" % (year, mo, year, mo, last)


def merge(old, live26, live27):
    g26 = {g["id"]: g for g in live26["boards"][0]["groups"]}
    g27 = {g["id"]: g for g in live27["boards"][0]["groups"]}
    missing = [g for g in GROUP_IDS if g not in g26] + [g for g in GROUPS_2027 if g not in g27]
    if missing:
        sys.exit("Groups missing from Monday response (renamed/deleted?): %s" % missing)
    old_groups = {g["id"]: g for g in old["boards"][0]["groups"]}
    out = []
    for gid in GROUP_IDS:
        g = g26[gid]
        extra = list(g27[gid]["items_page"]["items"]) if gid in g27 else []
        if gid == "group_mkygtnt3":                       # tradeshows show up as Events
            extra += g27[TRADESHOW_GROUP]["items_page"]["items"]
        if gid == "group_mkw2dr49":
            fill_seasonal_dates(extra, YEAR_2027)
        for grp in (g, g27.get(gid), g27[TRADESHOW_GROUP] if gid == "group_mkygtnt3" else None):
            if grp and grp["items_page"].get("cursor"):
                sys.exit("Group %s has more than 200 items; add pagination." % grp["id"])
        local = [i for i in old_groups.get(gid, {}).get("items_page", {}).get("items", [])
                 if str(i["id"]).startswith("local-")]
        g["items_page"]["items"] = g["items_page"]["items"] + extra + local
        out.append(g)
    return {"boards": [{"groups": out}]}


def summarize(old, new):
    def flat(d):
        return {i["id"]: (i["name"], (i["column_values"] or [{}])[0].get("text"), g["id"])
                for g in d["boards"][0]["groups"] for i in g["items_page"]["items"]}
    a, b = flat(old), flat(new)
    for k in b.keys() - a.keys(): print("  + %s | %s" % (b[k][0], b[k][1]))
    for k in a.keys() - b.keys(): print("  - %s | %s" % (a[k][0], a[k][1]))
    for k in a.keys() & b.keys():
        if a[k] != b[k]: print("  ~ %s | %s  ->  %s | %s" % (a[k][0], a[k][1], b[k][0], b[k][1]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-file", help="saved 2026 board response")
    ap.add_argument("--from-file-2027", help="saved 2027 board response")
    args = ap.parse_args()
    if args.from_file:
        if not args.from_file_2027:
            sys.exit("--from-file also needs --from-file-2027")
        live26, live27 = [json.load(open(f)) for f in (args.from_file, args.from_file_2027)]
        live26, live27 = live26.get("data", live26), live27.get("data", live27)
    else:
        token = os.environ.get("MONDAY_API_TOKEN")
        if not token:
            sys.exit("Set MONDAY_API_TOKEN")
        live26 = fetch_live(token, BOARD_2026, GROUP_IDS)
        live27 = fetch_live(token, BOARD_2027, GROUPS_2027)

    content = open(HTML, encoding="utf-8").read()
    m = re.search(r'const SNAPSHOT_DATA_JSON = (".*?");\n', content)
    if not m:
        sys.exit("SNAPSHOT_DATA_JSON not found in index.html")
    old = json.loads(json.loads(m.group(1)))
    new = merge(old, live26, live27)

    if new == old:
        print("No changes.")
        return
    summarize(old, new)
    js = json.dumps(json.dumps(new, ensure_ascii=False, separators=(",", ":")), ensure_ascii=False)
    content = content[:m.start(1)] + js + content[m.end(1):]
    today = datetime.date.today()
    stamp = "Updated %s %d, %d" % (today.strftime("%b"), today.day, today.year)
    content, n = re.subn(r"Updated [A-Z][a-z]{2} \d{1,2}, \d{4}", stamp, content, count=1)
    if n != 1:
        sys.exit("'Updated …' chip not found")
    open(HTML, "w", encoding="utf-8").write(content)
    print("Updated index.html (%s)." % stamp)


if __name__ == "__main__":
    main()
