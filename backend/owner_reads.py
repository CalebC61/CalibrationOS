"""Owner list reads.

A sorted Mongo find can follow an index and leave out documents that are not
in that index. The route then returns 200 and an empty list. These reads pin
the primary as well, so a secondary readPreference on MONGO_URL cannot hide a
write the primary already accepted. Order the rows in process. Do not log the
documents: invite tokens and register URLs must stay out of the logs.
"""
from pymongo import ReadPreference

# The raw invite token is not an owner-list field. register_url still carries
# it, because that URL is the link the owner copies.
_INVITE_OMIT = frozenset({"_id", "token"})


def public_invite(invite: dict) -> dict:
    """Invite fields safe to return to the signed-in owner."""
    if not invite:
        return {}
    return {key: value for key, value in invite.items() if key not in _INVITE_OMIT}


# One page of an owner list. Callers that used to stop at 100 or 200 rows
# ask for a page instead, after the full set is ordered in process.
OWNER_PAGE_SIZE = 50


def clamp_page(page, page_size, *, default_size=OWNER_PAGE_SIZE, max_size=100):
    """Page numbers start at 1. A bad or huge page size falls back to the default."""
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int(page_size)
    except (TypeError, ValueError):
        page_size = default_size
    if page < 1:
        page = 1
    if page_size < 1 or page_size > max_size:
        page_size = default_size
    return page, page_size


def slice_page(docs, page, page_size):
    """Return one page, the full count, and the page that was applied."""
    page, page_size = clamp_page(page, page_size)
    rows = list(docs or [])
    start = (page - 1) * page_size
    return rows[start:start + page_size], len(rows), page, page_size


async def owner_documents(collection, query=None, limit=200, sort_key=None, reverse=False):
    """Load owner-facing documents with no server-side sort.

    `sort()` is intentionally not called on the cursor. A sorted find is what
    emptied the shop-request list. `limit=None` reads the whole match, then
    orders it here, so a later page still contains the newest rows.
    """
    target = collection
    with_options = getattr(collection, "with_options", None)
    if callable(with_options):
        target = with_options(read_preference=ReadPreference.PRIMARY)
    cursor = target.find({} if query is None else query, {"_id": 0})
    if limit is None:
        docs = await cursor.to_list(None)
    else:
        docs = await cursor.to_list(int(limit))
    if docs is None:
        docs = []
    if sort_key:
        docs.sort(key=lambda row: str((row or {}).get(sort_key) or ""), reverse=reverse)
    return docs
