/** One page of an owner list. Accepts the old array responses and the paged envelope. */
export function asPage(data, key, { pageKey = "page", totalKey = "total" } = {}) {
  if (Array.isArray(data)) {
    return { items: data, total: data.length, page: 1, pageSize: data.length || 50 };
  }
  const items = data && Array.isArray(data[key]) ? data[key] : null;
  if (!items) return null;
  const pageSize = Number(data.page_size) > 0 ? Number(data.page_size) : 50;
  const rawTotal = Number(data[totalKey]);
  const total = Number.isFinite(rawTotal) ? rawTotal : items.length;
  const rawPage = Number(data[pageKey]);
  const page = Number.isFinite(rawPage) && rawPage > 0 ? rawPage : 1;
  return { items, total, page, pageSize };
}

export default function ListPager({ page, total, pageSize = 50, onPage, testId = "list-pager" }) {
  const size = pageSize > 0 ? pageSize : 50;
  const pages = Math.max(1, Math.ceil((Number(total) || 0) / size));
  if ((Number(total) || 0) <= size) return null;
  const current = Math.min(Math.max(Number(page) || 1, 1), pages);
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 12 }} data-testid={testId}>
      <button type="button" className="btn btn-ghost" disabled={current <= 1}
        onClick={() => onPage(current - 1)} data-testid={`${testId}-prev`}>
        Previous
      </button>
      <span className="muted" style={{ fontSize: 13 }}>{current} of {pages}</span>
      <button type="button" className="btn btn-ghost" disabled={current >= pages}
        onClick={() => onPage(current + 1)} data-testid={`${testId}-next`}>
        Next
      </button>
    </div>
  );
}
