"""Read-only dry run of the role identity (same_role.role_hash: employer, title, and the posting's own link).

Shows the stored jobs the current keys would join into one role, and the roles they would split, against the
role_hash each row stores now. Nothing is written. Run it in the backend container:

    docker compose exec -T backend python -m backend.scripts.role_identity_dry_run [--company TEXT] [--limit N]
"""
import argparse
from collections import defaultdict

from backend.accounts.context import unscoped
from backend.models.db import Job, SessionLocal
from backend.scraper._shared.posting_links import keys_of
from backend.scraper._shared.same_role import role_hash, same_text


def _rows(db):
    cols = (Job.id, Job.account_id, Job.company, Job.title, Job.url, Job.apply_url, Job.posting_key,
            Job.status, Job.location, Job.role_hash, Job.discovered_at, Job.duplicate_of)
    with unscoped():
        return db.query(*cols).all()


def _returning(db, rows):
    """Copies hidden under an original that the relink would return to the feed: no shared posting key,
    and not one role with the same text under the current keys (posting_links.relink_account's rule)."""
    by_id = {r.id: r for r in rows}
    copies = [r for r in rows if r.duplicate_of in by_id]
    texts = _descriptions(db, [c.id for c in copies] + [c.duplicate_of for c in copies])
    back = []
    for c in copies:
        o = by_id[c.duplicate_of]
        if ({c.posting_key} | set(keys_of(c))) & ({o.posting_key} | set(keys_of(o))):
            continue
        if role_hash(c.company, c.title, c.url) == role_hash(o.company, o.title, o.url) and texts.get(c.id) \
                and texts.get(o.id) and same_text(texts[c.id], texts[o.id], c.location, o.location):
            continue
        back.append(c)
    return copies, back


def _descriptions(db, ids):
    out = {}
    for i in range(0, len(ids), 500):
        with unscoped():
            out.update({jid: desc for jid, desc in db.query(Job.id, Job.description)
                        .filter(Job.id.in_(ids[i:i + 500])).all()})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--company", default="", help="only groups whose company name contains this text")
    ap.add_argument("--limit", type=int, default=15, help="groups to print")
    args = ap.parse_args(argv)

    db = SessionLocal()
    try:
        rows = _rows(db)
        now, stored = defaultdict(list), defaultdict(list)
        for r in rows:
            current = role_hash(r.company, r.title, r.url) if (r.company or r.title) else None
            now[(r.account_id, current)].append((r, current))
            stored[(r.account_id, r.role_hash)].append((r, current))

        joined = [g for g in now.values() if len(g) > 1 and len({r.role_hash for r, _ in g}) > 1]
        split = [g for g in stored.values() if len(g) > 1 and len({c for _, c in g}) > 1]
        texts = _descriptions(db, [r.id for g in joined for r, _ in g])
        accounts = len({r.account_id for r in rows})

        print(f"rows: {len(rows)} in {accounts} account(s)")
        print(f"joined by the current keys (apart now): {len(joined)} roles, "
              f"{sum(len(g) for g in joined)} rows")
        print(f"split by the current keys (together now): {len(split)} roles, "
              f"{sum(len(g) for g in split)} rows")
        copies, back = _returning(db, rows)
        print(f"hidden copies: {len(copies)}; would return to the feed under the current keys: {len(back)}")

        shown = 0
        for g in sorted(joined, key=len, reverse=True):
            company = g[0][0].company or ""
            if args.company and args.company.lower() not in company.lower():
                continue
            if shown >= args.limit:
                break
            shown += 1
            base = next((r for r, _ in g if texts.get(r.id)), None)
            print(f"\n- {company} | {g[0][0].title}")
            for r, _ in g:
                proven = bool(base and texts.get(r.id) and same_text(
                    texts[r.id], texts[base.id], r.location, base.location))
                host = (r.url or "").split("/")[2] if (r.url or "").count("/") >= 2 else r.url
                print(f"    {r.status or 'new':<9} {str(r.location or '-')[:28]:<28} {host[:34]:<34} "
                      f"text proves one role: {'yes' if proven else 'no'}")
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    main()
